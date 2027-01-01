"""Makes the app you open with a double-click.

    <env>\\Scripts\\python.exe build_app\\build.py            build and check it
    <env>\\Scripts\\python.exe build_app\\build.py --install  then also put it in place
    <env>\\Scripts\\python.exe build_app\\build.py --zip      or pack it for others, in dist

It is built in a folder with a short path, because Windows cannot load some
parts from a long one.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = Path.home() / ".pdf-reader" / "build"
BUILT = WORK / "dist" / "PDF Reader"
INSTALLED = Path.home() / "PDF Reader"


def build() -> None:
    subprocess.run([sys.executable, str(ROOT / "build_app" / "make_icon.py")], check=True)
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
         "--distpath", str(WORK / "dist"), "--workpath", str(WORK / "work"), str(ROOT / "build_app" / "app.spec")],
        check=True, cwd=ROOT,
    )
    sys.path.insert(0, str(ROOT / "build_app"))
    from licenses import collect

    collect(BUILT / "licenses")
    shutil.copy(ROOT / "LICENSE", BUILT / "LICENSE.txt")


def check(app: Path) -> None:
    """Try every part of the built app, without sound and away from your files."""
    sys.path[:0] = [str(ROOT / "tests")]
    from papers import make_paper, make_scan

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        paper = make_paper(folder / "paper.pdf")
        scan = make_scan(paper, folder / "scan.pdf", pages=1)
        report = folder / "report.json"
        # Without the paths of this Python, so nothing missing goes unnoticed
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV"))}
        env |= {"PDF_READER_FOLDER": str(folder / "data"), "PATH": r"C:\Windows\System32;C:\Windows"}
        done = subprocess.run([str(app / "PDF Reader.exe"), "--check", str(report), str(paper), str(scan)], env=env, timeout=180)
        results = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {}
        for part, result in results.items():
            print(f"{part}: {result}")
        if done.returncode or len(results) != 6:
            sys.exit(f"The built app does not work (code {done.returncode}).")


def pack() -> None:
    """One zip file for others to download."""
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    to = ROOT / "dist" / f"PDF-Reader-{version}-windows.zip"
    to.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for file in sorted(BUILT.rglob("*")):
            if file.is_file():
                z.write(file, Path("PDF Reader") / file.relative_to(BUILT))
    print(f"Packed in {to}, {to.stat().st_size / 1e6:.0f} MB.")


def install() -> None:
    """Put the app in your user folder, with an icon on the desktop."""
    if INSTALLED.exists():
        if not (INSTALLED / "PDF Reader.exe").exists():
            sys.exit(f"{INSTALLED} holds something else. Nothing was changed.")
        old = INSTALLED.with_name("PDF Reader (old)")
        try:
            INSTALLED.rename(old)  # fails while the app is open
        except OSError:
            sys.exit("Close PDF Reader first. Nothing was changed.")
        BUILT.rename(INSTALLED)
        shutil.rmtree(old)
    else:
        BUILT.rename(INSTALLED)
    shutil.rmtree(WORK)  # only leftovers of the build
    exe = INSTALLED / "PDF Reader.exe"
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut("
        "[IO.Path]::Combine([Environment]::GetFolderPath('Desktop'), 'PDF Reader.lnk'));"
        f"$s.TargetPath = '{exe}'; $s.WorkingDirectory = '{INSTALLED}';"
        "$s.Description = 'Reads PDFs out loud'; $s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True)
    print(f"Installed in {INSTALLED}, with an icon on the desktop.")


if __name__ == "__main__":
    build()
    check(BUILT)
    if "--zip" in sys.argv:
        pack()
    if "--install" in sys.argv:
        install()
