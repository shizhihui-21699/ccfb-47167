"""古文标点助手 —— 标注协议与逐字核对基础工具。

模型（当前为桩服务）返回的文本是一条「带标注的古文」，其语法约定如下：

1. 原文的每一个字都必须按原顺序保留，模型只能 *插入* 内容：
   - 新式标点，字符集合见 :data:`PUNCTUATION`；
   - 专名号编码标签（见下），标签本身是标注语法，核对时整体剥离。

2. 专名号用成对标签表示，标签只承载「专名类别」，不改动任何原字::

       ⟦人⟧项羽⟦/人⟧          人名（含字、号、称呼、爵位指称）
       ⟦地⟧霸上⟦/地⟧          地名 / 国名 / 朝代名 / 部族名
       ⟦书⟧《史记》⟦/书⟧      书名（书名号《》是新式标点，标签承载专名号类别）

   标签括号使用 U+27E6 ``⟦`` 与 U+27E7 ``⟧``，与中文引号、书名号、
   黑括号都不冲突，且能被 UTF-8 / JSON 无损传输。

3. 剥离全部标签后得到「标点文本」``visible``；再用
   :func:`fidelity_opcodes` 与原始文本做序列比对，
   任何不在 :data:`PUNCTUATION` 内的插入、任何缺字、任何替换都是
   「模型改动原文」的硬错误。

本模块只做无副作用的解析与比对，不依赖任何第三方库。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 协议常量
# ---------------------------------------------------------------------------

#: 允许模型插入的新式标点（含中文标点与少量 ASCII 标点）。
#: 注意：专名标签语法不在此集合中，它由 TAG_TOKEN_RE 单独识别并剥离。
PUNCTUATION: frozenset = frozenset(
    "，。、；：？！"          # 句读点号
    "“”‘’"                    # 弯引号（对话）
    "（）《》〈〉"            # 括号 / 书名号
    "…—·"                     # 省略号（U+2026）、破折号（U+2014）、间隔号
    ",.;:?!"                  # 兼容 ASCII 标点
    '"\'()[]'
)

#: 专名类别 → 中文标签字。
MARK_TYPES: Tuple[str, ...] = ("人", "地", "书")

#: 标签词法：``⟦人⟧`` 开标签、``⟦/人⟧`` 闭标签。
TAG_TOKEN_RE = re.compile(r"⟦(?P<close>/)?(?P<type>[人地书])⟧")

#: 引号 / 括号配对表：开符 → 闭符。
BRACKET_PAIRS: Dict[str, str] = {
    "“": "”",
    "‘": "’",
    "（": "）",
    "《": "》",
    "〈": "〉",
    "(": ")",
    "[": "]",
}
#: 闭符 → 开符（配对校验用）。
CLOSER_TO_OPENER: Dict[str, str] = {v: k for k, v in BRACKET_PAIRS.items()}

#: 中文弯引号（对话引号），引文核对只取双引号 span。
DOUBLE_QUOTE_OPEN = "“"
DOUBLE_QUOTE_CLOSE = "”"
SINGLE_QUOTE_OPEN = "‘"
SINGLE_QUOTE_CLOSE = "’"


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class TagEvent:
    """一次标签词法事件（开或闭），位置以「剥离标签后的文本」计。"""

    is_close: bool
    mark_type: str
    #: 该标签边界在 visible 文本中的下标。
    vis_pos: int
    #: 标签在原始带标注串中的起止（便于报错定位）。
    ann_start: int
    ann_end: int


@dataclass
class Mark:
    """一个已配对的专名标注。"""

    mark_type: str
    #: 标签内层文本（可能含《》等标点，如书类）。
    inner: str
    #: 内层在 visible 中的区间 [vis_start, vis_end)。
    vis_start: int
    vis_end: int
    #: 映射回原始无标点原文的字符区间 [raw_start, raw_end)；
    #: 保真比对通过时与原文严格对应。
    raw_start: Optional[int] = None
    raw_end: Optional[int] = None

    @property
    def entity(self) -> str:
        """去掉内层标点后的专名文字（应等于原文片段）。"""
        return normalize_text(self.inner)


@dataclass
class QuoteSpan:
    """一对配对引号所包裹的区间。"""

    opener: str
    closer: str
    vis_start: int          # 开引号在 visible 中的位置
    vis_end: int            # 闭引号在 visible 中的位置（含）
    inner_start: int        # 引号内容起点
    inner_end: int          # 引号内容终点（闭引号前）
    inner: str

    @property
    def is_dialogue_double(self) -> bool:
        return self.opener == DOUBLE_QUOTE_OPEN


@dataclass
class ParsedAnnotation:
    """:func:`parse_annotated` 的结果。"""

    annotated: str
    #: 剥离全部专名标签后的文本（即「标点稿」）。
    visible: str
    tags: List[TagEvent] = field(default_factory=list)
    marks: List[Mark] = field(default_factory=list)
    #: 标签未闭合 / 类型错配等语法错误（中文描述 + 定位）。
    tag_errors: List[str] = field(default_factory=list)
    #: visible 下标 → 原文下标（仅 equal 对齐块），用于把标注映射回原文。
    vis_to_raw: Dict[int, int] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 文本归一化
# ---------------------------------------------------------------------------

def normalize_text(s: str) -> str:
    """删除所有允许插入的标点与空白，得到「纯原文字符串」。

    用于引文比对、专名文字提取。**不做** Unicode NFKC 之类的规范化，
    以免把异字 / 异体字悄悄合并——逐字核对场景必须保留码位原貌。
    """
    return "".join(c for c in s if c not in PUNCTUATION and not c.isspace())


# ---------------------------------------------------------------------------
# 标注解析
# ---------------------------------------------------------------------------

def parse_annotated(annotated: str) -> ParsedAnnotation:
    """解析带标注文本，剥离标签并配对专名 span。

    标签按嵌套栈配对；未闭合、闭标签无匹配、同类错配都会记入
    ``tag_errors``，同时尽最大努力产出 marks。
    """
    result = ParsedAnnotation(annotated=annotated, visible="")
    visible_parts: List[str] = []
    pos = 0

    for m in TAG_TOKEN_RE.finditer(annotated):
        visible_parts.append(annotated[pos:m.start()])
        vis_pos = sum(len(p) for p in visible_parts)
        result.tags.append(
            TagEvent(
                is_close=bool(m.group("close")),
                mark_type=m.group("type"),
                vis_pos=vis_pos,
                ann_start=m.start(),
                ann_end=m.end(),
            )
        )
        pos = m.end()
    visible_parts.append(annotated[pos:])
    result.visible = "".join(visible_parts)

    # 栈式配对标签
    stack: List[TagEvent] = []
    for ev in result.tags:
        if not ev.is_close:
            stack.append(ev)
            continue
        if not stack:
            result.tag_errors.append(
                f"第 {ev.ann_start} 字符附近出现多余的闭标签 ⟦/{ev.mark_type}⟧，"
                f"没有对应的开标签"
            )
            continue
        opener = stack.pop()
        if opener.mark_type != ev.mark_type:
            result.tag_errors.append(
                f"专名标签错配：开标签为 ⟦{opener.mark_type}⟧"
                f"（标注起点 {opener.ann_start}），闭标签却是 "
                f"⟦/{ev.mark_type}⟧（位置 {ev.ann_start}）"
            )
            # 类型错配时仍按开标签类型成 span，便于后续检查暴露问题
        result.marks.append(
            Mark(
                mark_type=opener.mark_type,
                inner=result.visible[opener.vis_pos:ev.vis_pos],
                vis_start=opener.vis_pos,
                vis_end=ev.vis_pos,
            )
        )

    for leftover in stack:
        result.tag_errors.append(
            f"开标签 ⟦{leftover.mark_type}⟧（位置 {leftover.ann_start}）"
            f"缺少对应的闭标签 ⟦/{leftover.mark_type}⟧"
        )

    return result


# ---------------------------------------------------------------------------
# 逐字保真比对
# ---------------------------------------------------------------------------

@dataclass
class FidelityIssue:
    kind: str               # 'insert-illegal' | 'missing' | 'replace'
    raw_range: Tuple[int, int]
    visible_range: Tuple[int, int]
    raw_text: str
    model_text: str
    message: str


def fidelity_check(raw: str, visible: str) -> Tuple[List[FidelityIssue], Dict[int, int]]:
    """把原文与标点稿做字符级序列比对。

    返回问题列表与 ``visible 下标 → raw 下标`` 的对齐映射（仅 equal 字符）。
    判定规则：

    * ``equal``：原字与模型稿一致，建立映射；
    * ``insert``：模型稿多出的字符必须全部是 :data:`PUNCTUATION`，
      否则属于「模型私自增字」；
    * ``delete``：原文有、模型稿没有的字 → 「脱字」；
    * ``replace``：同一区间两边不同 → 「改字」（模型动了原文）。
    """
    issues: List[FidelityIssue] = []
    vis_to_raw: Dict[int, int] = {}
    matcher = SequenceMatcher(None, raw, visible, autojunk=False)

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                vis_to_raw[j1 + k] = i1 + k
            continue

        raw_seg = raw[i1:i2]
        vis_seg = visible[j1:j2]

        if tag == "insert":
            illegal = [c for c in vis_seg if c not in PUNCTUATION]
            if illegal:
                shown = "".join(illegal)
                issues.append(
                    FidelityIssue(
                        kind="insert-illegal",
                        raw_range=(i1, i2),
                        visible_range=(j1, j2),
                        raw_text="",
                        model_text=vis_seg,
                        message=(
                            f"模型在原文第 {i1 + 1} 字附近插入了非标点字符 "
                            f"{shown!r}（插入片段 {vis_seg!r}）；模型只能加标点，"
                            f"不得新增原文字以外的字"
                        ),
                    )
                )
            # 纯标点插入是合法的，不产生 issue
        elif tag == "delete":
            issues.append(
                FidelityIssue(
                    kind="missing",
                    raw_range=(i1, i2),
                    visible_range=(j1, j2),
                    raw_text=raw_seg,
                    model_text="",
                    message=(
                        f"原文第 {i1 + 1}–{i2} 字「{raw_seg}」在模型稿中缺失"
                        f"（脱字），必须逐字保留"
                    ),
                )
            )
        else:  # replace
            issues.append(
                FidelityIssue(
                    kind="replace",
                    raw_range=(i1, i2),
                    visible_range=(j1, j2),
                    raw_text=raw_seg,
                    model_text=vis_seg,
                    message=(
                        f"原文第 {i1 + 1}–{i2} 字「{raw_seg}」被模型改成了"
                        f"「{vis_seg}」（改字）；标点助手不得改动原文一个字"
                    ),
                )
            )

    return issues, vis_to_raw


def attach_raw_spans(parsed: ParsedAnnotation) -> None:
    """利用保真对齐映射，为每个 mark 回填它在原文中的区间。"""
    for mark in parsed.marks:
        raw_indices = [
            parsed.vis_to_raw[v]
            for v in range(mark.vis_start, mark.vis_end)
            if v in parsed.vis_to_raw
        ]
        if raw_indices:
            mark.raw_start = min(raw_indices)
            mark.raw_end = max(raw_indices) + 1


# ---------------------------------------------------------------------------
# 引号 / 括号配对
# ---------------------------------------------------------------------------

@dataclass
class PairingIssue:
    message: str
    position: int
    kind: str               # 'unclosed' | 'stray-closer' | 'mismatch'


def check_bracket_pairs(visible: str) -> List[PairingIssue]:
    """校验所有引号 / 括号是否成对、不交叉。

    对话引号 ``“…”`` 是重点；``‘…’``、``（…）``、``《…》`` 一并校验。
    """
    issues: List[PairingIssue] = []
    stack: List[Tuple[str, int]] = []  # (开符, 位置)

    for idx, ch in enumerate(visible):
        if ch in BRACKET_PAIRS:
            stack.append((ch, idx))
        elif ch in CLOSER_TO_OPENER:
            wanted_opener = CLOSER_TO_OPENER[ch]
            if not stack:
                issues.append(
                    PairingIssue(
                        message=f"第 {idx + 1} 个字符处的闭符 {ch!r} 没有对应的开符",
                        position=idx,
                        kind="stray-closer",
                    )
                )
                continue
            opener, opos = stack[-1]
            if opener == wanted_opener:
                stack.pop()
            else:
                # 栈顶是另一种未闭合括号 → 交叉或错配
                issues.append(
                    PairingIssue(
                        message=(
                            f"引号/括号交叉或错配：位置 {opos + 1} 的开符 {opener!r} "
                            f"尚未闭合，位置 {idx + 1} 又出现 {ch!r}；"
                            f"对话引号必须成对闭合、不得交叉"
                        ),
                        position=idx,
                        kind="mismatch",
                    )
                )
                # 尝试把匹配的开符弹出，继续后续校验
                for k in range(len(stack) - 1, -1, -1):
                    if stack[k][0] == wanted_opener:
                        del stack[k:]
                        break

    for opener, pos in stack:
        issues.append(
            PairingIssue(
                message=(
                    f"开符 {opener!r}（位于标点稿第 {pos + 1} 字符，"
                    f"上下文「{visible[max(0, pos - 8):pos + 12]}」）缺少闭合符；"
                    f"对话引号必须成对闭合"
                ),
                position=pos,
                kind="unclosed",
            )
        )
    return issues


def extract_quote_spans(visible: str) -> List[QuoteSpan]:
    """提取所有成对的弯引号 span（双引号与单引号）。

    假定 :func:`check_bracket_pairs` 已通过；对未成对的引号尽力配对，
    未闭合的开引号不产生 span。
    """
    spans: List[QuoteSpan] = []
    openers = {DOUBLE_QUOTE_OPEN: DOUBLE_QUOTE_CLOSE,
               SINGLE_QUOTE_OPEN: SINGLE_QUOTE_CLOSE}
    stack: List[Tuple[str, int]] = []
    for idx, ch in enumerate(visible):
        if ch in openers:
            stack.append((ch, idx))
        elif ch in (DOUBLE_QUOTE_CLOSE, SINGLE_QUOTE_CLOSE):
            if not stack:
                continue
            opener, oidx = stack.pop()
            if openers.get(opener) != ch:
                # 错配时跳过
                continue
            spans.append(
                QuoteSpan(
                    opener=opener,
                    closer=ch,
                    vis_start=oidx,
                    vis_end=idx,
                    inner_start=oidx + 1,
                    inner_end=idx,
                    inner=visible[oidx + 1:idx],
                )
            )
    return spans


def context_before(visible: str, pos: int, window: int = 30) -> str:
    """取位置 pos 之前的一小段上下文（用于判断引文出处归属）。"""
    return visible[max(0, pos - window):pos]
