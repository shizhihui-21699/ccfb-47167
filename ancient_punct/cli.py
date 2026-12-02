"""古文标点助手命令行。

子命令
------
demo          跑全部随仓史书样例（默认进程内桩；--http 走桩服务），
              输出终端核对摘要，并在 out/ 写标点稿、JSON 报告、HTML 报告、
              变异拦截报告。
serve         启动 HTTP 桩服务（默认 127.0.0.1:8765）。
punctuate     对单个无标点原文文件调用模型（桩）并输出带标注稿。
verify        对外部模型返回的带标注稿执行全部核对（--raw 给原文）。
mutate-demo   运行对抗性变异演示，验证各闸门的拦截能力。
check-data    校验专名表 / 语料 / 样例标定稿与全部闸门。

所有功能仅依赖 Python 标准库，可在隔离机房直接运行。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .corpus import Corpus
from .gazetteer import Gazetteer, validate_gazetteer_file, DEFAULT_DATA_DIR
from .mutations import run_mutation_demo
from .pipeline import (
    load_knowledge,
    load_samples,
    results_to_dict,
    run_all,
)
from .report import format_terminal_result, write_html_report
from .stub import (
    MODEL_NAME,
    ModelClient,
    ModelServiceError,
    StubPunctuationModel,
    run_serve,
    rule_punctuate,
)
from .verify import verify_annotated


def _use_color() -> bool:
    return sys.stdout.isatty() and "NO_COLOR" not in __import__("os").environ


def _build_model(args):
    if getattr(args, "http", None):
        client = ModelClient(args.http)
        try:
            health = client.health()
            print(f"已连接模型服务 {args.http}：{health}", file=sys.stderr)
        except ModelServiceError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        return client, f"HTTP {args.http}"
    gaz = Gazetteer.load(Path(args.data_dir) / "gazetteer.json")
    model = StubPunctuationModel(data_dir=args.data_dir, gazetteer=gaz)
    return model, f"{MODEL_NAME} in-process"


# ---------------------------------------------------------------------------
# demo
# ---------------------------------------------------------------------------

def cmd_demo(args) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else DEFAULT_DATA_DIR
    samples = load_samples(data_dir)
    gazetteer, corpus = load_knowledge(data_dir)
    model, model_name = _build_model(args)

    print(f"古文标点助手 v{__version__} ｜ 数据目录 {data_dir}", file=sys.stderr)
    print(f"装载史书样例 {len(samples)} 段：" +
          "、".join(f"{s.id}《{s.source.split('》')[0].strip('《')}》" for s in samples),
          file=sys.stderr)
    print(f"专名表 {gazetteer.summary()}；本地典籍语料 {len(corpus.entries)} 条"
          f"（{ '、'.join(corpus.books()) }）", file=sys.stderr)

    results = run_all(
        samples, model, gazetteer, corpus,
        strict_citations=args.strict, model_name=model_name,
    )

    use_color = _use_color() and not args.no_color
    for r in results:
        print(format_terminal_result(r, use_color=use_color))

    # 变异演示
    mutation_rows = None
    if not args.no_mutations:
        mutation_rows = run_mutation_demo(data_dir, gazetteer, corpus)
        print("\n" + "#" * 78)
        print("对抗性变异演示（破坏正确草稿，检验闸门拦截）")
        print("#" * 78)
        for m in mutation_rows:
            mark = "✓ 已拦截" if m["all_detected"] else "✗ 漏检"
            print(f"  {mark}  {m['name']}")
            print(f"         期望: {', '.join(m['expected_codes'])}")
            print(f"         实得: {', '.join(m['detected_codes'])}")
        if not all(m["all_detected"] for m in mutation_rows):
            print("错误：存在变异未被任何闸门拦截！", file=sys.stderr)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    for r in results:
        (out_dir / f"{r.sample.id}.annotated.txt").write_text(
            r.annotated, encoding="utf-8")
        (out_dir / f"{r.sample.id}.punctuated.txt").write_text(
            r.clean_text + "\n", encoding="utf-8")

    report_path = out_dir / "report.json"
    report_path.write_text(
        json.dumps(results_to_dict(results), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    mut_path = out_dir / "mutation_report.json"
    mut_path.write_text(
        json.dumps(mutation_rows or [], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    html_path = write_html_report(out_dir / "核对报告.html", results, mutation_rows)

    print(f"\n产物已写入 {out_dir.resolve()}", file=sys.stderr)
    print(f"  - 逐样例带标注稿 / 标点稿：<id>.annotated.txt / <id>.punctuated.txt",
          file=sys.stderr)
    print(f"  - 结构化报告：{report_path.name}", file=sys.stderr)
    print(f"  - 变异拦截报告：{mut_path.name}", file=sys.stderr)
    print(f"  - HTML 核对报告：{html_path.name}", file=sys.stderr)

    all_accepted = all(r.report.accepted for r in results)
    mutations_ok = mutation_rows is None or all(m["all_detected"] for m in mutation_rows)
    if args.strict and not all_accepted:
        return 1
    if not all_accepted or not mutations_ok:
        return 1
    print("\n全部样例核对通过，全部变异均被拦截。", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# serve
# ---------------------------------------------------------------------------

def cmd_serve(args) -> int:
    run_serve(host=args.host, port=args.port, data_dir=args.data_dir)
    return 0


# ---------------------------------------------------------------------------
# punctuate
# ---------------------------------------------------------------------------

def cmd_punctuate(args) -> int:
    raw = Path(args.input).read_text(encoding="utf-8").strip()
    data_dir = Path(args.data_dir) if args.data_dir else DEFAULT_DATA_DIR
    if args.rule:
        gaz = Gazetteer.load(data_dir / "gazetteer.json")
        annotated = rule_punctuate(raw, gaz)
        model_name = "rule"
    else:
        model, model_name = _build_model(args)
        annotated = model.punctuate(raw)

    if args.out:
        Path(args.out).write_text(annotated + "\n", encoding="utf-8")
        print(f"已写入 {args.out}（模型：{model_name}）", file=sys.stderr)
    else:
        print(annotated)
    return 0


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------

def cmd_verify(args) -> int:
    raw = Path(args.raw).read_text(encoding="utf-8").strip()
    annotated = Path(args.annotated).read_text(encoding="utf-8").strip()
    data_dir = Path(args.data_dir) if args.data_dir else DEFAULT_DATA_DIR
    gazetteer, corpus = load_knowledge(data_dir)
    if args.no_corpus:
        corpus = Corpus([])
    report = verify_annotated(
        raw=raw, annotated=annotated, gazetteer=gazetteer,
        corpus=corpus, strict_citations=args.strict,
    )
    c = report.counts()
    if args.json:
        # 机器可读：stdout 只输出 JSON；人类摘要走 stderr
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        print(f"核对结论：{'通过' if report.accepted else '不通过'}　"
              f"错误 {c['error']} / 警告 {c['warn']}", file=sys.stderr)
    else:
        print(f"核对结论：{'通过' if report.accepted else '不通过'}　"
              f"错误 {c['error']} / 警告 {c['warn']} / 信息 {c['info']} / 通过 {c['pass']}")
        for f in report.findings:
            icon = {"error": "✗", "warn": "⚠", "info": "·", "pass": "✓"}[f.status]
            print(f"[{icon} {f.check}/{f.code}] {f.message}")
    return 0 if report.accepted and (not args.strict or not report.warnings) else 1


# ---------------------------------------------------------------------------
# mutate-demo
# ---------------------------------------------------------------------------

def cmd_mutate(args) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else DEFAULT_DATA_DIR
    rows = run_mutation_demo(data_dir)
    for m in rows:
        mark = "✓" if m["all_detected"] else "✗"
        print(f"{mark} {m['name']}：期望 {', '.join(m['expected_codes'])}"
              f"｜实得 {', '.join(m['detected_codes'])}")
    if args.out:
        Path(args.out).write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all(m["all_detected"] for m in rows) else 1


# ---------------------------------------------------------------------------
# check-data
# ---------------------------------------------------------------------------

def cmd_check_data(args) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else DEFAULT_DATA_DIR
    problems: List[str] = []
    problems.extend(validate_gazetteer_file(data_dir / "gazetteer.json"))

    samples = load_samples(data_dir)
    gazetteer, corpus = load_knowledge(data_dir)
    model = StubPunctuationModel(data_dir=data_dir, gazetteer=gazetteer)
    for s in samples:
        annotated = model.punctuate(s.raw)
        report = verify_annotated(s.raw, annotated, gazetteer, corpus,
                                 strict_citations=False)
        for f in report.errors:
            problems.append(f"[{s.id}] {f.check}/{f.code}: {f.message}")
    if problems:
        print("数据自检发现问题：", file=sys.stderr)
        for p in problems:
            print("  - " + p, file=sys.stderr)
        return 1
    print(f"数据自检通过：{len(samples)} 段样例标定稿全部通过五道闸门；"
          f"专名表 {gazetteer.summary()}；语料 {len(corpus.entries)} 条。")
    return 0


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ancient_punct",
        description="古文标点助手：模型断句加标点与专名号，程序逐字核对、"
                    "校验引号配对与引文起止（离线、仅标准库）。",
    )
    p.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR),
                   help="数据目录（默认包内 data/）")
    p.add_argument("--version", action="version", version=f"ancient_punct {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    # 子命令也接受 --data-dir（可放在子命令之后）；主解析器上的同名参数
    # 保证 `cli --data-dir X <cmd>` 写法同样可用。
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR),
                        help="数据目录（默认包内 data/）")

    d = sub.add_parser("demo", parents=[common],
                       help="运行全部样例与变异演示，生成报告")
    d.add_argument("--http", default=None,
                  help="模型服务地址（如 http://127.0.0.1:8765）；缺省用进程内桩")
    d.add_argument("--out", default="out", help="产物目录（默认 out）")
    d.add_argument("--strict", action="store_true",
                    help="严格模式：引文未精确对上典籍也算硬错误")
    d.add_argument("--no-color", action="store_true")
    d.add_argument("--no-mutations", action="store_true", help="跳过变异演示")
    d.set_defaults(func=cmd_demo)

    s = sub.add_parser("serve", parents=[common], help="启动 HTTP 桩服务")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(func=cmd_serve)

    pu = sub.add_parser("punctuate", parents=[common],
                        help="对单个原文文件调用模型")
    pu.add_argument("--input", "-i", required=True, help="无标点原文文件（UTF-8）")
    pu.add_argument("--out", "-o", default=None, help="输出文件（缺省打印到标准输出）")
    pu.add_argument("--http", default=None, help="模型服务地址；缺省用进程内标定桩")
    pu.add_argument("--rule", action="store_true",
                    help="强制使用内置规则标注器（不走样例标定稿）")
    pu.set_defaults(func=cmd_punctuate)

    v = sub.add_parser("verify", parents=[common], help="核对一份带标注稿")
    v.add_argument("--raw", "-r", required=True, help="原始无标点原文文件")
    v.add_argument("--annotated", "-a", required=True, help="模型返回的带标注稿文件")
    v.add_argument("--strict", action="store_true", help="引文不匹配按硬错误处理")
    v.add_argument("--no-corpus", action="store_true", help="不加载典籍语料")
    v.add_argument("--json", action="store_true", help="只输出完整 JSON 报告")
    v.set_defaults(func=cmd_verify)

    m = sub.add_parser("mutate-demo", parents=[common],
                       help="运行对抗性变异演示")
    m.add_argument("--out", default=None, help="把变异结果写入 JSON 文件")
    m.set_defaults(func=cmd_mutate)

    c = sub.add_parser("check-data", parents=[common],
                       help="校验数据与全部样例标定稿")
    c.set_defaults(func=cmd_check_data)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
