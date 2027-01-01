"""Collects the licenses of everything inside the packaged app."""
import importlib.metadata
import re
import shutil
import sys
from pathlib import Path

ONLY_FOR_BUILDING = {"pytest", "pyinstaller", "pyinstaller-hooks-contrib", "altgraph", "pefile", "pywin32-ctypes",
                     "iniconfig", "pluggy"}
OTHER_PARTS = [
    ("Python", f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}", "PSF-2.0", "https://www.python.org"),
    ("Kokoro-82M voice model", "1.0", "Apache-2.0", "https://huggingface.co/hexgrad/Kokoro-82M"),
    ("Tesseract English data (tessdata_fast)", "", "Apache-2.0", "https://github.com/tesseract-ocr/tessdata_fast"),
    ("eSpeak NG (in espeakng-loader)", "", "GPL-3.0-or-later", "https://github.com/espeak-ng/espeak-ng"),
    ("Qt (in PySide6)", "", "LGPL-3.0-only", "https://code.qt.io"),
    ("OpenDyslexic font", "", "OFL-1.1", "https://opendyslexic.org"),
]


# These do not say it in their own details
KNOWN = {"kokoro-onnx": "MIT", "pymupdf4llm": "AGPL-3.0 (an empty part of PyMuPDF)",
         "pymupdf_layout": "AGPL-3.0 (an empty part of PyMuPDF)", "pymupdf": "AGPL-3.0"}


def license_of(data) -> str:
    if data["Name"] in KNOWN:
        return KNOWN[data["Name"]]
    if text := data.get("License-Expression"):
        return text
    for line in data.get_all("Classifier") or []:
        if line.startswith("License ::"):
            return line.split("::")[-1].strip()
    return ((data.get("License") or "").splitlines() or ["see its web page"])[0][:80]


def link_of(data) -> str:
    links = [u.split(",", 1)[1].strip() for u in data.get_all("Project-URL") or []]
    code = [u for u in links if re.search("github|gitlab|codeberg", u)]
    return (code or links or [data.get("Home-page") or f"https://pypi.org/project/{data['Name']}/"])[0]


def collect(to: Path) -> None:
    shutil.rmtree(to, ignore_errors=True)
    to.mkdir(parents=True)
    rows = list(OTHER_PARTS)
    for dist in importlib.metadata.distributions():
        name = dist.metadata["Name"]
        if name.lower() in ONLY_FOR_BUILDING:
            continue
        rows.append((name, dist.version, license_of(dist.metadata), link_of(dist.metadata)))
        for n, file in enumerate(f for f in dist.files or [] if re.search("licen[sc]e|copying|notice|gpl", f.name, re.I)
                                 and f.suffix.lower() not in (".py", ".pyc")):
            source = Path(dist.locate_file(file))
            if source.is_file():
                shutil.copy(source, to / f"{name}-{n}-{file.name}{'' if file.suffix else '.txt'}")
    shutil.copy(Path(__file__).resolve().parent.parent / "reader" / "fonts" / "OFL.txt", to / "OpenDyslexic-OFL.txt")
    lines = ["PDF Reader is made with these parts. Thank you to everyone who made them.",
             "The web pages have their source code. The license texts are in this folder.", ""]
    for name, version, kind, link in sorted(rows, key=lambda r: r[0].lower()):
        lines.append(f"{name} {version}".strip() + f"\n    {kind}\n    {link}")
    (to / "PARTS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    collect(Path(sys.argv[1]))
