"""报告渲染：终端文本摘要与自包含 HTML 核对报告。

HTML 报告把带标注稿渲染为带专名线的阅校本样式：人名红色下划线、
地名蓝色下划线、书名保留《》并着绿色；每条闸门结论、引文起止
对照表、问题明细都在同一页，便于研究所归档与复核。
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Dict, List, Optional

from .pipeline import SampleResult
from .protocol import TAG_TOKEN_RE

# ---------------------------------------------------------------------------
# 终端
# ---------------------------------------------------------------------------

_STATUS_ICON = {"error": "✗", "warn": "⚠", "info": "·", "pass": "✓"}
_STATUS_COLOR = {"error": "31", "warn": "33", "info": "90", "pass": "32"}


def colorize(text: str, status: str, use_color: bool) -> str:
    if not use_color or status not in _STATUS_COLOR:
        return text
    return f"\033[{_STATUS_COLOR[status]}m{text}\033[0m"


def format_terminal_result(result: SampleResult, use_color: bool = True) -> str:
    s = result.sample
    r = result.report
    c = r.counts()
    lines: List[str] = []
    verdict = colorize("通过（无硬错误）", "pass", use_color) if r.accepted else colorize("不通过（存在硬错误）", "error", use_color)
    lines.append("=" * 78)
    lines.append(f"【{s.id}】{s.title}  ——  {s.source}")
    lines.append(f"原文 {len(s.raw)} 字；模型：{result.model_name}；结论：{verdict}")
    lines.append(
        f"闸门计数：✓通过 {c['pass']}  ·  ⚠警告 {c['warn']}  "
        f"· 信息 {c['info']}  ·  ✗错误 {c['error']}"
    )
    lines.append("-" * 78)
    lines.append("标点稿（专名标签已剥离）：")
    lines.append(r.clean_text)
    lines.append("-" * 78)
    for f in r.findings:
        if f.check in ("fidelity", "tag-grammar", "quote-pairs", "marks", "citations"):
            icon = _STATUS_ICON.get(f.status, "·")
            head = colorize(f"[{icon} {f.check}/{f.code}]", f.status, use_color)
            lines.append(f"{head} {f.message}")
    if r.citations:
        lines.append("-" * 78)
        lines.append("引文起止核对（仅列精确命中与待复核项）：")
        shown = 0
        for ci in r.citations:
            status = ci.review_status()
            if status == "exact":
                loc = f"《{ci.book}》" + (f"·{ci.chapter}" if ci.chapter else "")
                lines.append(
                    colorize(
                        f"  ✓ 「{ci.quote[:28]}」→ {loc} "
                        f"原典第 {ci.source_start + 1}–{ci.source_end} 字",
                        "pass", use_color,
                    )
                )
                shown += 1
            elif status == "mismatch":
                lines.append(
                    colorize(
                        f"  ✗ 标称《{ci.attributed_book}》的「{ci.quote[:28]}」"
                        f"与本地原典对不上起止；近邻《{ci.hint_book}》"
                        f"·{ci.hint_chapter}「{ci.hint_snippet[:20]}」"
                        f"({ci.hint_ratio:.2f})",
                        "error", use_color,
                    )
                )
                shown += 1
            elif status == "variant":
                lines.append(
                    colorize(
                        f"  ⚠ 「{ci.quote[:28]}」近《{ci.hint_book}》·{ci.hint_chapter}"
                        f"「{ci.hint_snippet[:20]}」({ci.hint_ratio:.2f})，"
                        f"异文/节引待对勘",
                        "warn", use_color,
                    )
                )
                shown += 1
        if shown == 0:
            lines.append("  （引号内容均为史书正文对话，无需与典籍语料核对）")
    lines.append("=" * 78)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

_CSS = """
:root{
  --bg:#f7f3ea; --paper:#fffdf7; --fg:#2b2620; --muted:#6f665a;
  --line:#e3d9c6; --accent:#7a1f1f;
  --person:#b3261e; --place:#155e9c; --book:#1b7a43;
  --ok:#1b7a43; --warn:#9a6200; --err:#b3261e; --info:#5b6470;
  --chip-bg:#efe7d6;
}
@media (prefers-color-scheme: dark){
  :root:not([data-theme="light"]){
    --bg:#1c1915; --paper:#26221c; --fg:#ece3d2; --muted:#b3a892;
    --line:#3d362b; --accent:#e0a458;
    --person:#ff8a80; --place:#82b1ff; --book:#81c784;
    --ok:#81c784; --warn:#ffcc80; --err:#ef9a9a; --info:#b0bec5;
    --chip-bg:#332d24;
  }
}
:root[data-theme="dark"]{
  --bg:#1c1915; --paper:#26221c; --fg:#ece3d2; --muted:#b3a892;
  --line:#3d362b; --accent:#e0a458;
  --person:#ff8a80; --place:#82b1ff; --book:#81c784;
  --ok:#81c784; --warn:#ffcc80; --err:#ef9a9a; --info:#b0bec5;
  --chip-bg:#332d24;
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{
  background:var(--bg); color:var(--fg);
  font-family:"Songti SC","Noto Serif CJK SC","Source Han Serif SC",serif;
  font-size:16px; line-height:1.9;
  padding:max(16px,env(safe-area-inset-left)) max(16px,env(safe-area-inset-right))
          48px max(16px,env(safe-area-inset-left));
}
.wrap{max-width:980px;margin:0 auto}
header.page{padding:28px 0 18px;border-bottom:2px solid var(--accent);margin-bottom:22px}
h1{font-size:26px;margin:0 0 8px;letter-spacing:2px}
.sub{color:var(--muted);font-size:14px;font-family:system-ui,sans-serif}
.cards{display:flex;flex-wrap:wrap;gap:12px;margin:18px 0 26px}
.card{background:var(--paper);border:1px solid var(--line);border-radius:10px;
  padding:14px 18px;min-width:150px;flex:1}
.card .num{font-size:30px;font-weight:700;font-family:system-ui,sans-serif}
.card .lbl{color:var(--muted);font-size:13px;font-family:system-ui,sans-serif}
.card.ok .num{color:var(--ok)} .card.warn .num{color:var(--warn)}
.card.err .num{color:var(--err)} .card.info .num{color:var(--info)}
section.sample{background:var(--paper);border:1px solid var(--line);border-radius:12px;
  padding:22px 26px;margin:0 0 26px;overflow:hidden}
h2{font-size:21px;margin:0 0 4px}
.src{color:var(--muted);font-size:14px;font-family:system-ui,sans-serif;margin-bottom:14px}
.verdict{display:inline-block;font-family:system-ui,sans-serif;font-size:13px;
  padding:3px 12px;border-radius:999px;margin:6px 0 14px}
.verdict.pass{background:color-mix(in srgb,var(--ok) 15%,transparent);color:var(--ok)}
.verdict.error{background:color-mix(in srgb,var(--err) 15%,transparent);color:var(--err)}
.legend{font-family:system-ui,sans-serif;font-size:13px;color:var(--muted);margin:0 0 10px}
.legend b{font-weight:600}
.zn{text-decoration-line:underline;text-decoration-thickness:2px;
  text-underline-offset:4px;white-space:nowrap}
.zn-人{text-decoration-color:var(--person);color:var(--person)}
.zn-地{text-decoration-color:var(--place);color:var(--place)}
.zn-书{text-decoration-color:var(--book);color:var(--book);font-weight:600}
.punctuated{font-size:18px;line-height:2.15;letter-spacing:.5px;
  background:var(--bg);border:1px dashed var(--line);border-radius:8px;
  padding:16px 18px;margin:10px 0 18px;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:14px;font-family:system-ui,sans-serif;
  margin:8px 0 14px;display:block;overflow-x:auto}
th,td{border:1px solid var(--line);padding:7px 10px;text-align:left;vertical-align:top}
th{background:var(--chip-bg);white-space:nowrap}
tr.pass td{color:var(--ok)} tr.warn td{color:var(--warn)} tr.error td{color:var(--err)}
tr.info td{color:var(--info)}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;
  background:var(--chip-bg);padding:1px 5px;border-radius:4px}
details.findings{margin-top:6px}
details.findings summary{cursor:pointer;font-family:system-ui,sans-serif;font-size:14px;
  color:var(--accent);padding:6px 0}
.finding{font-family:system-ui,sans-serif;font-size:13.5px;padding:7px 10px;
  border-left:4px solid var(--line);margin:6px 0;background:var(--bg);border-radius:0 6px 6px 0}
.finding.error{border-left-color:var(--err)} .finding.warn{border-left-color:var(--warn)}
.finding.pass{border-left-color:var(--ok)} .finding.info{border-left-color:var(--info)}
.badge{display:inline-block;font-size:11px;padding:1px 8px;border-radius:999px;
  margin-right:8px;font-family:system-ui,sans-serif;color:#fff}
.badge.error{background:var(--err)} .badge.warn{background:var(--warn)}
.badge.pass{background:var(--ok)} .badge.info{background:var(--info)}
footer{color:var(--muted);font-size:12.5px;font-family:system-ui,sans-serif;
  border-top:1px solid var(--line);padding-top:14px;margin-top:10px}
.mut{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:20px 26px;margin-bottom:26px}
.mut h2{font-size:19px}
@media (max-width:560px){
  body{font-size:15px}
  section.sample{padding:16px 14px}
  .punctuated{font-size:16.5px;padding:12px}
  .card{min-width:120px}
}
"""


def render_annotated_html(annotated: str) -> str:
    """把带标注稿转成 HTML：转义原文后将标签替换为专名 span。"""
    out: List[str] = []
    pos = 0
    for m in TAG_TOKEN_RE.finditer(annotated):
        out.append(html.escape(annotated[pos:m.start()]))
        t = m.group("type")
        if m.group("close"):
            out.append("</span>")
        else:
            out.append(f'<span class="zn zn-{t}">')
        pos = m.end()
    out.append(html.escape(annotated[pos:]))
    return "".join(out)


def _findings_table(findings) -> str:
    rows = []
    for f in findings:
        rows.append(
            f'<tr class="{f.status}"><td><span class="badge {f.status}">'
            f'{f.status}</span></td><td><code>{html.escape(f.check)}/'
            f'{html.escape(f.code)}</code></td>'
            f'<td>{html.escape(f.message)}</td></tr>'
        )
    return "<table><thead><tr><th>级别</th><th>闸门/代码</th><th>说明</th></tr></thead>" \
           f"<tbody>{''.join(rows)}</tbody></table>"


def _citations_table(citations) -> str:
    if not citations:
        return ""
    rows = []
    for c in citations:
        status = c.review_status()
        quote = html.escape(c.quote[:40])
        if status == "exact":
            loc = f"《{html.escape(c.book)}》" + (f"·{html.escape(c.chapter)}" if c.chapter else "")
            detail = f"原典第 {c.source_start + 1}–{c.source_end} 字：{html.escape(c.source_text)}"
            rows.append(
                f'<tr class="pass"><td>✓ 起止一致</td><td>{quote}</td>'
                f'<td>{loc}</td><td>{detail}</td></tr>'
            )
        elif status == "mismatch":
            loc = f"归属《{html.escape(c.attributed_book)}》"
            detail = (f"本地该书语料无连续原文；近邻《{html.escape(c.hint_book)}》"
                      f"·{html.escape(c.hint_chapter)}「{html.escape(c.hint_snippet)}」"
                      f"相似度 {c.hint_ratio:.2f}")
            rows.append(
                f'<tr class="error"><td>✗ 起止对不上</td><td>{quote}</td>'
                f'<td>{loc}</td><td>{detail}</td></tr>'
            )
        elif status == "variant":
            loc = f"近邻《{html.escape(c.hint_book)}》·{html.escape(c.hint_chapter)}"
            detail = (f"「{html.escape(c.hint_snippet)}」相似度 {c.hint_ratio:.2f}；"
                      f"疑异文 / 节引 / 通假，待人工对勘")
            rows.append(
                f'<tr class="warn"><td>⚠ 异文疑似</td><td>{quote}</td>'
                f'<td>{loc}</td><td>{detail}</td></tr>'
            )
        else:
            rows.append(
                f'<tr class="info"><td>· 正文对话</td><td>{quote}</td>'
                f'<td>—</td><td>史书正文对话 / 叙述，或语料未收录，不做引文核对</td></tr>'
            )
    return (
        '<h3 style="font-size:16px;margin:16px 0 6px">引文起止核对</h3>'
        '<table><thead><tr><th>结果</th><th>模型稿引文（归一化）</th>'
        '<th>典籍出处</th><th>起止 / 线索</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>'
    )


def render_html_report(results: List[SampleResult],
                       mutation_rows: Optional[List[Dict[str, Any]]] = None,
                       title: str = "古文标点助手 · 核对报告") -> str:
    total_err = sum(len(r.report.errors) for r in results)
    total_warn = sum(len(r.report.warnings) for r in results)
    total_pass = sum(
        sum(1 for f in r.report.findings if f.status == "pass") for r in results
    )
    total_marks = sum(len(r.report.marks) for r in results)
    total_cites = sum(len(r.report.citations) for r in results)

    sections: List[str] = []
    for r in results:
        s, rep = r.sample, r.report
        verdict_cls = "pass" if rep.accepted else "error"
        verdict_txt = "✓ 核对通过（无硬错误）" if rep.accepted else "✗ 核对不通过"
        sections.append(f"""
<section class="sample" id="{html.escape(s.id)}">
  <h2>{html.escape(s.title)}</h2>
  <div class="src">{html.escape(s.source)}　|　原文 {len(s.raw)} 字　|　模型：{html.escape(r.model_name)}</div>
  <span class="verdict {verdict_cls}">{verdict_txt}</span>
  <p class="legend">专名号图例：<span class="zn zn-人">人名</span>
  　<span class="zn zn-地">地名/国名</span>　<span class="zn zn-书">书名（《》）</span>
  　— 彩色下划线即专名号位置</p>
  <div class="punctuated">{render_annotated_html(r.annotated)}</div>
  {_citations_table(rep.citations)}
  <details class="findings" open>
    <summary>全部核对明细（{len(rep.findings)} 条）</summary>
    {_findings_table(rep.findings)}
  </details>
</section>""")

    mutation_html = ""
    if mutation_rows:
        mrows = []
        for m in mutation_rows:
            detected = m.get("detected_codes", [])
            expected = m.get("expected_codes", [])
            ok = m.get("all_detected", False)
            mrows.append(
                f'<tr class="{"pass" if ok else "error"}">'
                f'<td><span class="badge {"pass" if ok else "error"}">'
                f'{"已拦截" if ok else "漏检"}</span></td>'
                f'<td>{html.escape(m["name"])}</td>'
                f'<td><code>{html.escape("、".join(expected))}</code></td>'
                f'<td><code>{html.escape("、".join(detected))}</code></td></tr>'
            )
        mutation_html = f"""
<section class="mut">
  <h2>对抗性变异演示（故意破坏模型稿，验证闸门能否拦截）</h2>
  <table><thead><tr><th>结果</th><th>变异手法</th><th>期望命中闸门代码</th><th>实际命中</th></tr></thead>
  <tbody>{''.join(mrows)}</tbody></table>
</section>"""

    return f"""<title>{html.escape(title)}</title>
<style>{_CSS}</style>
<div class="wrap">
  <header class="page">
    <h1>古文标点助手 · 逐字核对报告</h1>
    <div class="sub">离线 Python 流水线 ｜ 桩模型 {html.escape("stub/1.0")} ｜
      五道闸门：逐字保真 · 标签语法 · 引号配对 · 专名号 · 引文起止</div>
  </header>
  <div class="cards">
    <div class="card ok"><div class="num">{len(results)}</div><div class="lbl">样例段落</div></div>
    <div class="card ok"><div class="num">{total_pass}</div><div class="lbl">通过项</div></div>
    <div class="card warn"><div class="num">{total_warn}</div><div class="lbl">警告（待人工复核）</div></div>
    <div class="card err"><div class="num">{total_err}</div><div class="lbl">硬错误</div></div>
    <div class="card info"><div class="num">{total_marks}</div><div class="lbl">专名标注处</div></div>
    <div class="card info"><div class="num">{total_cites}</div><div class="lbl">引文核对条次</div></div>
  </div>
  {''.join(sections)}
  {mutation_html}
  <footer>
    本报告由 ancient_punct 自动生成：模型输出仅允许插入标点与专名标签，
    剥离后与原文逐字比对；引文比对使用研究所本地典籍语料，全程无网络访问。
  </footer>
</div>"""


def write_html_report(path: Path | str, results: List[SampleResult],
                      mutation_rows: Optional[List[Dict[str, Any]]] = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html_report(results, mutation_rows), encoding="utf-8")
    return path
