# PDF Reader

A Windows app that **reads PDFs out loud** and highlights each word as you hear it.
Made for research papers and patents.

![A paper open in PDF Reader, with the sentence in yellow and the word in orange](docs/page.png)

**[Download the newest version](../../releases/latest)**

## Install

1. Download the **PDF-Reader-…-windows.zip** file from the link above.
2. Right-click it and pick **Extract All**.
3. Open the **PDF Reader** folder and double-click **PDF Reader**.

- It needs Windows 10 or 11 (64-bit) and about 1 GB of space.
- Keep all the files in the folder together.
- **Windows may say "Windows protected your PC".** The app is not signed, because a certificate costs
  money. To open it anyway, click **More info**, then **Run anyway**.

## What it does

- **Natural voice** with no internet needed. Speed from 0.5x to 3x, at the same pitch.
- **Shows the real page.** The sentence has one color, the word a stronger one. Click a word to read from there.
- **Skips what you don't want to hear:** citations, page numbers, headers, footnotes, references, tables,
  captions, links, and patent paragraph and line numbers. Each has its own switch.
- **Skipped text is dimmed, never hidden.** Measurements such as "12 mm" are always read.
- **Your own skip rules,** with a preview of every match.
- **Focus mode:** one large sentence at a time. Change the font (OpenDyslexic is included), size, spacing and colors.
- **Scans:** turns pictures of text into words.
- **Remembers** your place in every PDF.

## Shortcuts

| Key | What it does |
| --- | --- |
| Space | Play or pause |
| Left / Right | Back or forward one sentence |
| Ctrl + Left / Right | Back or forward one paragraph |
| Up / Down | Faster or slower |
| R | Repeat the sentence |
| F | Focus mode |
| Ctrl + D | Dark mode |

You can change them in **Settings**.

## Privacy

- Everything runs on your computer. Your PDFs are never uploaded, and never changed.
- Your settings, places and recent files are in the `.pdf-reader` folder in your user folder.
- To remove the app, delete its folder. Delete `.pdf-reader` too if you want your settings gone.

## Known limits

- English only.
- It has mostly been tested on PDFs made for testing. Unusual pages may be read in the wrong order.
- In scans, small raised numbers can be wrong: "10⁶" may be read as "10 degrees". Check the page when a number matters.

Found a mistake? [Open an issue](../../issues) with the page and the words. Please don't attach private PDFs.

## Build it yourself

You need Windows and [uv](https://docs.astral.sh/uv/). Use PowerShell in the folder with the code.
The Python environment goes in a short path, because Windows cannot load some parts from a long one.

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.pdf-reader\env"
uv sync --python 3.12
$py = "$HOME\.pdf-reader\env\Scripts\python.exe"
& $py build_app\get_models.py      # the voice, about 340 MB
& $py -m reader                    # run it
& $py -m pytest                    # test it
& $py build_app\build.py --zip     # make the app, in dist
```

- `reader/` is the app. Reading pages, skip rules, voice and window are separate parts.
- `tests/test_skip_rules.py` lists what must never be skipped. Add a case there first when you change a rule.

## License

[GNU AGPL 3.0](LICENSE). You may use, share and change it. If you share a changed version, share its code too.

It is built with [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M), [PyMuPDF](https://github.com/pymupdf/PyMuPDF),
[Tesseract](https://github.com/tesseract-ocr/tesseract), [PySide6](https://doc.qt.io/qtforpython-6/),
[eSpeak NG](https://github.com/espeak-ng/espeak-ng), [pedalboard](https://github.com/spotify/pedalboard),
[OpenDyslexic](https://opendyslexic.org) and others. The full list is in the app's `licenses` folder.
