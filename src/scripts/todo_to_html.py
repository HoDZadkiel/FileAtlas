"""把停用的進度紀錄 docs/todo-history.md 轉成 HTML（單一檔案、不載入外部資源）。目前的待辦網頁不是由它產生，見 todo.md。

用法（在專案根目錄）：
    uv run python src/scripts/todo_to_html.py              # docs/todo-history.md → .html
    uv run python src/scripts/todo_to_html.py in.md out.html

每個 `##` 是一個分頁，最前面另有自動彙整的「未完成」分頁；分頁只用 CSS 切換，不需要 script。

只支援 todo.md 用到的語法：`#` 標題、`## 分頁`、`### 小節`、`> 說明`、一般段落、
`- [ ]`／`- [x]`／`- ` 清單（縮排為子項目）、行內 `code`、**粗體**、[連結](url)，以及行尾的「（來源：…）」。
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # src/scripts/ → 專案根目錄
_INLINE = re.compile(r"`([^`]+)`|\*\*(.+?)\*\*|\[([^\]]+)\]\(([^)\s]+)\)")
_SOURCE = re.compile(r"（來源：([^（）]+)）\s*$")
_ITEM = re.compile(r"^- (?:\[( |x|X)\] )?(.*)$")


def inline(text: str) -> str:
    """跳脫 HTML 後套用行內格式；只允許 http(s) 與相對連結。"""
    out, pos = [], 0
    for m in _INLINE.finditer(text):
        out.append(html.escape(text[pos : m.start()]))
        code, bold, label, url = m.groups()
        if code is not None:
            out.append(f"<code>{html.escape(code)}</code>")
        elif bold is not None:
            out.append(f"<strong>{inline(bold)}</strong>")
        elif re.match(r"^(https?://|[\w./#-]+$)", url):  # 擋掉 javascript: 等其他 scheme
            out.append(f'<a href="{html.escape(url)}">{inline(label)}</a>')
        else:
            out.append(html.escape(m.group(0)))
        pos = m.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def parse(md: str) -> dict:
    """回傳 {title, notes, paragraphs, sections:[{tab, title, items:[{done, text, source, level}]}]}。"""
    doc: dict = {"title": "待辦清單", "notes": [], "paragraphs": [], "sections": []}
    for raw in md.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("## "):
            doc["sections"].append({"tab": line[3:].strip(), "title": line[3:].strip(), "items": []})
        elif line.startswith("### ") and doc["sections"]:
            tab = doc["sections"][-1]["tab"]
            if not doc["sections"][-1]["items"] and doc["sections"][-1]["title"] == tab:
                doc["sections"].pop()  # 分頁標題底下直接是小節
            doc["sections"].append({"tab": tab, "title": line[4:].strip(), "items": []})
        elif line.startswith("# "):
            doc["title"] = line[2:].strip()
        elif line.startswith(">"):
            doc["notes"].append(line.lstrip(">").strip())
        elif (m := _ITEM.match(line)) and doc["sections"]:
            box, text = m.groups()
            src = _SOURCE.search(text)
            doc["sections"][-1]["items"].append({
                "done": None if box is None else box.lower() == "x",
                "text": _SOURCE.sub("", text).rstrip(),
                "source": src.group(1) if src else None,
                "level": 1 if raw.startswith("  ") else 0,
            })
        elif doc["sections"]:
            raise ValueError(f"todo.md 有無法辨識的行（分類內只能放清單項目）：{line}")
        else:
            doc["paragraphs"].append(line)
    return doc


CSS = """
:root{--bg:#f7f8fa;--card:#fff;--text:#1d2433;--muted:#5b6475;--line:#e3e6ec;--accent:#2f6fde;--done:#2e8b57}
@media (prefers-color-scheme:dark){:root{--bg:#14171c;--card:#1d2128;--text:#e6e9ef;--muted:#a3abb9;--line:#2c323c;--accent:#7aa7ff;--done:#5cc28a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.6 system-ui,"Microsoft JhengHei","PingFang TC",sans-serif}
main{max-width:860px;margin:0 auto;padding:32px 20px 64px}h1{margin:0 0 4px;font-size:26px}
.meta{color:var(--muted);margin:0 0 20px}.bar{height:8px;background:var(--line);border-radius:4px;overflow:hidden;margin:6px 0 24px}
.bar>span{display:block;height:100%;background:var(--done)}section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 20px;margin:0 0 16px}
h2{font-size:17px;margin:0 0 10px;display:flex;justify-content:space-between;gap:12px}h2 small{color:var(--muted);font-weight:normal;white-space:nowrap}
ul{list-style:none;margin:0;padding:0}li{display:flex;gap:10px;padding:6px 0;border-top:1px solid var(--line)}li:first-child{border-top:0}
.box{flex:none;width:18px;text-align:center;color:var(--muted)}li.done .box{color:var(--done)}li.sub{margin-left:28px}
.src{display:block;color:var(--muted);font-size:12px}code{font:13px ui-monospace,Consolas,monospace;background:var(--line);padding:1px 4px;border-radius:4px}
a{color:var(--accent)}.tab{position:absolute;opacity:0;pointer-events:none}
nav{display:flex;flex-wrap:wrap;gap:4px 6px;margin:0 0 18px;border-bottom:1px solid var(--line)}
nav label{padding:8px 12px;cursor:pointer;color:var(--muted);border-bottom:3px solid transparent}nav label:hover{color:var(--text)}
.panel{display:none}@media print{nav{display:none}.panel{display:block!important}}
details{color:var(--muted);font-size:13px;margin:0 0 20px}
"""


def _section(sec: dict, items: list[dict]) -> str:
    checks = [i for i in sec["items"] if i["done"] is not None]
    count = f"<small>{sum(i['done'] for i in checks)} / {len(checks)}</small>" if checks else ""
    parts = [f"<section><h2><span>{inline(sec['title'])}</span>{count}</h2><ul>"]
    for it in items:
        cls, box, label = {True: ("done", "✔", "已完成"), False: ("", "☐", "未完成"), None: ("", "•", "")}[it["done"]]
        cls = f"{cls} sub".strip() if it["level"] else cls
        src = f'<span class="src">來源：{inline(it["source"])}</span>' if it["source"] else ""
        mark = f'<span class="box" role="img" aria-label="{label}">{box}</span>' if label else f'<span class="box" aria-hidden="true">{box}</span>'
        attr = f' class="{cls}"' if cls else ""
        parts.append(f'<li{attr}>{mark}<span><span class="t">{inline(it["text"])}</span>{src}</span></li>')
    parts.append("</ul></section>")
    return "\n".join(parts)


def render(doc: dict) -> str:
    items = [i for s in doc["sections"] for i in s["items"] if i["done"] is not None]
    done = sum(i["done"] for i in items)
    pct = round(done * 100 / len(items)) if items else 0
    todo = [(s, [i for i in s["items"] if i["done"] is False]) for s in doc["sections"]]
    tabs = [(f"未完成（{len(items) - done}）", [_section(s, left) for s, left in todo if left] or ["<p>全部完成。</p>"])]
    for name in dict.fromkeys(s["tab"] for s in doc["sections"]):
        tabs.append((name, [_section(s, s["items"]) for s in doc["sections"] if s["tab"] == name]))
    tab_css = "".join(
        f"#t{n}:checked~.p{n}{{display:block}}"
        f"#t{n}:checked~nav label[for=t{n}]{{color:var(--text);font-weight:600;border-color:var(--accent)}}"
        f"#t{n}:focus-visible~nav label[for=t{n}]{{outline:2px solid var(--accent)}}" for n in range(len(tabs)))
    parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-Hant"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        f"<title>{html.escape(doc['title'])}</title><style>{CSS}{tab_css}</style></head><body><main>",
        f"<h1>{html.escape(doc['title'])}</h1>",
        *(f'<p class="meta">{inline(p)}</p>' for p in doc["paragraphs"]),
        f'<p class="meta">完成 {done} / {len(items)}（{pct}%）</p>',
        f'<div class="bar" role="progressbar" aria-label="完成比例" aria-valuenow="{pct}" aria-valuemin="0" aria-valuemax="100"><span style="width:{pct}%"></span></div>',
    ]
    # input 放在 nav 與各分頁之前，CSS 才能用 ~ 選到；鍵盤可用方向鍵切換
    parts += [f'<input class="tab" type="radio" name="tab" id="t{n}"{" checked" if n == 0 else ""}>' for n in range(len(tabs))]
    parts.append("<nav>" + "".join(f'<label for="t{n}">{html.escape(name)}</label>' for n, (name, _) in enumerate(tabs)) + "</nav>")
    parts += [f'<div class="panel p{n}">' + "\n".join(body) + "</div>" for n, (_, body) in enumerate(tabs)]
    if doc["notes"]:
        parts.append("<details><summary>給 agent 的格式說明</summary>")
        parts += [f"<p>{inline(n)}</p>" for n in doc["notes"]]
        parts.append("</details>")
    parts.append("</main></body></html>\n")
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("src", nargs="?", type=Path, default=ROOT / "docs" / "todo-history.md")
    ap.add_argument("dst", nargs="?", type=Path, default=ROOT / "docs" / "todo-history.html")
    args = ap.parse_args(argv)
    try:
        doc = parse(args.src.read_text(encoding="utf-8"))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    args.dst.write_text(render(doc), encoding="utf-8", newline="\n")
    print(f"已產生 {args.dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
