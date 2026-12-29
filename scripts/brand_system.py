#!/usr/bin/env python3
"""Generate the Transfusion identity and editorial diagrams from editable geometry."""
from html import escape
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/assets"
DESIGN = ROOT / "docs/design"
INK, PAPER, RED, MUTED, RULE = "#202328", "#f4f1e9", "#a51e38", "#565d65", "#c9c6be"
SANS = "Arial,Helvetica,sans-serif"
MONO = "Consolas,Menlo,monospace"


def svg(w, h, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img"><title>{escape(title)}</title>\n'
            + "\n".join(body) + "\n</svg>\n")


def box(x, y, w, h, color):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}"/>'


def text(x, y, s, size=20, color=INK, weight=400, mono=False, spacing=0):
    return (f'<text xml:space="preserve" x="{x}" y="{y}" fill="{color}" font-family="{MONO if mono else SANS}" '
            f'font-size="{size}" font-weight="{weight}" letter-spacing="{spacing}">{escape(str(s))}</text>')


def line(x, y, xx, yy, color=RULE, width=1):
    return f'<path d="M{x} {y}L{xx} {yy}" fill="none" stroke="{color}" stroke-width="{width}"/>'


def mark(x=0, y=0, size=64, a=INK, b=RED):
    # Two offset apertures and a central bar remain legible at 16px.
    return (f'<g transform="translate({x} {y}) scale({size/64})">'
            f'<path fill="{a}" d="M4 12h38v9H13v23h19v9H4z"/>'
            f'<path fill="{b}" d="M32 12h28v40H22v-9h29V21H32z"/>'
            f'<path fill="{a}" d="M23 27h18v9H23z"/></g>')


def word(x, y, scale=1, color=INK):
    return text(x, y, "TRANSFUSION", 42*scale, color, 700, False, -2.3*scale)


def write(path, w, h, body, title):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(svg(w, h, body, title), encoding="utf-8")


def header(w, h, dark=False):
    bg, fg = (INK, PAPER) if dark else (PAPER, INK)
    return [box(0, 0, w, h, bg), mark(40, 30, 48, fg, "#d94a63" if dark else RED),
            word(100, 68, .78, fg)]


def directions():
    palettes = [
        ("register", "Register", PAPER, INK, RED, "Arial / Consolas", "Offset apertures"),
        ("ledger", "Ledger", "#172c33", "#f2e8cf", "#d6a74f", "Georgia / Consolas", "Bound columns"),
        ("contour", "Contour", "#e5e9e4", "#153d39", "#007e70", "Trebuchet MS / Consolas", "Nested contours"),
    ]
    for slug, name, bg, fg, accent, fonts, concept in palettes:
        if slug == "register":
            emblem = mark(36, 40, 64, fg, accent)
        elif slug == "ledger":
            emblem = (f'<path d="M40 44h20v55H40zM66 44h27v8H66zM66 60h27v8H66z'
                      f'M66 76h27v8H66zM66 92h27v7H66z" fill="{accent}"/>')
        else:
            emblem = (f'<g fill="none" stroke="{fg}" stroke-width="5">'
                      '<path d="M42 95V60l25-17 26 17v35z"/>'
                      f'<path d="M53 86V66l14-10 15 10v20z" stroke="{accent}"/></g>')
        family = "Georgia,serif" if slug == "ledger" else ("Trebuchet MS,sans-serif" if slug == "contour" else SANS)
        if slug != "register":
            capture = json.loads((ASSETS / "demo-capture.json").read_text(encoding="utf-8"))
            if slug == "ledger":
                body = [box(0, 0, 900, 540, bg), emblem,
                        '<text x="115" y="88" font-family="Georgia,serif" font-size="38" fill="#f2e8cf">TRANSFUSION</text>',
                        line(38, 125, 862, 125, accent, 2),
                        '<text x="38" y="191" font-family="Georgia,serif" font-size="42" fill="#f2e8cf">Code in. Blood out.</text>',
                        text(40, 222, "Ledger / Georgia + Consolas", 15, fg, mono=True),
                        line(38, 249, 862, 249, accent), line(302, 249, 302, 487, accent),
                        text(40, 283, "01 / SOURCE", 15, accent, mono=True), text(40, 320, "return x * x", 18, fg, mono=True),
                        text(40, 375, "02 / BLOOD", 15, accent, mono=True), text(40, 414, "Editable port", 22, fg, 700),
                        box(322, 267, 540, 205, fg), box(322, 267, 540, 30, accent),
                        text(336, 288, "port.blood / captured code", 13, bg, mono=True)]
                body += [text(336, 321+i*25, s, 15, bg, mono=True)
                         for i, s in enumerate(capture["blood_code"].splitlines()[:4])]
            else:
                body = [box(0, 0, 900, 540, bg), box(0, 0, 280, 540, fg),
                        f'<g transform="translate(20 10)">{emblem}</g>',
                        text(24, 159, "Contour", 30, bg, 700), text(24, 191, "Trebuchet / Consolas", 14, bg, mono=True)]
                for i, col in enumerate((bg, fg, accent)):
                    body.append(box(24+i*70, 221, 58, 32, col))
                body += [f'<path d="M310 42h535l25 25v421H310z" fill="none" stroke="{accent}" stroke-width="3"/>',
                         '<text x="336" y="106" font-family="Trebuchet MS,sans-serif" font-size="37" font-weight="700" fill="#153d39">TRANSFUSION</text>',
                         text(336, 151, "Code in. Blood out.", 23, fg, 700),
                         line(336, 177, 840, 177, accent, 2),
                         f'<path d="M340 205h240l20 20v35H340z" fill="none" stroke="{accent}" stroke-width="2"/>',
                         text(355, 239, "source → port", 18, fg, mono=True),
                         box(340, 284, 500, 169, fg), text(355, 309, "port.blood", 14, bg, mono=True)]
                body += [text(355, 337+i*24, s, 15, bg, mono=True)
                         for i, s in enumerate(capture["blood_code"].splitlines()[:4])]
            write(DESIGN/f"direction-{slug}.svg", 900, 540, body, f"{name} identity study")
            continue
        body = [box(0, 0, 900, 540, bg), emblem,
                f'<text x="115" y="86" font-family="{family}" font-size="38" font-weight="700" fill="{fg}">TRANSFUSION</text>',
                text(38, 140, f"{name}  /  {concept}", 19, fg),
                line(38, 158, 862, 158, accent, 2), text(38, 191, "Code in. Blood out.", 25, fg, 700),
                text(38, 219, fonts, 15, fg, mono=True),
                text(38, 259, "01  /  Translation", 16, fg, mono=True)]
        for i, color in enumerate((bg, fg, accent)):
            body += [box(38+i*70, 278, 58, 28, color), line(38+i*70, 278, 96+i*70, 278, accent)]
        if slug == "ledger":
            body += [box(38, 344, 340, 3, accent), box(38, 361, 8, 83, accent),
                     text(55, 385, "Python", 20, fg), text(55, 419, "Blood", 20, fg)]
        elif slug == "contour":
            body += [f'<path d="M40 426v-50l80-25 80 25v50h120" stroke="{accent}" fill="none" stroke-width="3"/>',
                     text(52, 400, "source → port", 17, fg, mono=True)]
        else:
            body += [line(38, 356, 376, 356, accent, 3), text(38, 392, "source  →  port", 21, fg, mono=True)]
        body += [box(432, 246, 430, 213, fg), text(450, 278, "port.blood", 16, bg, mono=True)]
        capture = json.loads((ASSETS / "demo-capture.json").read_text(encoding="utf-8"))
        for i, s in enumerate(capture["blood_code"].splitlines()[:5]):
            body.append(text(450, 310+i*25, s, 14, bg, mono=True))
        body += [text(38, 506, "TRANSLATE. VERIFY. MEASURE.", 14, fg, mono=True)]
        write(DESIGN / f"direction-{slug}.svg", 900, 540, body, f"{name} identity study")


def identity():
    write(ASSETS / "logo.svg", 64, 64, [mark()], "Transfusion compact mark")
    write(ASSETS / "logo-dark.svg", 64, 64, [mark(a=PAPER, b="#d94a63")], "Transfusion mark for dark backgrounds")
    write(ASSETS / "logo-mono.svg", 64, 64, [mark(a=INK, b=INK)], "Transfusion monochrome mark")
    write(ASSETS / "favicon.svg", 64, 64, [box(0, 0, 64, 64, PAPER), mark()], "Transfusion favicon")
    write(ASSETS / "wordmark.svg", 380, 64, [mark(0, 0, 64), word(76, 47)], "Transfusion wordmark")
    write(ASSETS / "avatar.svg", 128, 128, [box(0, 0, 128, 128, INK), mark(16, 16, 96, PAPER, "#d94a63")], "Transfusion avatar")
    hero = [box(0, 0, 1120, 188, PAPER), text(40, 46, "01  /  SOURCE · PYTHON", 15, MUTED, mono=True),
            text(40, 103, "return x * x", 32, INK, mono=True),
            line(40, 136, 395, 136), text(40, 165, "Original expression", 15, MUTED),
            line(429, 92, 625, 92, RED, 2), f'<path d="M615 85l10 7-10 7" fill="none" stroke="{RED}" stroke-width="2"/>',
            text(450, 72, "TRANSLATE", 13, RED, mono=True),
            text(665, 46, "02  /  PORT · BLOOD", 15, MUTED, mono=True),
            text(665, 103, "return (v_x * v_x)", 27, RED, mono=True),
            line(665, 136, 1080, 136), text(665, 165, "Editable Blood expression", 15, MUTED)]
    write(ASSETS / "hero.svg", 1120, 188, hero, "Transfusion source-to-Blood identity")
    mobile = [box(0, 0, 480, 228, PAPER), text(20, 34, "01 / PYTHON", 16, MUTED, mono=True),
              text(20, 75, "return x * x", 25, INK, mono=True), line(20, 92, 460, 92),
              text(20, 125, "02 / BLOOD", 16, RED, mono=True),
              text(20, 166, "return (v_x * v_x)", 24, INK, mono=True),
              text(20, 205, "TRANSLATE →", 15, MUTED, mono=True)]
    write(ASSETS / "hero-mobile.svg", 480, 228, mobile, "Source and generated Blood for narrow screens")
    social = header(1200, 630, True)
    social += [line(40, 105, 1160, 105, "#565d65"), text(40, 215, "Code in.", 72, PAPER, 700, spacing=-3),
               text(40, 292, "Blood out.", 72, PAPER, 700, spacing=-3),
               text(40, 370, "Translate. Verify. Measure.", 24, "#c9c6be"),
               text(650, 182, "PYTHON", 17, "#c9c6be", mono=True),
               text(650, 229, "return x * x", 32, PAPER, mono=True),
               line(650, 267, 1150, 267, "#565d65"),
               text(650, 320, "BLOOD", 17, "#d94a63", mono=True),
               text(650, 366, "return (v_x * v_x)", 27, PAPER, mono=True),
               line(40, 552, 1160, 552, "#565d65"), text(40, 592, "TRANSFUSION  /  PRODUCT FILM", 15, "#c9c6be", mono=True)]
    write(ASSETS / "social.svg", 1200, 630, social, "Transfusion social preview")


def pipeline():
    body = [box(0, 0, 1120, 380, PAPER), text(36, 46, "The verification path", 28, INK, 700),
            text(36, 74, "A sampled comparison of observable outputs", 16, MUTED), line(36, 92, 1084, 92)]
    body += [text(36, 143, "01 / SOURCE", 14, MUTED, mono=True), text(36, 192, "Original code", 20, INK, 700),
             line(172, 187, 218, 187, RED, 2), line(218, 150, 218, 224, RED, 2),
             line(218, 150, 538, 150, RED, 2), line(218, 224, 270, 224, RED, 2),
             text(280, 207, "02 / TRANSLATE", 14, RED, mono=True), text(280, 242, "Editable Blood", 20, INK, 700),
             line(434, 224, 538, 224, RED, 2), text(550, 122, "03 / RUN BOTH", 14, MUTED, mono=True),
             text(550, 157, "Original", 20, INK, 700), text(550, 232, "Blood", 20, INK, 700),
             line(652, 150, 742, 150), line(652, 224, 742, 224), line(742, 150, 742, 224, RED, 2),
             line(742, 187, 792, 187, RED, 2), text(804, 143, "04 / COMPARE", 14, RED, mono=True),
             text(804, 190, "Match / mismatch", 20, INK, 700), text(804, 223, "Shrink failures", 15, MUTED),
             line(36, 276, 1084, 276), text(36, 321, "Same inputs", 18, INK, 700),
             text(210, 321, "→", 20, RED), text(252, 321, "Observed outputs", 18, INK, 700),
             text(460, 321, "→", 20, RED), text(502, 321, "Recorded evidence", 18, INK, 700)]
    write(ASSETS / "hero-pipeline.svg", 1120, 360, body, "Translation and differential comparison architecture")


def chart():
    hosts = json.loads((ROOT / "evidence/repeat.json").read_text(encoding="utf-8"))["hosts"]
    rows = [[r for r in hosts[n]["rows"] if r["experiment"] == "sweep/native"] for n in ("Linux", "macOS")]
    body = [box(0, 0, 1120, 510, PAPER), text(32, 46, "When did native Blood beat Python?", 28, INK, 700),
            text(32, 76, "Edit distance / 16 calls per process / 11 pairs per size", 16, MUTED)]
    def pos(n):
        return round(230 + 125 * math.log2(n / .5), 2)
    for n in (.5, 1, 2, 4, 8):
        x = pos(n)
        body += [line(x, 116, x, 439), text(x-12, 108, f"{n:g}×", 14, MUTED, mono=True)]
    body += [line(pos(1.1), 117, pos(1.1), 440, RED, 2),
             text(900, 108, "Linux", 15, RED, 700), text(1000, 108, "macOS", 15, INK, 700)]
    for i, pair in enumerate(zip(*rows, strict=True)):
        y = 145 + i*42
        body.append(text(32, y+5, pair[0]["label"].split()[0] + " chars", 15, INK, mono=True))
        for j, row in enumerate(pair):
            yy, color = y + j*12, (RED, INK)[j]
            lo, hi = map(pos, row["interval"])
            x = pos(row["speedup"])
            body += [line(lo, yy, hi, yy, color, 2), f'<circle cx="{x}" cy="{yy}" r="4" fill="{color}"/>',
                     text(900+100*j, y+5, f'{row["speedup"]:.2f}×', 15, color, mono=True)]
    body += [line(32, 462, 1088, 462), text(32, 490, "Dots = median speedup. Lines = interval. Crimson rule = 1.10× threshold.", 15, MUTED)]
    write(ASSETS / "hosted.svg", 1120, 510, body, "Measured native edit-distance speedups on Linux and macOS")


def cover():
    data = json.loads((ROOT / "evidence/pixelmatch.json").read_text(encoding="utf-8"))["broken"]
    body = [box(0, 0, 1120, 360, PAPER), text(32, 45, "The same count. A different image.", 28, INK, 700),
            text(32, 78, "Pixelmatch / observed output buffers", 16, MUTED), line(32, 96, 1088, 96)]
    for index, (field, name) in enumerate((("expected", "JavaScript"), ("actual", "Blood · controlled defect"))):
        obj = data[field]["stdout"]
        pixels = bytes(obj["mutations"]["output"])
        x, y = 330+index*385, 132
        body.append(text(x, 120, name, 16, INK, 700))
        for j in range(obj["height"]):
            for k in range(obj["width"]):
                n = (j*obj["width"]+k)*4
                body.append(box(x+k*18, y+j*14, 18, 14, "#" + pixels[n:n+3].hex()))
        body.append(text(x, 327, f'return {obj["return"]}', 15, MUTED, mono=True))
    body += [mark(32, 135, 56), text(32, 230, "38 matches", 22, INK, 700),
             text(32, 258, "in both returns.", 17, MUTED), text(32, 292, "Inspect the bytes →", 16, RED)]
    write(ASSETS / "cover.svg", 1120, 360, body, "Pixelmatch observed buffers")


def crossover():
    rows = json.loads((ROOT/"evidence/sweep/summary.json").read_text(encoding="utf-8"))["sweep/native"]
    pos = lambda n: round(190 + 93*math.log2(n/.125), 2)
    body = [box(0, 0, 1120, 510, PAPER), text(32, 46, "When does the port pay off?", 28, INK, 700),
            text(32, 76, "Python → native Blood / 16 calls / 11 fresh-process pairs per length", 16, MUTED)]
    for n in (.125, .25, .5, 1, 2, 4, 8, 16):
        x = pos(n)
        body += [line(x, 116, x, 440), text(x-15, 108, f"{n:g}×", 14, MUTED, mono=True)]
    body.append(line(pos(1.1), 116, pos(1.1), 440, RED, 2))
    body += [text(32, 108, "Length", 14, MUTED), text(900, 108, "Median", 14, MUTED),
             text(1000, 108, "Decision", 14, MUTED)]
    for i, row in enumerate(rows):
        y = 145 + 42*i
        lo, hi = map(pos, row["interval"])
        color = RED if row["decision"] == "migrate" else INK
        body += [text(32, y+5, row["label"].split()[0] + " chars", 15, INK, mono=True),
                 line(lo, y, hi, y, color, 2), f'<circle cx="{pos(row["speedup"])}" cy="{y}" r="5" fill="{color}"/>',
                 text(900, y+5, f'{row["speedup"]:.2f}×', 15, INK, mono=True),
                 text(985, y+5, row["decision"].capitalize(), 14, color)]
    body += [line(32, 462, 1088, 462), text(32, 490, "Dots = medians. Lines = intervals. Crimson rule = 1.10× threshold.", 15, MUTED)]
    write(ASSETS/"crossover.svg", 1120, 510, body, "Native edit-distance crossover measurements")


def terminal():
    record = json.loads((ASSETS / "terminal-capture.json").read_text(encoding="utf-8"))
    body = [box(0, 0, 1120, 460, PAPER), text(32, 42, "Captured translation", 27, INK, 700),
            text(32, 70, record["compiler"], 15, MUTED, mono=True), line(32, 88, 1088, 88),
            text(32, 119, "SOURCE / square.py", 14, MUTED, mono=True),
            text(445, 119, "GENERATED / port.blood", 14, RED, mono=True), line(420, 105, 420, 248)]
    for x, key, count in ((32, "source", 4), (445, "blood", 4)):
        for i, value in enumerate(record[key].splitlines()[:count]):
            body.append(text(x, 152+24*i, value, 16, INK, mono=True))
    body += [line(32, 266, 1088, 266), text(32, 297, "$ transfusion translate square.py port --app", 16, RED, mono=True)]
    for i, value in enumerate(record["translation"].splitlines()):
        body.append(text(32, 326+22*i, value, 15, INK, mono=True))
    body += [text(630, 297, "$ blood check", 16, RED, mono=True),
             text(630, 326, record["check"], 15, INK, mono=True),
             text(630, 370, "Source and output captured locally.", 15, MUTED)]
    write(ASSETS / "terminal.svg", 1120, 460, body, "Real translation and Blood typecheck output")


if __name__ == "__main__":
    directions()
    identity()
    pipeline()
    chart()
    cover()
    terminal()
    crossover()
