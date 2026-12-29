#!/usr/bin/env python3
"""Generate the V3.2 visual system from approved outlines and captured evidence."""
from html import escape
from pathlib import Path
import brand_system as diagrams
from brand_lettering import layout, word_paths, svg

ROOT = Path(__file__).resolve().parents[1]
A = ROOT/'docs/assets'
BLACK, INK, RED, MUTED, RULE = '#10090c', '#ffe4d9', '#ff514b', '#d19a91', '#713039'


def write(name, content):
    (A/name).write_text(content,encoding='utf-8')


def atmosphere(w,h):
    return (f'<defs><radialGradient id="light" cx="58%" cy="38%" r="70%">'
            '<stop stop-color="#371219"/><stop offset=".48" stop-color="#1c0b10"/>'
            '<stop offset="1" stop-color="#090608"/></radialGradient>'
            '<filter id="glow" x="-30%" y="-80%" width="160%" height="260%">'
            '<feGaussianBlur stdDeviation="7"/></filter></defs>'
            f'<rect width="{w}" height="{h}" fill="url(#light)"/>')


def label(x,y,s,size=15,color=MUTED):
    return (f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" '
            f'font-family="Consolas,Menlo,monospace" xml:space="preserve">{escape(s)}</text>')


def hero(mobile=False):
    import json
    capture = json.loads((A/'film-v3-vm-evidence.json').read_text(encoding='utf-8'))
    source, target = capture['source'].splitlines()[:2], capture['generated'].splitlines()[1:3]
    w,h = (480,300) if mobile else (1120,300)
    body = atmosphere(w,h)
    if mobile:
        body += label(24,36,'01 / PYTHON') + label(24,157,'02 / GENERATED BLOOD',15,RED)
        for i,s in enumerate(source): body += label(24,67+i*23,s,16,INK)
        for i,s in enumerate(target): body += label(24,188+i*23,s,15,INK)
        body += '<path d="M24 124H456" stroke="#a63d40"/>'
    else:
        body += label(48,49,'01 / PYTHON') + label(608,49,'02 / GENERATED BLOOD',15,RED)
        for i,s in enumerate(source): body += label(48,115+i*34,s,24,INK)
        for i,s in enumerate(target): body += label(608,115+i*34,s,21,INK)
        body += '<path d="M450 143H565" stroke="#ff514b" stroke-width="2"/>'
        body += label(456,125,'TRANSLATE',13)
    body += f'<path d="M24 {h-28}H{w-24}" stroke="#713039"/>'
    write('hero-mobile.svg' if mobile else 'hero.svg',svg(w,h,body,'Source to generated Blood'))


def social():
    _,width = layout()
    body = atmosphere(1200,630)
    paths = word_paths(RED)
    transform = f'translate(70 185) scale({1060/width})'
    body += (f'<g transform="{transform}" fill-rule="evenodd">'
             f'<g fill="{RED}" opacity=".55" filter="url(#glow)">{paths}</g>'
             f'<g fill="{RED}">{paths}</g></g>')
    body += '<path d="M70 365H1130" stroke="#713039"/>'
    body += '<text x="600" y="440" text-anchor="middle" font-family="Georgia,serif" font-size="38" fill="#ffe4d9">Code in. Blood out.</text>'
    body += '<text x="600" y="493" text-anchor="middle" font-family="Consolas,monospace" font-size="20" fill="#d19a91">Translate. Verify. Measure.</text>'
    write('social.svg',svg(1200,630,body,'Transfusion'))


if __name__ == '__main__':
    # Preserve data, labels and chart geometry from the existing generators.
    diagrams.INK, diagrams.PAPER, diagrams.RED, diagrams.MUTED, diagrams.RULE = INK, BLACK, RED, MUTED, RULE
    diagrams.text.__defaults__ = (20, INK, 400, False, 0)
    diagrams.line.__defaults__ = (RULE, 1)
    diagrams.pipeline()
    diagrams.chart()
    diagrams.cover()
    diagrams.terminal()
    diagrams.crossover()
    hero()
    hero(True)
    social()
