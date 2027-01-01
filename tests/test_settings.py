import json

from reader.settings import ACTIONS, LIMITS, Settings, SettingsFile, default_keys


def test_settings_are_saved_and_loaded(tmp_path):
    f = SettingsFile(tmp_path / "s.json")
    assert f.values == Settings() and f.message is None
    f.values.dark, f.values.size, f.values.font = True, 60, "Verdana"
    f.values.colors["dark"]["word"] = "#123456"
    f.values.keys["play"] = "P"
    f.save()
    again = SettingsFile(tmp_path / "s.json").values
    assert again == f.values
    assert again.color("word") == "#123456"


def test_strange_values_fall_back(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({
        "dark": "yes", "size": 9000, "line": None, "speed": True, "pause": 1, "font": 3, "unknown": 1,
        "colors": {"light": {"word": "red", "text": "#000000"}}, "keys": {"play": 5, "nothing": "X"},
    }), encoding="utf-8")
    s = SettingsFile(path).values
    assert (s.dark, s.size, s.line, s.speed, s.pause, s.font) == (False, 96, 1.4, 1.0, 1.0, "OpenDyslexic")
    assert s.colors["light"]["word"] == "#ffab2e" and s.colors["light"]["text"] == "#000000"
    assert s.keys == default_keys()


def test_broken_file_is_kept_aside(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("[oops", encoding="utf-8")
    f = SettingsFile(path)
    assert f.values == Settings() and "broken" in f.message
    assert [p.read_text(encoding="utf-8") for p in tmp_path.glob("*broken*")] == ["[oops"]


def test_new_shortcut_does_not_take_over_yours(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"keys": {"play": "F"}}), encoding="utf-8")
    keys = SettingsFile(path).values.keys
    assert keys["play"] == "F" and keys["focus"] == ""


def test_defaults_are_sound():
    keys = [k for k in default_keys().values()]
    assert len(set(keys)) == len(keys) == len(ACTIONS)
    assert (keys[0], keys[1], keys[2]) == ("Space", "Left", "Right")
    s = Settings()
    assert all(low <= getattr(s, name) <= high for name, (low, high) in LIMITS.items())
    s.colors["light"]["word"] = "#000000"
    assert Settings().colors["light"]["word"] != "#000000"
