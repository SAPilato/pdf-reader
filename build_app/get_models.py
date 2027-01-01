"""Downloads the voice and the scan-reading file, and checks that they are the
ones this app was tested with. About 340 MB."""
import hashlib
import urllib.request
from pathlib import Path

MODELS = Path(__file__).resolve().parent.parent / "models"
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
FILES = {
    "kokoro-v1.0.onnx": (
        KOKORO + "kokoro-v1.0.onnx", "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a"),
    "voices-v1.0.bin": (
        KOKORO + "voices-v1.0.bin", "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
    "tessdata/eng.traineddata": (
        "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/eng.traineddata",
        "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"),
}


def right(path: Path, wanted: str) -> bool:
    if not path.exists():
        return False
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == wanted


for name, (url, wanted) in FILES.items():
    path = MODELS / name
    if not right(path, wanted):
        print(f"Downloading {name}…")
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_suffix(".part")
        urllib.request.urlretrieve(url, draft)
        if not right(draft, wanted):
            draft.unlink()
            raise SystemExit(f"{name} is not the file this app was tested with.")
        draft.replace(path)
    print(f"{name}: ok")
