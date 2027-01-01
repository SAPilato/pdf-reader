"""Makes realistic test PDFs: a two-column paper and a two-column patent.

Words are placed one by one and lines are justified, like a real typeset page.
Markup inside text: ^12^ is a superscript.
"""
import re

import pymupdf

FONT, BOLD = "tiro", "tibo"
W, H = 612, 792


def width(text, size, font=FONT):
    return pymupdf.get_text_length(text, font, size)


def put_word(page, x, y, word, size, font):
    """Draw one word, with its superscripts. Returns where it ends."""
    for n, part in enumerate(re.split(r"\^", word)):
        if not part:
            continue
        s, dy = (size * 0.65, size * 0.36) if n % 2 else (size, 0)
        page.insert_text((x, y - dy), part, fontsize=s, fontname=font)
        x += width(part, s, font)
    return x


def word_width(word, size, font):
    return sum(
        width(p, size * 0.65 if n % 2 else size, font)
        for n, p in enumerate(re.split(r"\^", word))
    )


def set_lines(text, size, room, font=FONT):
    lines, line, used = [], [], 0.0
    space = width(" ", size, font)
    for word in text.split():
        w = word_width(word, size, font)
        if line and used + space + w > room:
            lines.append(line)
            line, used = [], 0.0
        used += w + (space if line else 0)
        line.append(word)
    return lines + [line]


def put_line(page, x, y, words, size, room, font=FONT, justify=True, center=False):
    space = width(" ", size, font)
    used = sum(word_width(w, size, font) for w in words)
    if justify and len(words) > 1:
        space = min((room - used) / (len(words) - 1), space * 3)
    if center:
        x += (room - used - space * (len(words) - 1)) / 2
    for word in words:
        x = put_word(page, x, y, word, size, font) + space


def put_text(page, x, y, text, size, room, font=FONT, center=False, lead=1.2):
    """Returns the y for the next line."""
    lines = set_lines(text, size, room, font)
    for i, words in enumerate(lines):
        put_line(page, x, y, words, size, room, font, i < len(lines) - 1 and not center, center)
        y += size * lead
    return y


INTRO = [
    "Microfluidic pumps move small volumes of fluid through narrow channels [12]. Early designs relied on external "
    "pressure sources [3-7], which limited their use outside the laboratory (Smith et al., 2021). The gap between the "
    "plates was 12 mm and the flow rate rose by 3.5 percent when the temperature reached 250 °C.",
    "Later work replaced the external source with a piezoelectric actuator.^12^ The actuator bends when a voltage is "
    "applied, and the membrane follows it. As shown in Fig. 3, the stroke volume depends on the drive voltage, and the "
    "area of the membrane was 25 mm^2^ in every device. The pressure reached 10^6^ Pa in the strongest design^3,4^ tested.",
    "We follow the method described in [9] and extend it to larger channels. Values of x in the range [0, 1] were "
    "sampled at random. Code is available at https://github.com/example/pumps and the data at "
    "doi:10.1234/abcd.5678 for all readers.",
]
METHODS = [
    "The housing was milled from a single block of acrylic and sealed with a silicone gasket. Each channel was 0.5 mm "
    "deep and 2 mm wide. We used Eq. (4) to estimate the flow rate at each step, and we repeated every "
    "measurement 5 times before the chamber was cleaned with water.",
    "Figure 2 shows that the flow rate increases with voltage until the membrane reaches its limit. Table 1 lists the "
    "parameters used in every run. The pump failed in 3 of 40 runs, and each failure was traced to a cracked seal "
    "near the inlet of the device.",
    "A second group of devices was tested at a higher temperature to study the effect of heat on the seal. No device "
    "leaked during the first 48 hours, although two lost pressure after a week of continuous operation.",
]
REFERENCES = [
    "[1] A. Smith and B. Jones. Small pumps for small fluids. Journal of Flow, 12(3):45-67, 2019.",
    "[2] C. Lee, D. Park, and E. Kim. Piezoelectric membranes in practice. In Proc. Actuators, pages 1-9, 2020.",
    "[3] J. Smith, K. Brown, and L. White. Pressure sources for microfluidics. Lab Notes, 8:100-112, 2021.",
    "[4] M. Garcia. Sealing methods for acrylic devices. Materials Today, 5(1):20-31, 2018.",
]
TABLE = [
    ["Device", "Voltage", "Flow rate", "Loss"],
    ["A", "5.0", "1.25", "0.3"],
    ["B", "10.0", "2.50", "0.4"],
    ["C", "15.0", "3.75", "0.6"],
    ["D", "20.0", "4.10", "0.9"],
]


class Paper:
    """Flows paragraphs down two columns, page after page."""

    left, right, room = 54, 318, 240

    def __init__(self, path, body=10):
        self.pdf, self.path, self.body = pymupdf.open(), path, body
        self.number = 0
        self.new_page()

    def new_page(self):
        self.number += 1
        self.page = self.pdf.new_page(width=W, height=H)
        put_text(self.page, 54, 36, "J. Smith et al. / Journal of Small Pumps", 8, 300)
        put_text(self.page, 296, 766, str(100 + self.number), 9, 40)
        self.top, self.bottom = 64, 740
        self.x, self.y = self.left, self.top

    def start_columns(self, y):
        self.top = self.y = y

    def next_column(self):
        if self.x == self.left:
            self.x, self.y = self.right, self.top
        else:
            self.new_page()
        self.limit = self.bottom

    def paragraph(self, text, size=None, font=FONT, after=6, indent=10):
        size = size or self.body
        text_lines = set_lines(text, size, self.room - indent, font)
        for i, words in enumerate(text_lines):
            if self.y > self.bottom - (self.note_space() if self.x == self.left else 0):
                self.next_column()
            pad = indent if i == 0 else 0
            put_line(
                self.page, self.x + pad, self.y, words, size, self.room - pad, font,
                i < len(text_lines) - 1,
            )
            self.y += size * 1.2
        self.y += after

    def note_space(self):
        return 40 if self.number == 1 else 0

    def heading(self, text):
        self.y += 6
        self.paragraph(text, 11, BOLD, 4, 0)

    def save(self):
        self.pdf.save(self.path)
        self.pdf.close()
        return self.path


def make_paper(path):
    p = Paper(path)
    y = put_text(p.page, 54, 80, "A Study of Piezoelectric Membrane Pumps for Small Channels", 17, 504, BOLD, True)
    y = put_text(p.page, 54, y + 6, "Jane Smith^1^ and Karl Brown^2^", 11, 504, center=True)
    y = put_text(
        p.page, 90, y + 10,
        "Abstract. We present a pump that moves fluid without an external pressure source. The pump is small, quiet and "
        "easy to build, and it runs for a week on one battery. We describe the design, test it in the laboratory and "
        "compare it with earlier pumps.", 9.5, 432,
    )
    p.start_columns(y + 16)
    # A footnote at the bottom of the first column
    p.page.draw_line((54, 712), (130, 712), width=0.5)
    put_text(p.page, 54, 724, "^1^ Present address: Institute of Small Things, Example City. This work was done earlier.", 8, 240)
    p.heading("1 Introduction")
    for t in INTRO:
        p.paragraph(t)
    p.heading("2 Methods")
    for t in METHODS:
        p.paragraph(t)
    # A figure and its caption at the top of the next column
    p.next_column()
    p.page.draw_rect((p.x, p.y, p.x + 240, p.y + 110), color=(0, 0, 0), fill=(0.9, 0.9, 0.95))
    p.y += 124
    p.paragraph(
        "Figure 2. Flow rate against drive voltage for four devices. Error bars show one standard deviation.", 8.5,
        after=12, indent=0,
    )
    p.paragraph(METHODS[0] + " " + METHODS[2])
    p.paragraph("Table 1: Parameters used in every run.", 8.5, after=4, indent=0)
    p.page.draw_line((p.x, p.y - 8), (p.x + 240, p.y - 8), width=0.8)
    for n, row in enumerate(TABLE):
        for c, cell in enumerate(row):
            p.page.insert_text((p.x + 4 + c * 62, p.y + 2), cell, fontsize=8.5, fontname=FONT)
        if n in (0, len(TABLE) - 1):
            p.page.draw_line((p.x, p.y + 6), (p.x + 240, p.y + 6), width=0.5)
        p.y += 13
    p.y += 14
    p.heading("3 Results")
    for t in (METHODS[1], INTRO[0], METHODS[2], INTRO[1], METHODS[0]):
        p.paragraph(t)
    p.heading("References")
    for t in REFERENCES:
        p.paragraph(t, 8.5, after=3, indent=0)
    p.heading("Appendix A")
    p.paragraph("The appendix gives the full list of parts and explains how to build the pump at home.")
    return p.save()


PATENT = [
    "[0045] Referring now to FIG. 3, the pump assembly 10 includes a housing 12 having an inlet 14 and an outlet 16. The "
    "housing 12 is 12 mm wide and 30 mm long. A flexible membrane 18 is disposed within the housing 12 and is "
    "movable between a first position and a second position.",
    "[0046] In one embodiment, the microcontroller 104 receives a pressure signal from the sensor 20 and adjusts a "
    "drive voltage between 5 V and 12 V. The valve 22 opens when the pressure exceeds 15 kPa, and it closes again "
    "after 10 seconds.",
    "[0047] FIG. 4 is a perspective view of the membrane 18 in the second position. The membrane 18 may be made of "
    "silicone, rubber or any other flexible material known in the art, and it may have a thickness of about 0.5 mm.",
    "[0048] It will be understood that the foregoing description is illustrative only, and that many changes may be "
    "made without departing from the scope of the invention as set out in the claims that follow.",
]
CLAIMS = [
    "1. A pump assembly comprising: a housing having an inlet and an outlet; a flexible membrane disposed within the "
    "housing; and a microcontroller configured to adjust a drive voltage.",
    "2. The pump assembly of claim 1, wherein the housing is 12 mm wide.",
    "3. The pump assembly of claim 2, wherein the membrane is silicone.",
]


def make_patent(path, repeat=5):
    """Two columns with line numbers 5, 10, 15... in the gap between them."""
    pdf = pymupdf.open()
    size, lead, room = 10, 11, 250
    lines = []
    text = PATENT * repeat
    for t in text:
        ws = set_lines(t, size, room)
        lines += [(w, i == len(ws) - 1) for i, w in enumerate(ws)]
    lines.append((["What", "is", "claimed", "is:"], True))
    for t in CLAIMS:
        ws = set_lines(t, size, room)
        lines += [(w, i == len(ws) - 1) for i, w in enumerate(ws)]
    at, column = 0, 1
    while at < len(lines):
        page = pdf.new_page(width=W, height=H)
        put_text(page, 256, 50, "US 11,222,333 B2", 10, 200)
        for x in (44, 318):
            put_text(page, x + 120, 66, str(column), 10, 30)
            column += 1
            for n in range(58):
                if at >= len(lines):
                    break
                words, last = lines[at]
                put_line(page, x, 90 + n * lead, words, size, room, justify=not last)
                at += 1
        for n in range(5, 59, 5):
            label = str(n)
            page.insert_text(
                (306 - width(label, 9) / 2, 90 + (n - 1) * lead), label, fontsize=9, fontname=FONT
            )
    pdf.save(path)
    pdf.close()
    return path


def make_scan(source, path, angle=0.4, noise=12, dpi=200, pages=None):
    """Turn a PDF into pictures of its pages, like a scanner does."""
    import numpy as np

    rng = np.random.default_rng(1)
    out = pymupdf.open()
    with pymupdf.open(source) as pdf:
        for page in list(pdf)[:pages]:
            turn = pymupdf.Matrix(dpi / 72, dpi / 72).prerotate(angle)
            pix = page.get_pixmap(matrix=turn, colorspace=pymupdf.csGRAY)
            dark = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, : pix.width]
            gray = (dark * 0.85 + 30 + rng.normal(0, noise, dark.shape)).clip(0, 255).astype(np.uint8)
            image = pymupdf.Pixmap(pymupdf.csGRAY, pix.width, pix.height, gray.tobytes(), False)
            new = out.new_page(width=page.rect.width, height=page.rect.height)
            new.insert_image(new.rect, stream=image.tobytes("jpeg", jpg_quality=70), keep_proportion=False)
    out.save(path)
    out.close()
    return path
