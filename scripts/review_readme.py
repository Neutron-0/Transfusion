#!/usr/bin/env python3
"""Make local GitHub-style README review pages. This approximates GitHub rendering."""
import html
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/design/review"


def inline(s):
    s = re.sub(r"\[!\[([^\]]*)\]\(([^)]+)\)\]\(([^)]+)\)",
               r'<a href="\3"><img alt="\1" src="\2"></a>', s)
    s = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r'<img alt="\1" src="\2">', s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    # Keep remote media out of the offline review.
    s = re.sub(r'<img[^>]*src="https:[^"]*"[^>]*>', '<span class="badge">Migration checks</span>', s)
    return s


def markdown(s):
    out, fence = [], False
    for raw in s.splitlines():
        line = raw.strip()
        if line.startswith("```"):
            out.append("</code></pre>" if fence else "<pre><code>")
            fence = not fence
        elif fence:
            out.append(html.escape(raw) + "\n")
        elif not line:
            out.append("")
        elif re.match(r"^#{1,6} ", line):
            level = len(line)-len(line.lstrip("#"))
            out.append(f"<h{level}>{inline(line[level:].strip())}</h{level}>")
        elif line == "---":
            out.append("<hr>")
        elif line.startswith("> "):
            out.append("<blockquote>" + inline(line[2:]) + "</blockquote>")
        elif line.startswith(("- ", "* ")):
            out.append("<ul><li>" + inline(line[2:]) + "</li></ul>")
        elif line.startswith("<"):
            out.append(inline(line))
        else:
            out.append("<p>" + inline(line) + "</p>")
    return "\n".join(out)


def page(source, base):
    return f"""<!doctype html><html><head><meta charset="utf-8"><base href="{base}">
<style>
*{{box-sizing:border-box}}body{{margin:0;background:white;color:#1f2328;font:16px/1.5 -apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif}}
article{{max-width:1012px;margin:0 auto;padding:32px}}h1,h2{{border-bottom:1px solid #d1d9e0;padding-bottom:.3em}}
h1{{font-size:2em}}h2{{font-size:1.5em;margin-top:24px}}h3{{font-size:1.25em}}p{{margin:0 0 16px}}
img{{max-width:100%;height:auto}}a{{color:#0969da;text-decoration:none}}hr{{height:4px;background:#d1d9e0;border:0;margin:24px 0}}
pre{{padding:16px;background:#f6f8fa;overflow:auto}}code{{font-family:Consolas,monospace}}
blockquote{{border-left:4px solid #d1d9e0;padding-left:16px;margin:0;color:#59636e}}
.badge{{display:inline-block;background:#eaeef2;padding:2px 6px;font:11px Arial;border-radius:3px}}
@media(max-width:600px){{article{{padding:16px}}body{{overflow-wrap:anywhere}}}}
</style></head><body><article>{markdown(source)}</article></body></html>"""


def main():
    # Review pages are temporary and refer to a frozen copy of the previous hero assets.
    with tempfile.TemporaryDirectory(prefix="tf-review-", dir=ROOT) as temp:
        folder = Path(temp)
        revision = "53fcc67fbd3722458e6483106d91b502b5748f00"
        before = subprocess.check_output(["git", "show", f"{revision}:README.md"], cwd=ROOT).decode()
        for name in ("logo.svg", "hero.svg", "cover.svg", "transfusion-demo.png", "transfusion-demo.webp"):
            data = subprocess.check_output(["git", "show", f"{revision}:docs/assets/{name}"], cwd=ROOT)
            (folder/name).write_bytes(data)
            before = before.replace("docs/assets/" + name, (folder/name).as_uri())
        base = ROOT.as_uri() + "/"
        (folder/"before.html").write_text(page(before, base), encoding="utf-8")
        (folder/"after.html").write_text(page((ROOT/"README.md").read_text(encoding="utf-8"), base), encoding="utf-8")
        OUT.mkdir(parents=True, exist_ok=True)
        subprocess.run(["node", "scripts/review_capture.mjs", str(folder), str(OUT)], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
