"""Plays the words in order, and knows which word is being heard.

Two background threads keep the next pieces ready: one makes speech, the other
changes its speed. The sound callback only copies finished audio, so there are
no gaps. Nothing here knows about the window.
"""
from __future__ import annotations

import logging
import threading
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Set
from dataclasses import dataclass

import numpy as np

from .extraction import DocText
from .voice.base import RATE, Clip, Voice

log = logging.getLogger(__name__)

MIN_SPEED, MAX_SPEED = 0.5, 3.0
LOOKAHEAD = 6  # pieces of speech kept ready
KEEP_CLIPS = 30


@dataclass(frozen=True, slots=True)
class Chunk:
    """A sentence, or part of a long one. Short pieces start sooner.
    Skipped words are left out, so word numbers can jump."""

    words: tuple[int, ...]
    texts: tuple[str, ...]  # what to say for each of them
    ends_sentence: bool

    def starting_at(self, word: int) -> Chunk:
        n = bisect_left(self.words, word)
        return Chunk(self.words[n:], self.texts[n:], self.ends_sentence) if n else self


@dataclass(frozen=True, slots=True)
class Status:
    word: int
    playing: bool
    waiting: bool  # playing, but the voice is not ready yet
    finished: bool
    error: str | None


def plan_chunks(
    doc: DocText, skipped: Set[int] = frozenset(), soft: int = 12, hard: int = 36
) -> list[Chunk]:
    chunks = []
    for s in doc.sentences:
        kept = [i for i in range(s.start, s.end) if i not in skipped]
        texts = [_with_punctuation(doc, i, skipped, s.end) for i in kept]
        if not any(c.isalnum() for t in texts for c in t) and len(kept) < s.end - s.start:
            continue  # only stray punctuation is left
        start = 0
        for n, text in enumerate(texts, 1):
            size, left = n - start, len(texts) - n
            pause_here = text.rstrip(")]\"'”’")[-1:] in tuple(",;:")
            if left and ((size >= soft and pause_here and left >= 4) or size >= hard):
                chunks.append(Chunk(tuple(kept[start:n]), tuple(texts[start:n]), False))
                start = n
        if kept:
            chunks.append(Chunk(tuple(kept[start:]), tuple(texts[start:]), True))
    return chunks


def _with_punctuation(doc: DocText, i: int, skipped: Set[int], end: int) -> str:
    """"fluid [12]." is said as "fluid." so the voice still pauses."""
    text = doc.words[i].text
    last = i
    while last + 1 < end and last + 1 in skipped:
        last += 1
    mark = doc.words[last].text[-1:]
    if last > i and mark in tuple(".,;:?!") and text[-1:] not in tuple(".,;:?!"):
        return text + mark
    return text


def change_speed(audio: np.ndarray, speed: float) -> np.ndarray:
    """Faster or slower, at the same pitch."""
    if abs(speed - 1) < 0.01 or len(audio) < RATE // 20:
        return audio
    from pedalboard import time_stretch

    return time_stretch(audio, RATE, stretch_factor=speed)[0].astype(np.float32)


def open_speakers(callback):
    """Start sound on the current default output (headphones may have changed)."""
    import sounddevice as sd

    sd._terminate()
    sd._initialize()
    stream = sd.OutputStream(
        samplerate=RATE,
        channels=1,
        dtype="float32",
        callback=lambda out, frames, time, status: callback(out[:, 0]),
    )
    stream.start()
    return stream


@dataclass(frozen=True, slots=True)
class Sound:
    """Ready to play: speech at the chosen speed, then the pause after it."""

    audio: np.ndarray
    speech: int  # how much of it is speech


class Ramp:
    """Raises the speed a little every few minutes of listening."""

    STEP = 0.1

    def __init__(self):
        self._heard = 0.0

    def restart(self) -> None:
        self._heard = 0.0

    def listen(self, seconds: float, speed: float, minutes: float, limit: float) -> float | None:
        """Call this while sound plays. Returns the new speed when it is time."""
        self._heard += seconds
        if self._heard < minutes * 60:
            return None
        self._heard = 0.0
        return round(min(speed + self.STEP, limit), 2) if speed < limit else None


Key = Chunk  # a piece of speech is remembered by exactly what it says


class Player:
    def __init__(
        self,
        doc: DocText,
        voice: Voice,
        speed: float = 1.0,
        sentence_pause: float = 0.25,
        open_stream: Callable = open_speakers,
        skipped: Set[int] = frozenset(),
    ):
        self._doc = doc
        self._plan(skipped)
        self._voice = voice
        self._speed = speed
        self._sentence_pause = sentence_pause
        self._open_stream = open_stream

        self._cond = threading.Condition()
        self._at = 0  # current chunk
        self._piece = self._chunks[0] if self._chunks else None  # what is left of it
        self._clips: dict[Key, Clip] = {}
        self._fast: dict[tuple[Key, float, float], Sound] = {}
        self._buffer: Sound | None = None
        self._buffer_speed = speed
        self._pos = 0
        self._playing = self._waiting = self._finished = self._closed = False
        self._error: str | None = None
        self._failed: Key | None = None  # the part the error is about
        self._stream = None
        self._latency = 0.0
        self._threads = [
            threading.Thread(target=self._make_speech, daemon=True),
            threading.Thread(target=self._make_speed, daemon=True),
        ]
        for t in self._threads:
            t.start()

    # --- controls (called by the window) ---

    def play(self) -> None:
        if not self._chunks or self._playing:
            return
        with self._cond:
            if self._finished:
                self._go(0)
            if self._piece is None:
                return
            # Speech is made before you press play, so a new failure must stay visible
            if self._failed not in self._upcoming(LOOKAHEAD):
                self._error = None
            self._playing = True
        try:
            self._stream = self._open_stream(self.fill)
        except Exception:
            self._playing = False
            raise
        latency = getattr(self._stream, "latency", 0.0)
        self._latency = latency if isinstance(latency, float) else 0.0

    def pause(self) -> None:
        with self._cond:
            self._playing = self._waiting = False
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.abort()
            stream.close()

    def toggle(self) -> None:
        self.pause() if self._playing else self.play()

    def go_to_word(self, word: int) -> None:
        with self._cond:
            self._go(word)

    def move_sentence(self, step: int) -> None:
        with self._cond:
            if not self._chunks:
                return
            now = bisect_right(self._sentences, self._current_word()) - 1
            target = min(max(now + step, 0), len(self._sentences) - 1)
            self._go(self._sentences[target])

    def move_paragraph(self, step: int) -> None:
        """Forward goes to the next paragraph. Back goes to the start of this
        one, or to the one before if you are already at its first sentence."""
        with self._cond:
            if not self._chunks:
                return
            word = self._current_word()
            now = bisect_right(self._paragraphs, word) - 1
            sentence = self._sentences[max(bisect_right(self._sentences, word) - 1, 0)]
            if step < 0 and sentence > self._paragraphs[max(now, 0)]:
                step += 1
            target = now + step
            if target < len(self._paragraphs):
                self._go(self._paragraphs[max(target, 0)])

    def repeat_sentence(self) -> None:
        self.move_sentence(0)

    def set_pause(self, seconds: float) -> None:
        """The silence after each sentence. It starts with the next sentence."""
        with self._cond:
            self._sentence_pause = seconds
            self._cond.notify_all()

    def set_skipped(self, skipped: Set[int]) -> None:
        """Change what is left out, and carry on from the same word."""
        with self._cond:
            word, piece = self._current_word(), self._piece
            self._plan(skipped)
            if not self._chunks:
                self._piece, self._buffer, self._playing = None, None, False
                return
            self._at = max(bisect_right(self._chunk_starts, word) - 1, 0)
            same = piece and self._chunks[self._at].starting_at(piece.words[0]) == piece
            if not same:
                self._go(word)
            self._cond.notify_all()

    @property
    def speed(self) -> float:
        return self._speed

    def set_speed(self, speed: float) -> None:
        with self._cond:
            self._speed = round(min(max(speed, MIN_SPEED), MAX_SPEED), 2)
            self._cond.notify_all()

    def set_voice(self, voice: Voice) -> None:
        with self._cond:
            word = self._current_word()
            self._voice = voice
            self._clips.clear()
            self._fast.clear()
            self._error = None
            self._go(word)

    def status(self) -> Status:
        with self._cond:
            return Status(
                self._current_word(),
                self._playing,
                self._waiting,
                self._finished,
                self._error,
            )

    def close(self) -> None:
        self.pause()
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        for t in self._threads:
            t.join(timeout=5)

    # --- where we are (call these holding the lock) ---

    def _plan(self, skipped: Set[int]) -> None:
        self._chunks = plan_chunks(self._doc, skipped)
        self._chunk_starts = [c.words[0] for c in self._chunks]
        sentence_of = self._doc.sentence_of
        self._sentences = [
            c.words[0]
            for n, c in enumerate(self._chunks)
            if not n or sentence_of[c.words[0]] != sentence_of[self._chunks[n - 1].words[0]]
        ]

        paragraph = lambda c: self._doc.words[c.words[0]].paragraph  # noqa: E731
        self._paragraphs = [
            c.words[0]
            for n, c in enumerate(self._chunks)
            if not n or paragraph(c) != paragraph(self._chunks[n - 1])
        ]

    def _go(self, word: int) -> None:
        """Go to this word, or to the next one that is not skipped."""
        if not self._chunks:
            return
        self._at = max(bisect_right(self._chunk_starts, word) - 1, 0)
        if self._chunks[self._at].words[-1] < word and self._at + 1 < len(self._chunks):
            self._at += 1
        chunk = self._chunks[self._at]
        self._piece = chunk.starting_at(min(word, chunk.words[-1]))
        self._buffer, self._pos = None, 0
        self._finished = False
        self._cond.notify_all()

    def _upcoming(self, count: int) -> list[Key]:
        if self._piece is None:
            return []
        return [self._piece, *self._chunks[self._at + 1 : self._at + count]]

    def _current_word(self) -> int:
        if self._piece is None:
            return 0
        words = self._piece.words
        clip = self._clips.get(self._piece)
        if self._buffer is None or clip is None or not self._buffer.speech:
            return words[0]
        heard = min(max(self._pos - self._latency * RATE, 0) / self._buffer.speech, 1)
        index = bisect_right(clip.starts, heard * len(clip.audio) / RATE) - 1
        return words[max(index, 0)]

    # --- sound callback ---

    def fill(self, out: np.ndarray) -> None:
        out[:] = 0
        done = 0
        with self._cond:
            while self._playing and done < len(out):
                ready = self._fast.get((self._piece, self._speed, self._sentence_pause))
                if self._buffer is None:
                    if ready is None:
                        self._waiting = True
                        return
                    self._buffer, self._pos = ready, 0
                    self._buffer_speed = self._speed
                elif self._buffer_speed != self._speed and ready is not None:
                    old = self._buffer.speech
                    if self._pos < old:
                        self._pos = int(self._pos * ready.speech / old)
                    else:  # already in the pause
                        self._pos = min(ready.speech + self._pos - old, len(ready.audio))
                    self._buffer, self._buffer_speed = ready, self._speed
                self._waiting = False
                part = self._buffer.audio[self._pos : self._pos + len(out) - done]
                out[done : done + len(part)] = part
                done += len(part)
                self._pos += len(part)
                if self._pos >= len(self._buffer.audio):
                    self._next_chunk()

    def _next_chunk(self) -> None:
        if self._at + 1 >= len(self._chunks):
            self._playing, self._finished = False, True
            return
        self._at += 1
        self._piece = self._chunks[self._at]
        self._buffer, self._pos = None, 0
        self._cond.notify_all()

    # --- background work ---

    def _make_speech(self) -> None:
        while True:
            with self._cond:
                key = None
                while not self._closed:
                    wanted = self._upcoming(LOOKAHEAD)
                    key = next((k for k in wanted if k not in self._clips), None)
                    if key:
                        break
                    self._cond.wait()
                if self._closed:
                    return
                voice = self._voice
            try:
                clip = voice.speak(list(key.texts))
                error = None
            except Exception as e:
                log.exception("the voice failed")
                clip = Clip(np.zeros(RATE // 2, np.float32), [0.0] * len(key.words))
                error = f"The voice could not read one part: {e}"
            with self._cond:
                if voice is self._voice:
                    self._clips[key] = clip
                    if error:
                        self._error, self._failed = error, key
                    self._forget_old()
                self._cond.notify_all()

    def _make_speed(self) -> None:
        while True:
            with self._cond:
                key = None
                while not self._closed:
                    speed, pause = self._speed, self._sentence_pause
                    wanted = self._upcoming(3)
                    key = next(
                        (
                            k
                            for k in wanted
                            if k in self._clips and (k, speed, pause) not in self._fast
                        ),
                        None,
                    )
                    if key:
                        break
                    self._cond.wait()
                if self._closed:
                    return
                clip = self._clips[key]
            audio = change_speed(clip.audio, speed)
            speech = len(audio)
            if key.ends_sentence:
                audio = np.concatenate([audio, np.zeros(int(pause * RATE), np.float32)])
            with self._cond:
                if self._clips.get(key) is clip:
                    self._fast[key, speed, pause] = Sound(audio, speech)
                keep = set(self._upcoming(3))
                self._fast = {
                    k: v
                    for k, v in self._fast.items()
                    if k[0] in keep and k[1:] == (self._speed, self._sentence_pause)
                }
                self._cond.notify_all()

    def _forget_old(self) -> None:
        keep = set(self._upcoming(LOOKAHEAD))
        for key in list(self._clips):
            if len(self._clips) <= KEEP_CLIPS:
                break
            if key not in keep:
                del self._clips[key]
