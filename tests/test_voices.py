"""Uses the real voices, so it is slower than the other tests."""
import numpy as np
import pytest

from reader.voice.base import RATE
from reader.voice.kokoro import MODELS, VOICES, KokoroEngine, KokoroVoice
from reader.voice.windows import WindowsVoice, installed

TEXTS = [
    "The housing 12 is 12 mm wide, as shown in Fig. 3.",
    "Smith et al. (2021) reported a 3.5% rise [12], e.g. at 250 °C ± 2 °C.",
    "We set x = 3.2 and α ≤ 0.05 (see https://example.com/a_b?c=1).",
    "[0045] In U.S. Pat. No. 5,123,456 — the so-called “two-stage” process …",
    "[12](see below) 1. A housing",
]


@pytest.fixture(scope="module", params=["Kokoro", "Windows"])
def voice(request):
    if request.param == "Windows":
        names = installed()
        if not names:
            pytest.skip("no Windows voice")
        return WindowsVoice(names[0])
    if not (MODELS / "kokoro-v1.0.onnx").exists():
        pytest.skip("no Kokoro model")
    return KokoroVoice(KokoroEngine(), "Heart")


@pytest.mark.parametrize("text", TEXTS)
def test_every_word_gets_a_time(voice, text):
    words = text.split()
    clip = voice.speak(words)
    length = len(clip.audio) / RATE
    assert clip.audio.dtype == np.float32 and np.abs(clip.audio).max() > 0.05
    assert len(clip.starts) == len(words)
    assert clip.starts == sorted(clip.starts)
    assert clip.starts[-1] <= length
    sayable = [s for s, w in zip(clip.starts, words) if any(c.isalnum() for c in w)]
    # Windows says "No. 5" as one unit, so it may share a time now and then
    shared = 1 if isinstance(voice, WindowsVoice) else 0
    assert len(set(sayable)) >= len(sayable) - shared


def test_nothing_sayable_is_just_silence(voice):
    clip = voice.speak(["…", "—"])
    assert len(clip.starts) == 2


def test_very_long_piece(voice):
    words = ("piezoelectric microcontroller assembly " * 15).split()
    clip = voice.speak(words)
    assert len(set(clip.starts)) == len(words)


def test_all_listed_kokoro_voices_exist():
    if not (MODELS / "voices-v1.0.bin").exists():
        pytest.skip("no Kokoro model")
    assert set(VOICES.values()) <= set(np.load(MODELS / "voices-v1.0.bin").keys())
