"""Writes docs/demo.svg: an animated terminal of `latch listen` deciding while "open safari" is still
being spoken. Every line is real latch output (the demo registry, dry run), captured when this runs:

    python3 docs/make_demo.py
"""
import html
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPOKEN = ["op", "open", "open s", "open saf", "open safari"]
STEP, HOLD, LEAD = 0.7, 3.6, 0.9  # seconds per partial, on the result, before the first word
FONT = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
SIZE, LINE, CHAR = 13, 21, 7.83  # font size, line height, monospace advance (px)
C = {"bg": "#0d1117", "bar": "#161b22", "text": "#d9dee5", "dim": "#7c8591", "commit": "#3ccf7f",
     "maybe": "#d9b44a", "slot": "#9fe3bd", "prompt": "#8fb4ff"}


def capture():
    with tempfile.TemporaryDirectory() as d:
        reg = os.path.join(d, "commands.json")
        latch = [os.path.join(ROOT, "bin", "latch"), "--registry", reg]
        subprocess.run(latch + ["demo"], check=True, capture_output=True)
        feed = "\n".join(SPOKEN) + "\n\n"
        out = subprocess.run(latch + ["listen", "--dry-run"], input=feed, text=True, capture_output=True, check=True)
    return out.stdout.splitlines()


def spans(line):
    """The line as colored <tspan>s: the transcript bright, the top hook's decision colored, the
    runners-up dim."""
    m = re.match(r"^(final|  \.\.\.) ('[^']*')(\s+)(.*)$", line)
    if not m:
        col = C["commit"] if line.lstrip().startswith("->") else C["dim"]
        return f'<tspan fill="{col}">{html.escape(line)}</tspan>'
    head, text, pad, rest = m.groups()
    top, _, others = rest.partition("  |  ")
    out = [f'<tspan fill="{C["text"] if head == "final" else C["dim"]}">{head} </tspan>',
           f'<tspan fill="{C["text"]}">{html.escape(text)}{pad}</tspan>']
    for word in re.split(r"( )", top):
        col = {"COMMIT": C["commit"], "maybe": C["maybe"]}.get(word, C["slot"] if "=" in word else C["text"])
        weight = ' font-weight="700"' if word == "COMMIT" else ""
        out.append(f'<tspan fill="{col}"{weight}>{html.escape(word)}</tspan>')
    if others:
        out.append(f'<tspan fill="{C["dim"]}">  |  {html.escape(others)}</tspan>')
    return "".join(out)


def main():
    lines = capture()
    partials = [l for l in lines if l.startswith("  ...")]
    result = lines[len(partials):]
    assert len(partials) == len(SPOKEN) and result[0].startswith("final"), lines
    cycle = LEAD + STEP * len(partials) + HOLD
    width = int(28 + CHAR * max(len(l) for l in lines) + 28)
    top = 34 + 26  # title bar, then the first line's baseline
    rows = ['$ bin/latch listen --dry-run', "latch listen: 11 hooks, matcher native, dry run. Ctrl-C to stop."]
    height = top + LINE * (len(rows) + len(result)) + 14
    css, body = [], []

    def frame(name, start, end):
        a, b = 100 * start / cycle, 100 * end / cycle
        css.append(f".{name}{{opacity:0;animation:{name} {cycle:.2f}s infinite}}"
                   f"@keyframes {name}{{0%,{a:.2f}%{{opacity:0}}{a + 0.01:.2f}%,{b:.2f}%{{opacity:1}}"
                   f"{min(b + 0.01, 100):.2f}%,100%{{opacity:0}}}}")

    y = top
    body.append(f'<text x="28" y="{y}"><tspan fill="{C["prompt"]}">$ </tspan>'
                f'<tspan fill="{C["text"]}">bin/latch listen --dry-run</tspan></text>')
    y += LINE
    body.append(f'<text x="28" y="{y}" fill="{C["dim"]}">{html.escape(rows[1])}</text>')
    y += LINE
    for i, line in enumerate(partials):  # the live line, rewritten in place
        start = LEAD + STEP * i
        frame(f"p{i}", start, start + STEP)
        body.append(f'<text class="p{i}" x="28" y="{y}">{spans(line)}</text>')
    t = LEAD + STEP * len(partials)
    for j, line in enumerate(result):
        frame(f"r{j}", t + 0.12 * j, cycle - 0.25)
        body.append(f'<text class="r{j}" x="28" y="{y + LINE * j}">{spans(line)}</text>')
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="latch listen ranking hooks while 'open safari' is spoken, then committing open_app with app=Safari">
<style>text{{font:{SIZE}px {FONT};white-space:pre}}{"".join(css)}@media (prefers-reduced-motion:reduce){{[class]{{animation:none;opacity:1}}[class^=p]{{opacity:0}}}}</style>
<rect width="{width}" height="{height}" rx="10" fill="{C["bg"]}"/>
<path d="M0 10a10 10 0 0 1 10-10h{width - 20}a10 10 0 0 1 10 10v24H0z" fill="{C["bar"]}"/>
<circle cx="20" cy="17" r="5.5" fill="#ff5f57"/><circle cx="38" cy="17" r="5.5" fill="#febc2e"/><circle cx="56" cy="17" r="5.5" fill="#28c840"/>
{chr(10).join(body)}
</svg>
'''
    path = os.path.join(ROOT, "docs", "demo.svg")
    open(path, "w").write(svg)
    print(f"wrote {path} ({len(svg)} bytes, {cycle:.1f} s loop)", file=sys.stderr)


if __name__ == "__main__":
    main()
