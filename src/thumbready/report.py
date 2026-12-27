"""One HTML file next to its screenshots, plus the same facts as JSON."""
import html
import json
from dataclasses import asdict

STYLE = """
:root{--ink:#1b1c1f;--soft:#62656d;--line:#dcdee3;--paper:#fff;--red:#c8321f;--blue:#2459c4;--ok:#1d7a46}
@media(prefers-color-scheme:dark){:root{--ink:#eceef2;--soft:#a0a4ae;--line:#34373f;--paper:#17181b;--red:#ff7a66;--blue:#86aeff;--ok:#66cf95}}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:17px/1.5 -apple-system,system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:40px 20px 80px}
h1{font-size:30px;line-height:1.2;margin:0 0 6px;overflow-wrap:anywhere}
.meta{color:var(--soft);margin:0 0 36px;overflow-wrap:anywhere}
article{display:grid;grid-template-columns:270px 1fr;gap:28px;padding:32px 0;border-top:1px solid var(--line)}
article.plain{grid-template-columns:1fr}
h2{font-size:21px;line-height:1.3;margin:0 0 10px}
article p{margin:0 0 12px;overflow-wrap:anywhere}
.level{font-size:14px;font-weight:600;color:var(--red);margin:0 0 4px}.note .level{color:var(--soft)}
figure{margin:0;position:relative;border:1px solid var(--line);border-radius:22px;overflow:hidden;align-self:start}
figure img{display:block;width:100%}
figure i{position:absolute;border:3px solid var(--red);border-radius:4px}
figure i.cover{border:0;outline:3px dashed var(--blue);outline-offset:4px}
.key{font-size:14px;color:var(--soft)}
@media(max-width:640px){article{grid-template-columns:1fr}figure{max-width:270px}}
"""


def verdict(findings):
    problems = sum(f.level == "problem" for f in findings)
    return f"{problems} problem{'s' * (problems != 1)}" if problems else "Thumb-ready"


def _unchecked(n, noun):
    return f"{n} {noun if n == 1 else noun + 's'} {'was' if n == 1 else 'were'} not checked"


def summary(counts):
    text = f"{counts['touched']} control{'s' * (counts['touched'] != 1)} touched, keyboard opened in {counts['fields']} field{'s' * (counts['fields'] != 1)}"
    if counts.get("found", 0) > counts["touched"]:
        text += "; " + _unchecked(counts["found"] - counts["touched"], "control")
    left = counts.get("fields_found", counts["fields"]) - counts["fields"]
    if left > 0:
        text += "; " + _unchecked(left, "field")
    if counts.get("stopped_at"):
        text += f"; stopped {counts['stopped_at']}% of the way down"
    return text


def write(out, url, page, sim, size, findings, counts):
    device = {"model": sim.model, "ios": sim.version, "points": list(size)}
    (out / "report.json").write_text(json.dumps(
        {"url": url, "page": page, "device": device, "counts": counts, "findings": [asdict(f) for f in findings]},
        indent=1, ensure_ascii=False))
    e = html.escape
    parts = []
    for f in findings:
        figure = ""
        if f.shot:
            marks = "".join(
                f'<i class="{role}" style="left:{100 * x / size[0]:.2f}%;top:{100 * y / size[1]:.2f}%;'
                f'width:{100 * w / size[0]:.2f}%;height:{100 * h / size[1]:.2f}%"></i>' for x, y, w, h, role in f.boxes)
            figure = f'<figure><img src="{e(f.shot)}" alt="The phone at that moment">{marks}</figure>'
        key = '<p class="key">Solid: what was aimed at. Dashed: what is on top.</p>' if any(b[4] == "cover" for b in f.boxes) else ""
        parts.append(f'<article class="{f.level}{"" if f.shot else " plain"}">{figure}<div><p class="level">{f.level.capitalize()}</p>'
                     f"<h2>{e(f.title)}</h2><p>{e(f.detail)}</p><p><strong>Fix:</strong> {e(f.fix)}</p>{key}</div></article>")
    if not findings:
        parts.append('<article><figure><img src="page.png" alt="The page on the phone"></figure>'
                     "<div><h2>Nothing got in a thumb's way</h2></div></article>")
    (out / "index.html").write_text(
        f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{e(verdict(findings))}: {e(url)}</title><style>{STYLE}</style><main><h1>{e(verdict(findings))}</h1>"
        f'<p class="meta">{e(page["title"] or "Untitled page")}<br>{e(page["url"])}<br>{e(sim.model)}, iOS {e(sim.version)}, Safari. {summary(counts)}.</p>{"".join(parts)}</main></html>')
    return out / "index.html"
