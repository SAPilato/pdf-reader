import pytest

from reader.voice.speech_text import spoken_words


@pytest.mark.parametrize(
    "text, said",
    [
        ("is 12 mm wide", "is 12 millimeters wide"),
        ("is 1 mm wide", "is 1 millimeter wide"),
        ("(12 mm).", "(12 millimeters)."),
        ("a 12mm gap", "a 12 millimeters gap"),
        ("a 12-mm gap", "a 12 millimeter gap"),
        ("at 5 m/s now", "at 5 meters per second now"),
        ("of 3 mm2 each", "of 3 square millimeters each"),
        ("at 250 °C, then", "at 250 degrees Celsius, then"),
        ("use 5 μm beads", "use 5 micrometers beads"),
        ("use 5 µm beads", "use 5 micrometers beads"),
        ("±0.5 mm", "plus or minus 0.5 millimeters"),
        ("x ≤ 3", "x less than or equal to 3"),
        ("3–7 days", "3 to 7 days"),
        ("the angle θ", "the angle theta"),
        ("about 10⁶ Pa", "about 10 to the power of 6 pascals"),
        ("about 10⁻³ of", "about 10 to the power of minus 3 of"),
        ("so x² is", "so x squared is"),
        ("is 25 mm² in", "is 25 square millimeters in"),
    ],
)
def test_said_clearly(text, said):
    assert " ".join(spoken_words(text.split())) == said


@pytest.mark.parametrize(
    "text",
    ["The housing 12 is open.", "I am here", "See Fig. 3. The pump", "claim 12. m", "two-stage [12]"],
)
def test_left_alone(text):
    assert spoken_words(text.split()) == text.split()


def test_one_result_per_word():
    words = "– 12 mm ± 3 % of α".split()
    assert len(spoken_words(words)) == len(words)
