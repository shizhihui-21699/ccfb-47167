"""标点模型桩服务（离线、仅用标准库）。

研究所机房与互联网隔离，真正的标点模型尚未接入，本模块扮演它：

* :class:`StubPunctuationModel` 是模型的进程内实现：
  - 对随仓样例原文，返回预先标定好的确定性草稿
    （``data/stub_drafts/*.annotated.txt``），模拟模型在样例集上的输出，
    用于打通「模型 → 逐字核对 → 报告」全链路；
  - 对任意其他文本，运行内置的**规则断句 + 专名标注器**
    :func:`rule_punctuate`，给出一个结构完整的草稿（标点、成对引号、
    专名标签都齐备），证明桩服务不是简单的文件回放。

* :class:`StubHandler` / :func:`serve_stub` 用标准库
  ``http.server`` 提供 HTTP 契约：

  ``POST /punctuate``  请求 ``{"text": "<无标点原文>"}``
                       响应 ``{"ok": true, "text": "<带标注稿>", "model": "..."}``
  ``GET  /health``     健康检查。

* :class:`ModelClient` 是核对程序侧的 HTTP 客户端（urllib，无第三方依赖）。

将来接入真实模型时，只需让真实服务实现同一 HTTP 契约，或在管线中
注入任何带 ``punctuate(raw) -> str`` 方法的对象，核对引擎完全不变。
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional
from urllib import error as urllib_error
from urllib import request as urllib_request

from .gazetteer import Gazetteer, DEFAULT_DATA_DIR
from .protocol import MARK_TYPES

MODEL_NAME = "guwen-stub/1.0"


# ---------------------------------------------------------------------------
# 通用规则断句 / 专名标注（桩的「真实」逻辑）
# ---------------------------------------------------------------------------

#: 句末语气词 → 默认句末标点倾向
_FINAL_PARTICLES_Q = set("乎哉耶欤")          # 多表疑问 / 感叹
_FINAL_PARTICLES_E = set("也矣焉耳而已夫")     # 多表陈述 / 终结
_QUESTION_WORDS = ("何", "谁", "孰", "岂", "安", "恶", "焉", "奚", "曷", "胡", "奈何", "何如")

#: 言语动词 / 引语标志（按长度优先匹配）
_SPEECH_CUES = ("对曰", "问曰", "答曰", "曰", "云")
_CUE_RE = re.compile("|".join(_SPEECH_CUES))


def _rule_punctuation_plan(raw: str) -> Dict[int, str]:
    """生成「间隙 → 插入标点串」的计划（不含专名标签）。

    间隙 g 位于 ``raw[g-1]`` 与 ``raw[g]`` 之间（g=0 在文首）。
    规则只做保守的、可解释的插入；桩模型允许粗糙，结构性正确由核对
    引擎与测试保证。
    """
    plan: Dict[int, str] = {}
    n = len(raw)

    def put(gap: int, mark: str, *, override: bool = False) -> None:
        if override or gap not in plan:
            plan[gap] = mark
        else:
            # 同一间隙已有标点：简单拼接（极少发生）
            plan[gap] = plan[gap] + mark

    # 1) 言语标志：曰/云 之后加冒号与开引号。
    cue_ends = []
    for m in _CUE_RE.finditer(raw):
        gap = m.end()
        cue_ends.append((m.start(), gap))
        put(gap, "：“")

    # 2) 句末语气词 / 疑问词触发句末标点。
    for i, ch in enumerate(raw):
        gap = i + 1
        if ch in _FINAL_PARTICLES_Q:
            # 向前后看 8 字有无疑问词
            window = raw[max(0, i - 8):i + 1]
            mark = "？" if any(w in window for w in _QUESTION_WORDS) else "！"
            put(gap, mark)
        elif ch in _FINAL_PARTICLES_E:
            put(gap, "。")

    # 3) 句读：在常见并列 / 停顿虚词后加逗号（克制，只处理高频标志）。
    for i, ch in enumerate(raw):
        if ch in "而则故乃遂且":
            # 虚词后通常有停顿；但「而」在句首等情况由位置自然处理
            put(i + 1, "，")
    # 「，」不应紧贴句末标点：若某间隙同时被句末规则占用，保留句末标点。
    for gap in list(plan):
        if plan[gap] in ("。", "？", "！"):
            continue

    # 4) 对话引号闭合：对每个开引号，找到 cue 之后第一个句末标点间隙，
    #    在其后补闭引号；若全文只有一个 cue 且没有句末标点，则在文末补。
    #    从后往前处理，避免间隙覆盖。
    terminal_gaps = sorted(
        g for g, mk in plan.items() if mk in ("。", "？", "！")
    )
    for cue_start, cue_gap in reversed(cue_ends):
        # cue_gap 处插入了 “ ；找 cue 之后第一个句末标点
        close_gap = None
        for g in terminal_gaps:
            if g >= cue_gap:
                close_gap = g
                break
        if close_gap is None:
            close_gap = n  # 文末
        # 在句末标点之后插入 ”：把闭引号追加到该间隙的标点串末尾
        existing = plan.get(close_gap, "")
        if existing and existing[-1] in "。？！":
            plan[close_gap] = existing + "”"
        elif close_gap == n:
            plan[n] = existing + "。”" if existing else "。”"
        else:
            plan[close_gap] = existing + "”"

    return plan


def rule_punctuate(raw: str, gazetteer: Gazetteer) -> str:
    """规则桩模型：标点 + 成对引号 + 专名标签，返回带标注稿。"""
    entities = gazetteer.scan(raw)
    plan = _rule_punctuation_plan(raw)

    # 专名 span 内部的间隙不允许插入任何标点——标点不能把
    # 「且鞮侯单于」这类专名从中间劈开（否则核对闸门会报
    # mark-inner-punctuation）。
    internal_gaps = {
        g
        for ent in entities
        for g in range(ent.start + 1, ent.end)
    }
    for g in internal_gaps:
        plan.pop(g, None)

    # 每个间隙收集 (priority, text)；priority 小的先输出：
    # 闭标签(0) → 标点(1) → 开标签(2)
    inserts: Dict[int, list] = {}

    def add(gap: int, priority: int, text: str) -> None:
        inserts.setdefault(gap, []).append((priority, text))

    # 专名标签
    for ent in entities:
        if ent.mark_type == "书":
            add(ent.start, 2, f"⟦书⟧《")
            add(ent.end, 0, f"》⟦/书⟧")
        else:
            add(ent.start, 2, f"⟦{ent.mark_type}⟧")
            add(ent.end, 0, f"⟦/{ent.mark_type}⟧")

    # 标点计划（拆成字符级插入串，整体作为 priority=1）
    for gap, mark in plan.items():
        add(gap, 1, mark)

    parts: list[str] = []
    n = len(raw)
    for g in range(n + 1):
        if g in inserts:
            for _, text in sorted(inserts[g], key=lambda x: x[0]):
                parts.append(text)
        if g < n:
            parts.append(raw[g])
    return "".join(parts)


# ---------------------------------------------------------------------------
# 桩模型（带样例标定稿）
# ---------------------------------------------------------------------------

class StubPunctuationModel:
    """进程内桩模型。

    样例标定稿从 ``data/samples.json`` 清单与 ``data/stub_drafts/`` 加载；
    未命中样例的文本走 :func:`rule_punctuate`。
    """

    def __init__(self, data_dir: Path | str | None = None, gazetteer: Optional[Gazetteer] = None):
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.gazetteer = gazetteer or Gazetteer.load(self.data_dir / "gazetteer.json")
        self._scripts: Dict[str, str] = {}
        self._load_scripts()

    def _load_scripts(self) -> None:
        manifest_path = self.data_dir / "samples.json"
        if not manifest_path.exists():
            return
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for item in manifest.get("samples", []):
            raw_path = self.data_dir / item["sample_file"]
            draft_path = self.data_dir / item["draft_file"]
            if not raw_path.exists() or not draft_path.exists():
                continue
            raw = raw_path.read_text(encoding="utf-8").strip()
            draft = draft_path.read_text(encoding="utf-8").strip()
            self._scripts[raw] = draft

    def punctuate(self, raw: str) -> str:
        raw = raw.strip()
        scripted = self._scripts.get(raw)
        if scripted is not None:
            return scripted
        return rule_punctuate(raw, self.gazetteer)

    # 便于管线统一调用
    def __call__(self, raw: str) -> str:
        return self.punctuate(raw)


# ---------------------------------------------------------------------------
# HTTP 桩服务
# ---------------------------------------------------------------------------

class StubHandler(BaseHTTPRequestHandler):
    server_version = f"GuwenStub/{MODEL_NAME}"
    model: StubPunctuationModel = None  # type: ignore[assignment]  # 由 server 注入

    def log_message(self, fmt: str, *args) -> None:  # 精简日志
        import sys
        sys.stderr.write(f"[stub] {self.address_string()} - {fmt % args}\n")

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") in ("/health", "/healthz"):
            self._send_json(200, {"ok": True, "service": "guwen-punct-stub",
                                  "model": MODEL_NAME})
        else:
            self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") != "/punctuate":
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            text = payload.get("text")
            if not isinstance(text, str) or not text.strip():
                self._send_json(400, {"ok": False, "error": "请求字段 text 必须是非空字符串"})
                return
            annotated = self.model.punctuate(text)
            self._send_json(200, {"ok": True, "model": MODEL_NAME, "text": annotated})
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            self._send_json(400, {"ok": False, "error": f"请求体不是合法 JSON/UTF-8: {exc}"})
        except Exception as exc:  # 桩服务自身异常不应拖垮进程
            self._send_json(500, {"ok": False, "error": f"桩模型内部错误: {exc}"})


def serve_stub(host: str = "127.0.0.1", port: int = 8765,
               data_dir: Path | str | None = None) -> ThreadingHTTPServer:
    """启动桩服务（阻塞当前线程，直到 Ctrl+C）。返回 server 以便测试。"""
    model = StubPunctuationModel(data_dir=data_dir)
    server = ThreadingHTTPServer((host, port), StubHandler)
    server.model = model  # type: ignore[attr-defined]
    # 让 handler 类能拿到同一模型实例
    StubHandler.model = model  # type: ignore[assignment]
    return server


def run_serve(host: str = "127.0.0.1", port: int = 8765,
              data_dir: Path | str | None = None) -> None:
    server = serve_stub(host, port, data_dir)
    import sys
    print(f"古文标点桩服务已启动: http://{host}:{port}", file=sys.stderr)
    print(f"  POST /punctuate  {{\"text\": \"...\"}}", file=sys.stderr)
    print(f"  GET  /health", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[stub] 收到中断，关闭服务", file=sys.stderr)
    finally:
        server.server_close()


# ---------------------------------------------------------------------------
# HTTP 客户端（核对程序侧）
# ---------------------------------------------------------------------------

class ModelServiceError(RuntimeError):
    pass


class ModelClient:
    """真实 / 桩模型 HTTP 服务的客户端，契约与桩服务一致。"""

    def __init__(self, base_url: str = "http://127.0.0.1:8765", timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def health(self) -> dict:
        req = urllib_request.Request(f"{self.base_url}/health", method="GET")
        with urllib_request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def punctuate(self, raw: str) -> str:
        body = json.dumps({"text": raw}, ensure_ascii=False).encode("utf-8")
        req = urllib_request.Request(
            f"{self.base_url}/punctuate",
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib_request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib_error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise ModelServiceError(f"模型服务返回 HTTP {exc.code}: {detail}") from exc
        except urllib_error.URLError as exc:
            raise ModelServiceError(
                f"无法连接模型服务 {self.base_url}：{exc.reason}。"
                f"请先启动桩服务（python -m ancient_punct.cli serve），"
                f"或使用 --in-process 进程内桩。"
            ) from exc
        if not payload.get("ok") or not isinstance(payload.get("text"), str):
            raise ModelServiceError(f"模型服务响应不符合契约: {payload}")
        return payload["text"]
