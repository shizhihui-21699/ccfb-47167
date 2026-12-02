# 古文标点助手（离线版）

为古籍整理研究所构建的 Python 古文标点流水线：把**没有标点的史书原文**交给
标点模型断句、加新式标点并标注**专名号**（人名 / 地名 / 书名），随后由
**独立的核对程序**逐字校验模型输出——模型只允许插入标点与专名标记，
**不得改动原文一个字**；引文必须与研究所本地典籍语料**对得上起止**；
对话引号必须成对闭合；专名号必须标对类别与位置。

研究所机房与互联网隔离，因此本项目：

- **零第三方依赖**，仅用 Python 标准库（Python ≥ 3.9）；
- 所有数据（样例原文、专名表、典籍语料、桩模型标定稿）均随仓发布，全程无网络访问；
- 标点模型暂由一个**本地 HTTP 桩服务**扮演，真实模型上线时只需替换同一 HTTP 契约，核对引擎不变。

---

## 1. 快速开始

```bash
# 运行全部 70 个测试（协议 / 闸门 / 端到端 / HTTP / CLI）
./run_tests.sh

# 一键演示：启动 HTTP 桩服务 → 经 HTTP 跑六段史书样例 → 生成报告 → 自动关服务
./run_demo.sh                       # 默认 127.0.0.1:8765
STUB_PORT=8791 ./run_demo.sh       # 端口被占用时换端口

# 或直接走进程内桩（无需启动服务）
python3 -m ancient_punct.cli demo

# 单独启动桩服务（供真实客户端 / 人工 curl 调用）
python3 -m ancient_punct.cli serve --host 127.0.0.1 --port 8765

# 校验数据与全部样例标定稿
python3 -m ancient_punct.cli check-data
```

`demo` 产物写入 `out/`：

| 文件 | 内容 |
|---|---|
| `out/<id>.annotated.txt` | 模型原始返回（含专名标签） |
| `out/<id>.punctuated.txt` | 剥离标签后的标点稿（可直接交整理人员） |
| `out/report.json` | 全量结构化核对报告（每条发现、专名区间、引文偏移） |
| `out/mutation_report.json` | 8 个对抗性变异用例的拦截结果 |
| `out/核对报告.html` | 自包含 HTML 报告：专名线渲染、引文起止表、闸门明细、变异拦截表 |

其他常用命令：

```bash
# 对任意无标点原文调用桩（样例命中标定稿，其余文本走内置规则标注器）
python3 -m ancient_punct.cli punctuate -i 我的原文.txt
python3 -m ancient_punct.cli punctuate -i 我的原文.txt -o 标注稿.txt --http http://127.0.0.1:8765
python3 -m ancient_punct.cli punctuate -i 短文.txt --rule     # 强制内置规则器

# 核对一份外部模型（真实模型 / 人工）返回的带标注稿
python3 -m ancient_punct.cli verify -r 原文.txt -a 模型稿.txt
python3 -m ancient_punct.cli verify -r 原文.txt -a 模型稿.txt --strict --json

# 只跑对抗性变异演示
python3 -m ancient_punct.cli mutate-demo
```

退出码：`demo` / `verify` / `mutate-demo` 在存在未通过硬闸门（或变异漏检）时返回 `1`，
可直接接入研究所的批处理 / CI。`--strict` 下引文未能精确对上典籍也按硬错误处理。

---

## 2. 系统架构

```
无标点原文 data/samples/*.txt
        │
        ▼
┌──────────────────────┐   HTTP POST /punctuate    ┌─────────────────────────┐
│  管线 pipeline.py     │ ─────────────────────────▶ │  桩模型服务 stub.py      │
│  （编排 / 报告）       │ ◀───────────────────────── │  StubPunctuationModel   │
│                      │   {"ok":true,"text":…}     │   ├─ 样例标定稿（确定性） │
│                      │                            │   └─ 规则断句+专名标注器  │
└──────────┬───────────┘                            └─────────────────────────┘
           │ 模型返回的带标注稿（唯一信任边界之外的输入）
           ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 核对引擎 verify.py（五道闸门，全部本机执行）                            │
│  1 fidelity    protocol.fidelity_check   逐字 SequenceMatcher 比对     │
│  2 tag-grammar protocol.parse_annotated  专名标签成对 / 类型 / 嵌套    │
│  3 quote-pairs protocol.check_bracket_pairs  引号括号成对闭合不交叉     │
│  4 marks       gazetteer.scan + 双向区间比对  专名不漏/不滥/不错类     │
│  5 citations   corpus.Corpus.match        引文 ↔ 本地典籍连续子串+偏移  │
└──────────┬───────────────────────────────────────────────────────────┘
           ▼
 VerificationReport（accepted / findings / marks / citations）
           │
           ▼
 report.py：终端摘要 + out/report.json + out/核对报告.html
 mutations.py：8 类故意破坏 → 验证每道闸门都能拦截
```

关键原则：**核对程序不信任模型的任何输出**。模型返回的字符串被当作不可信数据，
经词法解析、字符级对齐、独立重扫专名表、独立检索语料后才给出结论。

---

## 3. 标注协议（模型输出格式）

模型在原文中**只插入**两类东西：

1. **新式标点**（白名单见 `protocol.PUNCTUATION`）：
   `，。、；：？！“”‘’（）《》〈〉……—·` 及兼容 ASCII 标点；
2. **专名号编码标签**（标签是标注语法，核对时整体剥离，不进入正文）：

| 类别 | 语法 | 示例 |
|---|---|---|
| 人名 | `⟦人⟧姓名⟦/人⟧` | `⟦人⟧项羽⟦/人⟧` |
| 地名 / 国名 / 朝代 / 部族 | `⟦地⟧地名⟦/地⟧` | `⟦地⟧霸上⟦/地⟧` |
| 书名 | `⟦书⟧《书名》⟦/书⟧` | `⟦书⟧《史记》⟦/书⟧` |

标签括号使用 U+27E6/U+27E7 `⟦⟧`，与中文引号、书名号、黑括号均不冲突，
可经 JSON/UTF-8 无损传输。书类标签内层必须带 `《》`（新式书名号兼作书名专名标记）。

一个完整示例（《曹刿论战》开头）：

```text
十年春，⟦地⟧齐⟦/地⟧师伐我。公将战，⟦人⟧曹刿⟦/人⟧请见。其乡人曰：“肉食者鄙，未能远谋。”
```

剥离标签后即得到研究所可用的标点稿：

```text
十年春，齐师伐我。公将战，曹刿请见。其乡人曰：“肉食者鄙，未能远谋。”
```

HTML 报告再把标签渲染为彩色专名线（人名红色下划线、地名蓝色下划线、书名绿色《》）。

---

## 4. 五道核对闸门

### 闸门 1 · 逐字保真（`fidelity`，硬错误）

`protocol.fidelity_check` 用 `difflib.SequenceMatcher` 把**原文**与
**剥离标签后的标点稿**做字符级比对，对每个 opcode 分类：

- `equal`：原字一致，建立「标点稿下标 → 原文下标」映射（供专名区间回填）；
- `insert`：模型多出来的字符**必须全部属于标点白名单**，否则报
  `fidelity-insert-illegal`（模型私自增字）；
- `delete`：原文有、稿中无 → `fidelity-missing`（脱字）；
- `replace`：同区间两边不同 → `fidelity-replace`（改字），并给出
  `原文片段 → 模型片段` 与位置。

任何一条 error 都会使稿件 `accepted=False`。测试覆盖了改字、脱字、
插入实字、纯标点插入四种情形。

### 闸门 2 · 标签语法（`tag-grammar`，硬错误）

正则词法扫描全部 `⟦人|地|书⟧` / `⟦/…⟧` 标签，栈式配对：
未闭合开标签、多余闭标签、开闭类型错配均报 `tag-unbalanced`。

### 闸门 3 · 引号配对（`quote-pairs`，硬错误）

对 `“”`、`‘’`、`（）`、`《》`、`〈〉`、`()``、`[]` 做栈式配对校验：
未闭合（`quote-unclosed`）、多余闭符（`quote-stray-closer`）、
交叉错配（`quote-mismatch`）。嵌套对话（如《廉颇蔺相如列传》
外双 → 内单 → 再双的三层引语）按栈正确处理。

### 闸门 4 · 专名号（`marks`，硬错误）

双向核对：

- **正向（模型标注是否合法）**：每个标签 span 的文字必须在 `gazetteer.json`
  中且类别一致；人/地类内层不得含标点；书类必须带 `《》`。
  违例分别报 `mark-unknown` / `mark-wrong-type` /
  `book-title-missing-brackets` 等。
- **反向（该标的是否都标了）**：核对程序用同一份专名表对**原文独立重扫**
  （贪心最长匹配，长词优先，如「赵惠文王」压过「赵」、「且鞮侯单于」
  压过「单于」），每个命中的专名出现都必须被同类型标签覆盖，
  否则报 `mark-missing` / `mark-type-mismatch-span`。

**语境歧义处理**：单字专名会同形于普通词语，专名表支持 `exclusions`
语境规则（整理人员校订）：

```json
"exclusions": [
  {"word": "书", "after": "愿",  "reason": "「遗赵王书，愿以…」的书是书信义"},
  {"word": "武", "after": "士",  "reason": "「其人勇士」的武是普通名词"},
  {"word": "汉", "before": "天", "reason": "「天汉元年」的天汉是年号"}
]
```

### 闸门 5 · 引文起止（`citations`，警告 / 严格模式硬错误）

本地语料为 `data/corpus/*.jsonl`，每行一条典籍原文：

```json
{"book": "论语", "chapter": "公冶长", "aliases": ["論語"],
 "text": "子曰伯夷叔齐不念旧恶怨是用希"}
```

核对流程：

1. 提取全部成对双引号 span，引号内文字去标点归一化；
2. 取引号前 40 字上下文，若有最近的 `《书名》` 则作为归属
   （支持书名 / 别名，如 `《易》` → `周易` 条目别名 `易`）；
3. **精确连续子串匹配**：命中即返回在原典条目中的 `[source_start, source_end)`
   起止偏移与原文片段 —— 这就是「对得上起止」；
4. 归属明确但精确不命中 → `citation-source-mismatch`（默认 warn，
   `--strict` 升级 error），并给出最相近语料窗口与相似度；
5. 无归属的引号做全局检索：精确命中同样给出处；相似度 ≥ 0.60 但不完全
   一致 → `citation-possible-variant`（异文 / 节引 / 通假，提示人工对勘）；
   否则按史书正文对话处理（info，不误报）。

样例 `boyi`（《史记·伯夷列传》）真实演示了三种情况：

- 「伯夷、叔齐，不念旧恶，怨是用希」→ 与《论语·公冶长》原文
  第 3–14 字**完全一致**；
- 「求仁得仁，又何怨乎」→ 与《论语·述而》「求仁而得仁又何怨」
  相似度 0.88，被标记为**异文疑似**（《史记》引文与传世《论语》
  确实存在「而」「乎」等文字出入），交研究所人工对勘；
- 同段中叙述性对话（如说者曰、太史公曰）正确识别为正文，不做典籍核对。

---

## 5. 桩模型服务与真实模型接入

### HTTP 契约（桩与真实模型共用）

```
GET  /health
  → 200 {"ok": true, "service": "guwen-punct-stub", "model": "guwen-stub/1.0"}

POST /punctuate
  Request  {"text": "<无标点原文>"}            # UTF-8 JSON
  Response 200 {"ok": true, "model": "...", "text": "<带标注稿>"}
  Response 400 {"ok": false, "error": "..."}   # 请求非法
  Response 500 {"ok": false, "error": "..."}   # 模型内部错误
```

### 桩的两层行为（`ancient_punct/stub.py`）

- `StubPunctuationModel` 启动时加载 `data/samples.json` 清单与
  `data/stub_drafts/*.annotated.txt`：对**随仓六段样例**返回预先标定的
  确定性草稿（模拟模型在样例集上的输出，保证全链路可离线、可重复验证）；
- 对任意其他文本，运行 `rule_punctuate`：基于语气词 / 言语标志 /
  句读虚词的规则断句，插入成对引号，并用专名表加标签——结构完整性
  （保真、配对、标注覆盖）由测试保证。

### 接入真实标点模型

核对程序只依赖一个鸭子类型接口：

```python
class PunctuationModel(Protocol):
    def punctuate(self, raw: str) -> str: ...   # 返回第 3 节约定的带标注稿
```

三种接入方式任选：

1. **HTTP 服务替换**：真实模型服务实现同一 `/punctuate` 契约
   （返回同样的标签协议，或在网关侧把模型输出转换为该协议），
   运行 `cli demo --http http://<模型机>:<端口>` 即可；
2. **进程内注入**：在 `pipeline.run_all(..., model=你的模型对象)`
   传入实现 `punctuate` 的对象；
3. **离线批处理**：用真实模型批量产出 `*.annotated.txt`，
   再用 `cli verify -r 原文.txt -a 模型稿.txt` 逐份核对，
   `report.json` 可直接归档。

> 标签协议是核对的锚点。若真实模型使用别的专名标注形式
> （如偏移量 JSON、HTML `<u>`），只需在模型适配层转换为本协议，
> 五道闸门与报告无需改动。

---

## 6. 数据与样例

```
data/
├── samples.json            # 样例清单（id / 标题 / 出处 / 文件 / 说明）
├── gazetteer.json          # 专名表 + 语境排除规则（研究所校订）
├── samples/                # 六段无标点史书原文（UTF-8）
│   ├── hongmen.txt         # 《史记·项羽本纪》鸿门宴（开场）
│   ├── lianpo.txt          # 《史记·廉颇蔺相如列传》完璧归赵·缪贤荐贤
│   ├── caogui.txt          # 《左传·庄公十年》曹刿论战（全段）
│   ├── suwu.txt            # 《汉书·李广苏建传》苏武传（开头节选）
│   ├── boyi.txt            # 《史记·伯夷列传》（含孔子引《论语》）
│   └── baorenan.txt       # 《汉书·司马迁传》报任安书·发愤著书
├── corpus/
│   └── lunyu.jsonl         # 本地典籍语料（引文起止核对用，可继续扩充）
└── stub_drafts/            # 桩模型对六段样例的标定输出（带标签）
    └── *.annotated.txt
```

六段样例覆盖了任务要求的全部难点形态：

- **对话多对**：鸿门宴 3 对、曹刿论战 10 对；
- **三层嵌套引号**：缪贤荐蔺相如（外双 / 内单 / 再双）；
- **生僻专名**：且鞮侯单于、昆邪王、浞野侯、阏氏、缑王、长水、
  肉袒伏斧质等；
- **书名密集**：报任安书一段 9 种书名；
- **引文核对**：伯夷列传含与《论语》精确一致的引文和真实异文；
- **语境歧义**：「遗赵王**书**」（书信）、「其**武**勇士」、「**天**汉」年号。

扩充数据的方法：把新原文放入 `data/samples/`，在 `samples.json` 登记，
在 `gazetteer.json` 增补专名（必要时加 `exclusions`），把典籍原文按
JSONL 放入 `data/corpus/`；桩标定稿可先由规则器生成再人工校订，
`python3 -m ancient_punct.cli check-data` 会立即验证全部稿件是否通过闸门。

---

## 7. 测试

```bash
./run_tests.sh
# 或 python3 -m unittest discover -s tests -v
```

70 个测试分六个文件：

| 测试文件 | 覆盖 |
|---|---|
| `tests/test_protocol.py` | 标签解析、归一化、保真 opcode 分类、引号配对 / 嵌套提取 |
| `tests/test_gazetteer.py` | 最长匹配、长词优先、三类语境排除、生僻名号 |
| `tests/test_corpus.py` | 精确偏移、书名别名、归属失配、异文模糊、对话低分 |
| `tests/test_verify.py` | 五道闸门正反用例、strict 升级、空专名表 |
| `tests/test_pipeline_e2e.py` | 六样例全链路 accepted、计数一致性、boyi 引文、8 变异全拦截、规则桩短对话与六长段不变量回归 |
| `tests/test_http_cli.py` | 临时端口 HTTP 服务 / 客户端、400、连接失败、CLI 各子命令与退出码 |

`ancient_punct/mutations.py` 的 8 个对抗用例（改字、脱字、私增字、
引号不闭合、专名错类、专名漏标、标签残缺、引文对不上）同时被
`demo` 与测试执行，确保每道闸门都有能力拦截对应错误。

---

## 8. 设计取舍与边界

- **核对严格性优先于召回**：任何字符级偏差都是硬错误，因为古籍整理中
  「模型改字」是不可接受的事故；标点位置 / 断句质量不做自动评分
  （那需要人工评阅或参考标点稿），本系统负责守住**不改字、标记对、
  引文末合、引号闭**这四条可机器判定的底线。
- **专名表是可校订的权威数据**：机器核对能发现「模型标了表外专名」
  和「表内专名未标」，但专名表本身的完备性由研究所维护；
  `exclusions` 显式记录歧义裁决，避免单字专名误判。
- **引文核对是「连续原文匹配」**：要求引文文字与所引典籍某条文本
  连续一致（可定位起止偏移）；对异文 / 节引 / 通假给出相似度线索
  并转人工，不做自动改写或「纠错」。
- **规则桩是桩不是模型**：其通用断句器只保证结构不变量，
  样例上的高质量输出来自确定性标定稿；真实模型接入后，
  本核对系统即成为模型输出的独立验收层。
- 全程不发起任何网络请求；HTTP 服务默认绑定 `127.0.0.1`，
  仅供本机 / 机房内网调用。

## 9. 模块索引

```
ancient_punct/
├── __init__.py
├── protocol.py    # 标注语法、解析、逐字比对、引号配对
├── gazetteer.py   # 专名表 + 最长匹配 + 语境排除
├── corpus.py      # 典籍 JSONL 语料 + 引文匹配 / 模糊提示
├── verify.py      # 五道闸门与 VerificationReport
├── stub.py        # 桩模型（标定稿 + 规则器）、HTTP 服务、ModelClient
├── mutations.py   # 对抗性变异演示
├── pipeline.py    # 样例装载与编排
├── report.py      # 终端 / HTML 报告
└── cli.py         # 命令行入口
```
