# What goes into the packaged app. Used by build.py.
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent

datas = [
    (str(ROOT / "models" / "kokoro-v1.0.onnx"), "models"),
    (str(ROOT / "models" / "voices-v1.0.bin"), "models"),
    (str(ROOT / "models" / "tessdata" / "eng.traineddata"), "models/tessdata"),
    (str(ROOT / "reader" / "fonts"), "reader/fonts"),
    (str(ROOT / "reader" / "icons"), "reader/icons"),
]
binaries = []
hidden = collect_submodules("reader") + collect_submodules("winrt")
no_tests = lambda name: ".tests" not in name

# These load parts of themselves by name, so PyInstaller cannot see them
for package in ("spacy", "thinc", "en_core_web_sm", "espeakng_loader", "kokoro_onnx", "pymupdf"):
    d, b, h = collect_all(package, filter_submodules=no_tests)
    datas, binaries, hidden = datas + d, binaries + b, hidden + h
datas += collect_data_files("misaki")
hidden += ["misaki.en", "misaki.espeak", "spacy_legacy", "spacy_loggers", "srsly.msgpack.util", "blis.py", "cymem.cymem",
           "preshed.maps", "murmurhash.mrmr"]
for package in ("spacy", "spacy-legacy", "spacy-loggers", "thinc", "en-core-web-sm", "kokoro-onnx", "onnxruntime"):
    datas += copy_metadata(package)

a = Analysis(
    [str(ROOT / "build_app" / "start.py")],
    pathex=[str(ROOT)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hidden,
    excludes=["pytest", "tkinter", "torch", "IPython", "matplotlib"],
)
exe = EXE(
    PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="PDF Reader", console=False,
    icon=str(ROOT / "reader" / "icons" / "app.ico"), upx=False,
)
COLLECT(exe, a.binaries, a.datas, name="PDF Reader", upx=False)
