"""Does every part of the app work? Used on the packaged app, which could be
missing a piece. Makes no sound.

    "PDF Reader.exe" --check report.json normal.pdf scan.pdf
"""
from __future__ import annotations

import json
import time
import traceback
from pathlib import Path


def check(args: list[str]) -> int:
    report, normal, scan = Path(args[0]), args[1], args[2]
    results: dict[str, str] = {}

    def part(name, work) -> None:
        start = time.monotonic()
        try:
            results[name] = f"ok, {work()} ({time.monotonic() - start:.1f} s)"
        except Exception:
            results[name] = "FAILED\n" + traceback.format_exc()
        report.write_text(json.dumps(results, indent=2), encoding="utf-8")

    def voices() -> str:
        from .window import load_voices

        found, problem = load_voices()
        assert not problem, problem
        names = ["Heart", next(n for n in found if "(Windows)" in n)]
        for name in names:
            clip = found[name]().speak("The gap was 12 mm wide. Xylotrope.".split())
            assert abs(clip.audio).max() > 0.05, f"{name} is silent"
            assert clip.starts == sorted(clip.starts) and clip.starts[-1] > 0.5
        return ", ".join(found)

    def pages() -> str:
        from .extraction import extract, make_pool

        pool = make_pool()
        try:
            text = extract(normal, pool=pool)
            assert len(text.words) > 100
            assert pool.submit(_layout_model).result(), "the layout model is missing"
            assert pool.submit(_helper_name).result() != "MainProcess"
        finally:
            pool.shutdown()
        from .skip_rules import find_skips

        kinds = {s.rule for s in find_skips(text)}
        assert {"citations", "captions", "tables"} <= kinds, kinds
        return f"{len(text.words)} words"

    def scans() -> str:
        from . import ocr
        from .extraction import make_pool

        pool = make_pool()
        try:
            found = ocr.read_file(scan, [0], pool, folder=report.parent / "check-ocr")
        finally:
            pool.shutdown()
        assert len(found[0].words) > 100
        return f"{len(found[0].words)} words"

    def sound() -> str:
        import sounddevice

        from .playback import open_speakers

        stream = open_speakers(lambda out: out.fill(0))
        stream.close()
        return sounddevice.query_devices(kind="output")["name"]

    def speed() -> str:
        import numpy as np

        from .playback import change_speed

        tone = np.sin(np.arange(24000) * 0.05).astype(np.float32)
        return f"{len(tone)} to {len(change_speed(tone, 2.0))} samples"

    def looks() -> str:
        from PySide6.QtGui import QFontDatabase, QIcon
        from PySide6.QtWidgets import QApplication

        from .focus_view import load_fonts
        from .theme import ICONS

        app = QApplication.instance() or QApplication([])
        load_fonts()
        assert "OpenDyslexic" in QFontDatabase.families()
        assert not QIcon(f"{ICONS}/check.svg").pixmap(20, 20).isNull()
        assert not QIcon(f"{ICONS}/app.ico").isNull()
        return app.style().name()

    for name, work in (("voices", voices), ("pages", pages), ("scans", scans), ("sound", sound), ("speed", speed),
                       ("looks", looks)):
        part(name, work)
    return any(r.startswith("FAILED") for r in results.values())


def _helper_name() -> str:
    import multiprocessing

    return multiprocessing.current_process().name


def _layout_model() -> bool:
    import pymupdf
    import pymupdf.layout  # noqa: F401

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for n in range(12):
            page.insert_text((60, 80 + 14 * n), "A few words of text to look at on this page.")
        page.get_layout()
        return bool(page.layout_information)
