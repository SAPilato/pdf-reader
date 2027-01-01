"""Backup voices: the ones already installed in Windows."""
from __future__ import annotations

import asyncio
import io
import wave

import numpy as np

from .base import RATE, Clip, fill_gaps
from .speech_text import spoken_words


def installed() -> list[str]:
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer

    return [
        v.display_name
        for v in SpeechSynthesizer.all_voices
        if v.language.lower().startswith("en")
    ]


class WindowsVoice:
    def __init__(self, name: str):
        self.name = name

    def speak(self, words: list[str]) -> Clip:
        spoken = spoken_words(words)
        if not any(c.isalnum() for w in spoken for c in w):
            return Clip(np.zeros(RATE // 10, np.float32), [0.0] * len(words))
        data, cues = asyncio.run(self._synthesize(" ".join(spoken)))
        with wave.open(io.BytesIO(data)) as f:
            rate = f.getframerate()
            audio = np.frombuffer(f.readframes(f.getnframes()), np.int16)
        audio = audio.astype(np.float32) / 32768
        if rate != RATE:
            count = int(len(audio) * RATE / rate)
            audio = np.interp(
                np.arange(count) * rate / RATE, np.arange(len(audio)), audio
            ).astype(np.float32)

        owner_at = [i for i, w in enumerate(spoken) for _ in range(len(w) + 1)]
        starts: list[float | None] = [None] * len(words)
        for position, seconds in cues:
            owner = owner_at[min(position, len(owner_at) - 1)]
            if starts[owner] is None:
                starts[owner] = seconds
        return Clip(audio, fill_gaps(starts, len(audio) / RATE))

    async def _synthesize(self, text: str):
        from winrt.windows.media.core import SpeechCue
        from winrt.windows.media.speechsynthesis import SpeechSynthesizer
        from winrt.windows.storage.streams import DataReader

        synth = SpeechSynthesizer()
        synth.voice = next(
            v for v in SpeechSynthesizer.all_voices if v.display_name == self.name
        )
        synth.options.include_word_boundary_metadata = True
        stream = await synth.synthesize_text_to_stream_async(text)
        cues = []
        for track in stream.timed_metadata_tracks:
            for cue in track.cues:
                cue = cue.as_(SpeechCue)
                if cue.start_position_in_input is not None:
                    cues.append(
                        (cue.start_position_in_input, cue.start_time.total_seconds())
                    )
        reader = DataReader(stream.get_input_stream_at(0))
        await reader.load_async(stream.size)
        data = bytearray(stream.size)
        reader.read_bytes(data)
        return bytes(data), cues
