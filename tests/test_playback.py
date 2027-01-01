import time

import numpy as np
import pytest

from test_skip_rules import doc_of as paragraphs_of

from reader.extraction import build
from reader.layout import Raw
from reader.playback import Ramp, LOOKAHEAD, Player, change_speed, plan_chunks
from reader.voice.base import RATE, Clip

WORD = 0.2  # seconds


def doc_of(text):
    if isinstance(text, list):  # one string for each paragraph
        return paragraphs_of(*text)
    return build([Raw(w, 0, 0, 0, (0, 0, 1, 1)) for w in text.split()])


class FakeVoice:
    name = "fake"

    def __init__(self, level=0.5):
        self.said, self.level = [], level

    def speak(self, words):
        self.said.append(" ".join(words))
        return Clip(
            np.full(int(len(words) * WORD * RATE), self.level, np.float32),
            [i * WORD for i in range(len(words))],
        )


class FakeStream:
    latency = 0.0

    def abort(self): ...
    def close(self): ...


def wait_for(test, seconds=5):
    end = time.time() + seconds
    while not test():
        assert time.time() < end, "timed out"
        time.sleep(0.005)


@pytest.fixture
def make():
    players = []

    def _make(text, voice=None, **kw):
        p = Player(doc_of(text), voice or FakeVoice(), open_stream=lambda cb: FakeStream(), **kw)
        players.append(p)
        return p

    yield _make
    for p in players:
        p.close()


def hear(player, seconds):
    """Pull sound the way the speakers do, waiting whenever it is not ready."""
    step, heard = RATE // 50, []
    for _ in range(round(seconds * 50)):
        out = np.zeros(step, np.float32)
        player.fill(out)
        while player.status().waiting:
            time.sleep(0.002)
            player.fill(out)
        heard.append(out.copy())
    return np.concatenate(heard)


def test_word_follows_the_sound(make):
    p = make("One two three four five six.")
    p.play()
    for n in range(6):
        hear(p, WORD / 2)
        assert p.status().word == n
        hear(p, WORD / 2)


@pytest.mark.parametrize("speed", [0.5, 1.5, 3.0])
def test_word_follows_the_sound_at_other_speeds(make, speed):
    p = make("One two three four five six.", speed=speed, sentence_pause=0)
    p.play()
    hear(p, 3.5 * WORD / speed)
    assert p.status().word == 3


def test_no_gap_between_sentences(make):
    p = make("One two. Three four. Five six.", sentence_pause=0)
    wait_for(lambda: len(p._fast) == 3)
    p.play()
    sound = np.zeros(int(6 * WORD * RATE), np.float32)
    p.fill(sound)
    assert (sound > 0).all()


def test_pause_between_sentences(make):
    p = make("One two. Three four.", sentence_pause=0.5)
    p.play()
    sound = hear(p, 2 * WORD + 0.5)
    assert (sound[-int(0.45 * RATE) :] == 0).all()


def test_next_sentences_are_made_ahead(make):
    voice = FakeVoice()
    make("A b. " * 20, voice)
    wait_for(lambda: len(voice.said) >= LOOKAHEAD)
    time.sleep(0.05)
    assert len(voice.said) == LOOKAHEAD


def test_start_from_clicked_word(make):
    voice = FakeVoice()
    p = make("One two three four. Five six.", voice)
    p.go_to_word(2)
    p.play()
    hear(p, WORD / 2)
    assert p.status().word == 2
    assert "three four." in voice.said


def test_sentence_back_and_forward(make):
    p = make("One two. Three four. Five six.")
    p.move_sentence(1)
    assert p.status().word == 2
    p.move_sentence(5)
    assert p.status().word == 4
    p.move_sentence(-1)
    assert p.status().word == 2


def test_speed_change_keeps_the_word(make):
    p = make("One two three four five six seven eight.")
    p.play()
    hear(p, 4.5 * WORD)
    p.set_speed(2)
    wait_for(lambda: (p._piece, 2, p._sentence_pause) in p._fast)
    hear(p, 0.02)
    assert p.status().word == 4


def test_speed_limits(make):
    p = make("One.")
    p.set_speed(9)
    assert p.speed == 3
    p.set_speed(0.1)
    assert p.speed == 0.5


def test_pause_keeps_the_place_and_end_restarts(make):
    p = make("One two three.", sentence_pause=0)
    p.play()
    hear(p, 1.5 * WORD)
    p.pause()
    assert not hear(p, 0.1).any()
    assert p.status().word == 1
    p.play()
    hear(p, 2 * WORD)
    assert p.status().finished and not p.status().playing
    p.play()
    assert p.status().word == 0


def test_new_voice_carries_on_from_the_same_word(make):
    p = make("One two three four.")
    p.play()
    hear(p, 2.5 * WORD)
    p.set_voice(FakeVoice(level=0.9))
    assert p.status().word == 2
    assert hear(p, 0.1).max() == pytest.approx(0.9)


def test_voice_failure_is_reported_and_reading_goes_on(make):
    class Broken(FakeVoice):
        def speak(self, words):
            if "two." in words:
                raise RuntimeError("boom")
            return super().speak(words)

    p = make("One two. Three four.", Broken())
    p.play()
    hear(p, 1.0)
    assert "boom" in p.status().error
    assert p.status().word >= 2


def test_failure_before_play_is_still_reported(make):
    class Broken(FakeVoice):
        def speak(self, words):
            raise RuntimeError("boom")

    p = make("One two.", Broken())
    end = time.time() + 5
    while not p.status().error and time.time() < end:
        time.sleep(0.005)
    p.play()
    assert "boom" in p.status().error


def test_skipped_words_are_not_said(make):
    voice = FakeVoice()
    p = make("Pumps move fluid [12], which helps. [9] Done now.", voice, skipped={3, 6}, sentence_pause=0)
    p.play()
    seen = []
    for _ in range(7):
        hear(p, WORD / 2)
        seen.append(p.status().word)
        hear(p, WORD / 2)
    assert seen == [0, 1, 2, 4, 5, 7, 8]
    assert voice.said == ["Pumps move fluid, which helps.", "Done now."]


def test_whole_skipped_sentences_are_passed_over(make):
    p = make("One two. Three four. Five six.", skipped={2, 3})
    p.move_sentence(1)
    assert p.status().word == 4
    p.move_sentence(-1)
    assert p.status().word == 0
    p.go_to_word(2)
    assert p.status().word == 4


def test_changing_a_rule_while_reading_keeps_the_place(make):
    p = make("One two three four five six. Seven eight.")
    p.play()
    hear(p, 2.5 * WORD)
    position = p._pos
    p.set_skipped({7})  # a later sentence, so this one plays on
    assert p._pos == position and p.status().word == 2
    p.set_skipped({4})
    assert p.status().word == 2 and p.status().playing
    p.set_skipped(set(range(8)))
    assert not p.status().playing


def test_everything_skipped_does_nothing(make):
    p = make("One two.", skipped={0, 1})
    p.play()
    p.move_sentence(1)
    p.go_to_word(1)
    assert not p.status().playing


def test_long_sentences_are_cut_without_losing_words():
    doc = doc_of("A device comprising " + "a part, " * 60 + "and a lid.")
    chunks = plan_chunks(doc)
    assert len(chunks) > 3
    assert max(len(c.words) for c in chunks) <= 36
    assert [i for c in chunks for i in c.words] == list(range(len(doc.words)))
    assert [c.ends_sentence for c in chunks].count(True) == 1


@pytest.mark.parametrize("speed", [0.5, 1.5, 3.0])
def test_speed_does_not_change_pitch(speed):
    tone = np.sin(2 * np.pi * 220 * np.arange(RATE * 3) / RATE).astype(np.float32) * 0.3
    out = change_speed(tone, speed)
    assert len(out) == pytest.approx(len(tone) / speed, rel=0.02)
    mid = out[len(out) // 4 : 3 * len(out) // 4]
    peak = np.argmax(np.abs(np.fft.rfft(mid * np.hanning(len(mid))))) * RATE / len(mid)
    assert peak == pytest.approx(220, abs=3)


def test_paragraph_jumps(make):
    p = make(["One two. Three four.", "Five six. Seven eight.", "Nine ten."])
    at = lambda: p.status().word  # noqa: E731
    p.move_paragraph(1)
    assert at() == 4
    p.move_sentence(1)
    assert at() == 6
    p.move_paragraph(-1)  # first to the start of this paragraph
    assert at() == 4
    p.move_paragraph(-1)
    assert at() == 0
    p.move_paragraph(-1)
    assert at() == 0
    p.go_to_word(9)
    p.move_paragraph(1)  # there is no next one, so stay here
    assert at() == 9


def test_paragraph_jump_skips_a_skipped_paragraph(make):
    p = make(["One two.", "Skip me.", "Five six."], skipped={2, 3})
    p.move_paragraph(1)
    assert p.status().word == 4


def test_repeat_goes_to_the_start_of_this_sentence(make):
    p = make("One two. Three four five six.")
    p.go_to_word(4)
    p.repeat_sentence()
    assert p.status().word == 2


@pytest.mark.parametrize("speed", [0.5, 1, 2])
def test_pause_is_as_long_as_you_set_at_any_speed(make, speed):
    p = make("One two. Three four.", speed=speed, sentence_pause=0.5)
    p.play()
    sound = hear(p, 2 * WORD / speed + 0.5 + WORD / speed)
    quiet = np.abs(sound) < 1e-4
    longest = run = 0
    for q in quiet:
        run = run + 1 if q else 0
        longest = max(longest, run)
    assert longest / RATE == pytest.approx(0.5, abs=0.12)


def test_changing_the_pause_does_not_lose_your_place(make):
    p = make("One two three. Four five.", sentence_pause=0)
    p.play()
    hear(p, WORD * 1.5)
    p.set_pause(1.0)
    hear(p, WORD)
    assert p.status().word == 2 and p.status().playing


def test_slow_ramp():
    ramp, speed = Ramp(), 1.0
    steps = []
    for second in range(60 * 30):
        new = ramp.listen(1, speed, minutes=5, limit=1.25)
        if new:
            speed = new
            steps.append((second + 1, new))
    assert steps == [(300, 1.1), (600, 1.2), (900, 1.25)]
    assert ramp.listen(9999, 2.0, minutes=5, limit=1.25) is None  # never slows you down
