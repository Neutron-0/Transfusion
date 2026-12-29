#!/usr/bin/env python3
"""Original, hand-drawn Roman capitals for the Transfusion wordmark."""
from pathlib import Path
import json
from html import escape

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/assets"
# Cap height 100. Thick verticals, hairline serifs, slight curved overshoot.
GLYPHS = {
"T": (72, "M1 0H71L72 22H69C66 7 62 4 45 4H42V91Q42 97 53 98V100H19V98Q30 97 30 91V4H27C10 4 6 7 3 22H0Z"),
"R": (77, "M0 0H39C60 0 70 9 70 25C70 39 59 47 43 49L66 87Q73 98 79 98V100H57L30 51H23V91Q23 97 34 98V100H0V98Q11 97 11 91V9Q11 3 0 2ZM23 4V47H35C50 47 57 40 57 25C57 10 50 4 36 4Z"),
"A": (79, "M37 -2H40L72 91Q75 98 80 98V100H49V98Q61 97 57 86L50 65H19L12 86Q8 97 21 98V100H-2V98Q5 97 9 86ZM35 17L20 61H49Z"),
"N": (79, "M0 0H22L65 75V11Q65 3 54 2V0H80V2Q69 3 69 11V102H65L15 15V89Q15 97 27 98V100H0V98Q11 97 11 89V10Q8 3 0 2Z"),
"S": (61, "M54 -1L56 24H53C49 9 40 2 29 2C18 2 11 9 11 19C11 29 18 35 33 41C52 49 61 58 61 73C61 90 48 102 29 102C18 102 10 99 3 96L0 71H3C8 88 17 98 30 98C43 98 50 90 50 79C50 68 42 62 27 55C10 48 1 39 1 25C1 10 13 -2 30 -2C40 -2 47 1 51 4Z"),
"F": (63, "M0 0H62L63 24H60C57 7 53 4 35 4H23V46H35C45 46 48 43 49 33H52V63H49C48 53 45 50 35 50H23V91Q23 97 36 98V100H0V98Q11 97 11 91V9Q11 3 0 2Z"),
"U": (78, "M0 0H33V2Q22 3 22 10V66C22 88 30 97 45 97C59 97 67 86 67 65V12Q67 3 55 2V0H80V2Q71 3 71 12V66C71 91 60 102 42 102C20 102 10 91 10 67V10Q10 3 0 2Z"),
"I": (34, "M0 0H34V2Q23 3 23 9V91Q23 97 34 98V100H0V98Q11 97 11 91V9Q11 3 0 2Z"),
"O": (78, "M39 -2C63 -2 78 19 78 50C78 81 63 102 39 102C15 102 0 81 0 50C0 19 15 -2 39 -2ZM39 2C22 2 14 22 14 50C14 78 22 98 39 98C56 98 64 78 64 50C64 22 56 2 39 2Z")
}
# Optical pairs compensate the open diagonals and the repeated vertical strokes.
KERN = {"TR":-2,"RA":-4,"AN":-1,"NS":0,"SF":-1,"FU":-2,"US":0,"SI":1,"IO":0,"ON":0}
def layout():
    x=0
    out=[]
    word="TRANSFUSION"
    for i,c in enumerate(word):
        if i: x += 5 + KERN.get(word[i-1:i+1],0)
        width,path=GLYPHS[c]
        out.append(dict(x=x,path=path))
        x+=width
    return out,x

def word_paths(color):
    items,width=layout()
    return "".join(f'<path transform="translate({v["x"]} 0)" d="{v["path"]}"/>' for v in items)

def svg(w,h,body,title):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img"><title>{title}</title>{body}</svg>\n'

def heroes():
    capture=json.loads((ASSETS/"demo-capture.json").read_text(encoding="utf-8"))
    source=capture["python_source"].splitlines()[:2]
    target=capture["blood_code"].splitlines()[1:3]
    def label(x,y,value,size,color,family):
        return f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" fill="{color}" xml:space="preserve">{escape(value)}</text>'
    bg="#160c0f"; red="#ff514b"; pale="#ffe4d9"; muted="#d19a91"
    mono="Consolas,Courier New,monospace"
    for mobile in (False,True):
        w,h=(480,280) if mobile else (1120,260)
        body=f'<rect width="{w}" height="{h}" fill="{bg}"/>'
        if mobile:
            body+=label(24,34,"PYTHON / SOURCE",15,muted,mono)
            body+="".join(label(24,63+i*22,v,16,pale,mono) for i,v in enumerate(source))
            body+='<path d="M24 119H456" stroke="#a63d40"/>'
            body+=label(24,150,"BLOOD / GENERATED",15,red,mono)
            body+="".join(label(24,181+i*23,v,15,pale,mono) for i,v in enumerate(target))
        else:
            body+=label(52,53,"01 / PYTHON",15,muted,mono)
            body+="".join(label(52,107+i*30,v,24,pale,mono) for i,v in enumerate(source))
            body+='<path d="M435 126H565" stroke="#ff514b" stroke-width="2"/>'
            body+=label(472,111,"TRANSLATE",13,muted,mono)
            body+=label(600,53,"02 / GENERATED BLOOD",15,red,mono)
            body+="".join(label(600,107+i*30,v,22,pale,mono) for i,v in enumerate(target))
            body+='<path d="M52 213H1068" stroke="#a63d40"/>'
            body+=label(52,239,"SOURCE TO PORT",13,muted,mono)
        name="hero-mobile.svg" if mobile else "hero.svg"
        (ASSETS/name).write_text(svg(w,h,body,"Captured source and generated Blood"),encoding="utf-8")

def generate():
    ASSETS.mkdir(parents=True,exist_ok=True)
    items,width=layout()
    for name,color in (("logo","#b82e35"),("logo-light","#801d27"),("logo-dark","#ff514b"),("logo-mono","#161114"),("wordmark","#b82e35")):
        body=f'<g transform="translate(20 12)" fill="{color}" fill-rule="evenodd">{word_paths(color)}</g>'
        (ASSETS/f"{name}.svg").write_text(svg(width+40,124,body,"Transfusion"),encoding="utf-8")
    t=GLYPHS["T"][1]
    for name,size in (("favicon",64),("avatar",256)):
        body=f'<rect width="{size}" height="{size}" fill="#160c0f"/><g transform="translate({size*.23} {size*.22}) scale({size*.54/72})" fill="#ff514b"><path d="{t}"/></g>'
        (ASSETS/f"{name}.svg").write_text(svg(size,size,body,"Transfusion T"),encoding="utf-8")
    (ROOT/"docs/film/wordmark-data.js").write_text("const WORDMARK = "+json.dumps(dict(glyphs=items,width=width),separators=(",",":"))+";\n",encoding="utf-8")
    heroes()
    # Social artwork uses the same outlined lettering.
    body=f'<rect width="1200" height="630" fill="#160c0f"/><g transform="translate(70 208) scale({1060/width})" fill="#ff514b" fill-rule="evenodd">{word_paths("#ff514b")}</g><path d="M70 385H1130" stroke="#b82e35"/><text x="70" y="447" font-family="Georgia,serif" font-size="38" fill="#f7e5dc">Code in. Blood out.</text><text x="70" y="505" font-family="monospace" font-size="20" fill="#d8a8a3">Translate. Verify. Measure.</text>'
    (ASSETS/"social.svg").write_text(svg(1200,630,body,"Transfusion social artwork"),encoding="utf-8")
if __name__=="__main__": generate()
