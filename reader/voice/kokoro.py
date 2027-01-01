"""The main voice: Kokoro-82M, running on this computer."""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from .base import RATE, Clip, fill_gaps
from .speech_text import spoken_words

log = logging.getLogger(__name__)

MODELS = Path(__file__).resolve().parents[2] / "models"
VOICES = {
    "Heart": "af_heart",
    "Bella": "af_bella",
    "Michael": "am_michael",
    "Fenrir": "am_fenrir",
}


class KokoroEngine:
    """Loads once (a few seconds), then is shared by all Kokoro voices."""

    def __init__(self, models: Path = MODELS, threads: int = 6):
        import onnxruntime as ort
        from kokoro_onnx import Kokoro
        from misaki import en, espeak

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads  # leave cores for the window
        session = ort.InferenceSession(
            str(models / "kokoro-v1.0.onnx"), options, ["CPUExecutionProvider"]
        )
        self._kokoro = Kokoro.from_session(session, str(models / "voices-v1.0.bin"))
        if not self._kokoro.has_timings:
            raise RuntimeError("This Kokoro model file does not give word timings")
        self._g2p = en.G2P(
            trf=False, british=False, fallback=espeak.EspeakFallback(british=False)
        )

    def speak(self, words: list[str], voice: str) -> Clip:
        phonemes, owners = self._phonemes(spoken_words(words))
        if not owners:  # nothing sayable, such as a row of dots
            return Clip(np.zeros(RATE // 10, np.float32), [0.0] * len(words))
        audio, _, timings = self._kokoro.create_timed(
            phonemes, voice, is_phonemes=True, sentence_pause=0.0, clause_pause=0.0
        )
        said = [t for t in timings if not t.phoneme.isspace()]
        length = len(audio) / RATE
        starts: list[float | None] = [None] * len(words)
        if len(said) == len(owners):
            for timing, owner in zip(said, owners):
                if starts[owner] is None:
                    starts[owner] = timing.start
        else:  # should not happen; spread the words evenly rather than fail
            log.warning("word timings did not line up for %r", words)
            for n, owner in enumerate(owners):
                if starts[owner] is None:
                    starts[owner] = length * n / len(owners)
        return Clip(np.asarray(audio, np.float32), fill_gaps(starts, length))

    def _phonemes(self, spoken: list[str]) -> tuple[str, list[int]]:
        """The sounds to make, and which word each sound belongs to."""
        text = " ".join(spoken)
        _, tokens = self._g2p(text, preprocess=False)
        if "".join(t.text + t.whitespace for t in tokens).rstrip() != text.rstrip():
            # Lost track of the text, so do one word at a time
            pairs = [(i, t) for i, w in enumerate(spoken) for t in self._word_tokens(w)]
        else:
            owner_at = [i for i, w in enumerate(spoken) for _ in range(len(w) + 1)]
            pairs, at = [], 0
            for t in tokens:
                pairs.append((owner_at[min(at, len(owner_at) - 1)], t))
                at += len(t.text) + len(t.whitespace)

        out, owners = [], []
        for owner, token in pairs:
            known = self._kokoro.tokenizer.known(token.phonemes or "")
            out.append(known + (" " if token.whitespace else ""))
            owners += [owner] * sum(not c.isspace() for c in known)
        return " ".join("".join(out).split()), owners

    def _word_tokens(self, word: str):
        if not word.strip():
            return []
        tokens = self._g2p(word, preprocess=False)[1]
        if tokens:
            tokens[-1].whitespace = " "
        return tokens


class KokoroVoice:
    def __init__(self, engine: KokoroEngine, label: str):
        self.name = label
        self._engine = engine
        self._voice = VOICES[label]

    def speak(self, words: list[str]) -> Clip:
        return self._engine.speak(words, self._voice)
