# 原理知识 MCP 知识库 —— 设计

日期：2026-12-01
分支：`feat/knowledge-mcp`
状态：待批准

---

## 1. 意图与为什么

LabPilot 的 agent 会操作 PDH 锁定系统，但它对「为什么这么做」的了解目前只有两处：
`skills/pdh-locking/SKILL.md` 里每个操作后面跟着的一两句「为什么」，以及模型自己的训练知识。
前者是操作注释，后者不可靠（记不清具体公式、记不清某篇论文怎么说的）。

用户问「为什么锁不上」「这个调制频率为什么有上限」「PI 系数应该怎么设」的时候，
agent 只能拿训练知识硬答 —— 这正是最容易出错的地方。

**Karpathy LLM Wiki** 的思路正好对症：原始资料（论文、源码）放在不可变的 `raw/` 里，
LLM 在**摄取时**把它们蒸馏成互链的 wiki 页，之后所有回答都从 wiki 里取，
知识随时间累积而不是每次从零重建。

把它做成 MCP server，有三个理由：

1. **两个 agent 共用同一份知识库** —— LabPilot 自己的 agent（运行时查原理）
   和 Claude Code（维护知识库、往 raw/ 投论文、跟 agent 一起改）。
2. **可以独立启动，不依赖 LabPilot** —— 跟 linien 一样的定位：一个独立的东西，
   谁需要就接谁。它的代码不 import LabPilot 的任何模块。
3. **不限于 PDH** —— PDH 只是第一个领域。以后相噪分析、别的实验方向，
   加一个目录就行，服务本身不用改。

---

## 2. 目标 / 非目标 / 反目标

### 目标

1. 一个**通用**的知识库 MCP server（stdio），跟领域无关。
2. 一个知识库目录结构，支持**多个领域**并列（PDH 是第一个）。
3. LabPilot 的 agent 通过 MCP 客户端接上，能在对话里查原理。
4. Claude Code 通过 `.mcp.json` 接上同一份知识库。
5. 多写者安全：agent 和 Claude Code 同时改同一页不会静默互相覆盖。
6. 原始素材不可变：`raw/` 里的东西只能创建，不能覆盖、不能删除。
7. server 自包含：**不 import LabPilot 任何模块**，能单独启动，指向任意 root。
8. 能把本地 PDF（论文、手册）提取成**带页锚**的 `raw/` 素材 —— 吸收 nashsu 的
   PDF 逻辑（§4.10），但丢掉它的图片管线和缓存层。

### 非目标（明确不做）

- **不做向量检索 / embedding**。几十页规模，全文子串匹配足够。
- **不做知识库管理页面（前端）**。这一阶段只做后端：MCP server + 客户端 + 闸门放行。
  管理页面留到后面 —— 但它要用的东西现在就定好（§4.11）：页面读的是同一份
  `knowledge/` 目录，写仍然走 MCP 工具，不给页面另开一条写通道。
- **不做自动 lint 修复**。lint 只报告，不动文件。
- **不把 skill 的操作内容搬进 wiki**。二者分工见 §4.8。
- **不改 `.gitignore`**。schema 文件改名躲开它（§4.1）。
- **不引入桌面应用 / Electron / Tauri / Node 构建链**。
  `nashsu/llm_wiki` 那套的实现层是 Rust 桌面应用，Node 的 MCP server 只是个代理，
  桌面应用不跑就什么也干不了 —— 与「MCP 单独启动、不依赖 LabPilot」相悖。

### 反目标（做成了也算失败）

- **wiki 变成 skill 的第二份副本**。wiki 只讲原理，不讲端点契约。
- **agent 在没有引用的情况下断言原理**。wiki 页里的承重数字（公式系数、频率上限、
  带宽数值）必须能在 `raw/` 里逐字找到出处。
- **agent 的错误写入逃出知识库**。所有写操作的约束由 MCP server 自己保证，
  不依赖 agent 自觉、不依赖判官。

---

## 3. 约束

| 约束 | 来源 | 影响 |
|---|---|---|
| agent 的 `write_file`/`edit_file` 只能写 `tmp/` 和 `data/` | authz L1 规则 | 知识库不能靠现有写文件工具维护，得走 MCP 工具 |
| `knowledge/` 在仓库里属于受保护区（`paths.classify_target` → `repo_readonly`） | `src/agent/paths.py` | bash 改 `knowledge/` 会被 L1 拒 —— 正常，知识库只经 MCP 写 |
| agent 主循环全同步（`tool.invoke()`） | `src/agent/graph_thinking.py:602` | MCP 客户端必须同步；stdio 传输天然适配 |
| 工具全部套在 `wrap_tools_with_gate` 后面 | `src/agent/authz/` | 新工具要显式进白名单，否则被 L2 判官/人工裁决拦住 |
| 判官是 LLM，参数即数据 | `judge_prompt.py` | 知识库写工具不该进判官 —— 判官看不到上下文，只会一律 escalate |
| `mcp` SDK 2.3.0 已装（**但只是 litellm 的传递依赖**） | `uv.lock:2104` | 要在 `pyproject.toml`/`requirements.txt` 显式声明（§7 Q10） |
| `mcp` 2.x 里 FastMCP 已改名 `MCPServer` | `.venv` | server 用 `mcp.server.mcpserver.MCPServer` |
| `mcp` 2.3.0 **没有** `mask_error_details` 开关 | 核实过 | 错误处理改成「自己 catch → 抛 `ToolError`」 |
| 协议有「年代」之分 | `mcp_types/version.py` | 客户端首个请求必须是**裸 `initialize`**（不带 `_meta` 信封），`protocolVersion` 送 `2025-11-25` |
| 顶层不能有 `mcp/` 目录 | Python 包名遮蔽 | 会遮蔽已装的 `mcp` SDK |
| Windows 上 `select` 不能用于管道 | 平台 | 客户端读子进程 stdout 必须用线程 + queue |
| 仓库里**一个 PDF 库都没装**（`pypdf`/`pymupdf`/`pdfplumber` 都没有） | 实测 | PDF 提取要新增 `pypdfium2` 依赖，**装包需用户明确授权**（§4.10） |
| `pypdfium2` 有预编译 wheel（`uv pip install --dry-run` → `5.15.2`） | 实测 | 不需要 C++ 工具链，符合本仓库的 wheel 优先策略 |
| `storage.py` 不许 import `mcp` | §4.11 | 写约束只能有一份实现，页面侧 HTTP 层才能直接复用 |

---

## 4. 总体架构

```
knowledge/                        ← 知识库根目录（git 跟踪）
├── pdh/                          ← 领域 1
│   ├── SCHEMA.md                 ← 该领域的写作规约（schema 层）
│   ├── raw/                      ← 不可变原始素材，只创建不覆盖
│   │   └── <slug>.md
│   └── wiki/
│       ├── index.md              ← 自动生成：一行一页
│       ├── log.md                ← append-only 操作日志
│       └── pages/
│           └── <slug>.md         ← 蒸馏后的知识页
└── phase-noise/                  ← 领域 2（以后加，结构完全一样）
    └── …

┌────────────────────────────────────────────────────────────────┐
│  knowledge_server/            ← 独立包，不 import LabPilot 任何东西 │
│    ├── server.py      MCPServer 组装 + 6 个工具                  │
│    ├── storage.py     路径沙箱、原子写、etag CAS、自动 index/log  │
│    ├── pdf_extract.py  PDF 文本提取（pypdfium2）→ 页锚 markdown    │
│    └── errors.py      WikiError → ToolError                      │
│    启动：python -m knowledge_server.server --root knowledge     │
└────────────────────────────────────────────────────────────────┘
        ▲ stdio (JSON-RPC, 行分隔)                    ▲ stdio
        │                                             │
┌───────┴────────────────────┐          ┌────────────┴──────────────┐
│ src/agent/mcp_client.py     │          │ Claude Code (.mcp.json)   │
│  同步 stdio 客户端 + 工具包装 │          │ 同一个 server，同一份知识库 │
│  （LabPilot 内部，唯一依赖方）│          └───────────────────────────┘
└────────────┬───────────────┘
             │
      ┌──────┴──────┐
      │ LabPilot agent│
      └─────────────┘
```

### 4.1 知识库布局

```
knowledge/
└── <domain>/                  ← 一个领域一个目录
    ├── SCHEMA.md               ← schema 层：页面类型、语言、frontmatter、
    │                             链接约定、引用格式、什么算「承重数字」
    ├── raw/                    ← 不可变原始素材（论文文本、源码摘录）
    │   └── <slug>.md
    └── wiki/
        ├── index.md            ← 自动生成
        ├── log.md              ← append-only
        └── pages/
            └── <slug>.md
```

**为什么 schema 文件叫 `SCHEMA.md` 而不是 `CLAUDE.md`**：
`.gitignore:32` 有一条裸的 `CLAUDE.md`，匹配**任意层级**同名文件 ——
`knowledge/pdh/CLAUDE.md` 会进不了版本库（已用 `git check-ignore` 验过）。
改仓库级 gitignore 策略不合适（根 `CLAUDE.md` 被忽略是 Claude Code 的有意安排），
所以改名。**不改 `.gitignore`。**

**为什么库内不分子目录**：`wiki/pages/<slug>.md` 平铺，分类靠 frontmatter 的
`topic` / `type` / `tags` 字段。分目录会引出「slug 到底带不带 topic」这种
每个工具签名都要跟着定的歧义（builder-check Q2）；平铺之后 slug 就是文件名，
一个字符串说清楚，检索和引用都简单。

**命名一律 ASCII kebab-case**（目录名、slug、文件名），中文只出现在页面正文里。
理由：路径要进工具参数、进 git 路径、Windows 下还要面对编码坑；
ASCII 路径 + 中文正文，检索时用中文关键词照样命中（子串匹配对 CJK 安全）。

`<domain>` 取值：先有 `pdh`；以后加 `phase-noise`、`power-stabilization` 等。

### 4.2 MCP server

位置：**仓库顶层 `knowledge_server/`**（不是 `src/` 下）——
它不 import LabPilot 的任何模块，是一个可以整体拷走、指向任意 root 的独立件。

```
knowledge_server/
├── __init__.py
├── server.py        # MCPServer 组装 + 6 个工具（薄适配层）
├── storage.py       # 存储层：路径沙箱、原子写、etag CAS、自动 index/log
├── pdf_extract.py    # PDF 文本提取（pypdfium2），产出页锚 markdown
└── errors.py        # WikiError → ToolError
```

**启动**：`python -m knowledge_server.server --root knowledge`
（`--root` 可重复给多个根目录，每个根下的一级子目录是一个领域）。

技术选型（对着上游 `flsteven87/llm-wiki-mcp` 抄机制，不抄代码）：

- **框架**：`mcp.server.mcpserver.MCPServer`，`transport="stdio"`。
  已装，不新增包（但要显式声明依赖，§7 Q10）。
- **独立性**：只用 `mcp` SDK + 标准库（+ 可选的 `pypdfium2`，见 §4.10）。
  **不 import `src.agent.*`**。这样它跟 linien 一样是「独立启动的什么东西」，谁接谁用。
- **分层**：`storage.py` **不 import `mcp`**，全部写约束（路径沙箱、slug 校验、
  etag CAS、raw 只写一次、index 重建、log 追加）住在这一层；
  `server.py` 只做「MCP 工具 → storage 函数」的薄适配 + 错误翻译。
  这样 §4.11 的管理页面以后可以直接复用 `storage.py`，不必重写一遍约束。
- **工具注解**：每个工具显式声明 `ToolAnnotations`
  （`readOnlyHint` / `destructiveHint` / `idempotentHint` / `openWorldHint`）。
  MCP 规范里未声明的工具按最危险分类处理，客户端会据此决定要不要弹确认。
- **错误语义**：可恢复错误（etag 冲突、路径逃逸、slug 非法、raw 重名）
  自己 catch → 抛 `ToolError` 并带明确信息，让 agent 知道「换个写法重试」。
  意外异常不捕获细节（SDK 默认会掩盖成通用错误，traceback 留在服务端日志）。
- **写入原子性**：临时文件 + `fsync` + `rename`。
- **etag 乐观并发**：`sha256(文件字节)[:16]`，**纯内容，不含 mtime**。
  改已有页必须带上读到的 etag；对不上就报冲突，让 agent 重读再合并。

> **为什么 etag 不含 mtime_ns**：上游 `flsteven87` 的 etag 是
> `sha256[:16] + "-" + mtime_ns`。但 `mtime` 会被 `git checkout`、复制、
> 同步工具、杀软重写改变 —— 内容没变而 etag 变了，会**误报冲突**。
> 纯内容 etag 更准：内容变了 sha256 就变了；内容没变，覆盖也无损。

> **已知的弱 CAS**：这是「先比对 etag、再写文件」，不是跨进程原子的。
> 两个写者**同时**通过比对时，后写的会覆盖先写的。加真原子要引入跨进程文件锁
> 抽象和崩溃释放处理（Windows 上锁随进程退出释放，比 POSIX 简单，但仍是额外一层）。
> 判断：同一页被两个 agent 同时改的概率很低，而串行情况下的冲突能被检出（99% 的场景）。
> 写进文档的已知局限，不假装它是原子的。

### 4.3 工具清单

| 工具 | 参数 | 返回 | 说明 |
|---|---|---|---|
| `wiki_search` | `domain: str = ""`, `query: str`, `limit: int = 10` | `{domain, hits: [{slug, title, topic, score, snippets}]}` | 全文检索该领域的 `wiki/pages/`。**query 传空串 = 列出全部页**（这样不用另设 inventory 工具）。大小写不敏感子串匹配，命中标题加权 |
| `wiki_read` | `domain: str = ""`, `slug: str` | `{domain, slug, title, topic, type, body, frontmatter, etag, links_out, links_in}` | 读一页全文。etag 用于后续写入 |
| `wiki_write_page` | `domain: str = ""`, `slug: str`, `body: str`, `etag: str \| None = None`, `allow_overwrite: bool = False` | `{domain, slug, etag}` | 创建或更新一页。**改已有页**：带对 `etag` → 写；带错 etag → 冲突；两个都不给 → 拒绝；显式 `allow_overwrite=True` → 强制覆盖（并在 log 里留一条「强制覆盖」） |
| `wiki_ingest_raw` | `domain: str = ""`, `slug: str`, `content: str`, `source: str \| None = None`, `published: str \| None = None` | `{domain, path}` | 把一份原始素材写进 `raw/`。**只允许创建**：同名文件已存在 → 报错。raw 不可变 |
| `wiki_ingest_pdf` | `domain: str = ""`, `slug: str`, `path: str`, `title: str \| None = None`, `published: str \| None = None` | `{domain, path, pages, sha256}` | 读本地 PDF，提取文本，落成带**页锚**的 `raw/<slug>.md`。**只允许创建**。见 §4.10 |
| `wiki_log_append` | `domain: str = ""`, `operation: str`, `title: str`, `extra_lines: list[str] \| None = None` | `{domain, entry}` | 往 `wiki/log.md` 追加一条**语义**记录（这次会话查了什么、发现了什么矛盾） |

`domain` 省略时的规则：**只有一个领域就用它；有多个领域而没指定 → 报错并列出可选项**。

**`wiki_ingest_raw` 的 frontmatter 归谁写**：`content` 是**正文**（不含 frontmatter），
server 统一生成 frontmatter 块：

```
---
title: {slug}
source: {source 或空串}
published: {published 或空串}
ingested_at: {YYYY-MM-DD}
---

{content 原文}
```

例外（一条规则，不是两套逻辑）：`content` **本来就以 `---` 开头**（模型自带了
frontmatter）→ server **原样存 content，不生成 frontmatter**，此时 `source` /
`published` 两个参数被忽略。

**为什么 raw 的 frontmatter 由 server 生成，而 wiki 页的由模型给**：
raw 是「不可变素材的收据」—— 来源、日期、落盘时间由 server 记账才准
（模型编的 `ingested_at` 没用）。wiki 页是「模型的成品」，其 frontmatter 承载
`topic` / `type` / `tags` / `sources` / `raw` 链接这些**内容语义**，模型直接给，
server 不生成也不校验（§4.4）。

**为什么没有 `wiki_inventory`**：上游有，但它返回整张图；页数少，
`wiki_search("")` 一次就能列出全部页 + 摘要，少一个工具就少一次 LLM 选错的可能。

**为什么没有「修改片段」**：整页覆盖 + etag 校验比片段替换更难用错。
典型流程是：读 → 合并 → 带 etag 整页写回。

### 4.4 `body` 是什么、frontmatter 谁生成

**`body` = 完整 markdown 文件内容（含 frontmatter 块），server 原样存**。
server 只解析 frontmatter（为了返回 `title`/`topic`/`links`），**不生成、不校验**。

照抄上游的做法（`llm-wiki-mcp` 的 `wiki_write_page` 描述里明说
"Stored verbatim — the server does NOT validate frontmatter shape, page type, or category"）。
「必填哪些字段」是**schema 层的事**，写在每个领域的 `SCHEMA.md` 里，由模型自觉遵守，
server 不越权替它定标准。

`title` 从 frontmatter 取；frontmatter 里没有 `title` → 退回用 slug 当标题，
不硬失败。

**保留名**：`index`、`log` 不能作为 slug —— 这两个文件由 server 维护，
模型不许直接改（否则能绕过 index 自动重建和 log 追加）。

**为什么 `allow_overwrite` 这个显式开关**：纯 etag CAS 对 LLM 来说反而难用 ——
agent 得记得先读一遍拿到 etag，忘了就写不进去。`nashsu/llm_wiki` 的做法是
`allow_overwrite`（默认 false，要覆盖必须显式说 true）。两种机制叠加：
带对 etag → 正常写；两个都不给 → 拒绝；显式 `allow_overwrite=True` → 强制覆盖并留痕。
**意图要显式，冲突要能检出** —— 两个都要。

### 4.5 index.md 和 log.md 由谁维护

**两个都由 server 维护，模型不碰。**

- **`index.md`**：`wiki_write_page` 成功后，server **重新扫描整个 `pages/` 目录重建**
  index（一行一页：slug + title + updated）。
  用「全量重建」而不是「增量改」，是因为增量改在并发下会互相覆盖条目；
  全量重建虽然可能被并发写覆盖，但**下一次写就会把它重建回来** —— 最终一致，且没有额外的锁。
- **`log.md`**：`wiki_write_page` / `wiki_ingest_raw` / `wiki_ingest_pdf` 成功后，
  server **自动追加**一条记录。
  追加用 `O_APPEND` 单次 `write()`（Windows/POSIX 上小写入都不交错字节）。
  `wiki_log_append` 工具保留给模型记语义事件（查了什么、发现了什么矛盾）——
  工具记录和自动记录在同一个文件里，用不同的 `operation` 名区分。

> **为什么不靠 authz 审计台账**：现有 `audit.log_verdict` 只记 tool 名和 decision，
> **不记 tool_input**（`src/agent/authz/audit.py:51`），查不到「写的是哪一页」；
> 而且 `.labpilot/` 是 gitignore 的，用户看不见。`wiki/log.md` 是 git 跟踪的、
> 每次写都自动落一行 —— 这才满足「用户可见的留痕」。
> 顺带：知识库写工具**不进判官也不进规则层**（§4.6），本来就不会经过 authz 审计。

### 4.6 authz：进白名单，不进判官

**决定（用户拍板）：知识库工具放进 L0 白名单，确定性放行，不进判官、不转人工。**

改法（`src/agent/authz/rules.py`）：

```
MCP_KNOWLEDGE_TOOLS = frozenset({"wiki_search", "wiki_read",
                                  "wiki_write_page", "wiki_ingest_raw",
                                  "wiki_ingest_pdf", "wiki_log_append"})
```

- `is_l0_whitelisted()` 加一条分支 → `(True, "mcp_knowledge_tool")`。
- 规则名加进 `MANUAL_EXEMPT_RULES` → **手动模式下也放行**。
- L1 命中优先于 L0，但这几个工具名不在 `FIXED_PATH_WRITE_TOOLS` 里，
  也不是 `bash` → L1 不会命中。
- 结果：`authorize()` 在 L0 就返回 allow，**判官根本不会被调用**。
  两条执行路径（REPL 的 `graph_thinking.authorize_node`、
  server 模式的 `wrap_tools_with_gate`）都走同一个 `authorize()`，一处改动两边生效。

**关于手动模式**：`manual` 的原意是「命令与写操作由用户裁决」。
把知识库写工具也放进去，等于该模式下看不到知识库的每一次写入。
判断：知识库写操作不碰实验数据、不碰仪器、不碰仓库源码，
它的约束是**结构性的**（path 沙箱 + slug 校验 + etag CAS + raw 只写一次），
不是靠人盯着的。而且用户明确要求「agent 错误的写入和操作通过 mcp 自身来约束」。
→ 加进 `MANUAL_EXEMPT_RULES`。这一条如果用户觉得不妥，改回来只是一行。

**约束由 MCP 自身保证**（server 侧，不依赖 agent 自觉、不依赖判官）：

| 约束 | 实现 |
|---|---|
| 写不进知识库以外 | slug 正则 + `resolve_under_root`（解符号链接后仍在 root 内）→ 拒绝 `../`、绝对路径、符号链接逃逸。路径校验的写法抄 `nashsu/llm_wiki` 的 `wikiWritePathArg`：只认正斜杠、拒绝 `..` 和点开头的段、字节数上限 |
| 不能改 index / log | 保留名拒绝 |
| 不能覆盖原始素材 | `wiki_ingest_raw` / `wiki_ingest_pdf` 同名即报错；`raw/` 没有覆盖接口 |
| 不能静默覆盖已有页 | etag CAS：不带 etag 改已存在的页 → 冲突 |
| 不能写出畸形文件 | slug 格式校验（`^[a-z0-9]+(-[a-z0-9]+)*$`，2–64 字符） |
| 不能把内容写到别的领域 | domain 参数必须命中已存在的领域目录 |

### 4.7 客户端（LabPilot 侧）

新文件 `src/agent/mcp_client.py`，一个**同步 stdio JSON-RPC 客户端**：

- **工具名和参数 schema 在客户端侧硬编码**（不从 `tools/list` 动态注册）。
  理由：`src/agent/tools.py` 被 REPL、server 模式、记忆子 agent、判官 prompt
  以及全部测试文件 import —— import 期起子进程会破测试隔离。
  第一次调用时才握手，`tools/list` 作为运行时自检（不匹配就在返回串里提醒）。
- 懒启动子进程：`[sys.executable, "-m", "knowledge_server.server", "--root", <绝对路径>]`
  + `cwd=WORKDIR`（`src` 没被安装为包，`python -m` 要在仓库根跑）。
- 握手：`initialize`（**裸的，不带 `_meta` 信封**，`protocolVersion` 送 `2025-11-25`）
  → `notifications/initialized` → `tools/list`。
- 调用：写一行 JSON-RPC 请求 → 从 stdout 读一行响应。
  跳过没有 `id` 的消息（服务端通知）。
- **Windows 注意**：`select()` 不能用于管道。必须起一个 daemon 线程专门读 stdout，
  行进 `queue.Queue`；调用侧 `queue.get(timeout=...)`。

**为什么手写客户端而不用 `mcp` SDK 的 client**：
SDK 的 client 是 async 的，LabPilot 的 agent 主循环是全同步的
（`graph_thinking.py:460` 的 `llm_with_tools.invoke` 和 `:602` 的 `tool.invoke`）。
接 async 客户端要么把整条 agent 链改成 async（动得多），
要么在另一个线程里跑 event loop 再桥接回来（多一层 anyio 任务组，容易出怪问题）。
stdio 的 JSON-RPC 本来就是「写一行读一行」，同步客户端反而最直白 —— 约 150 行。

**进程状态机**：`未启动 → 握手中 → 就绪 → 死亡`。

- 单次调用超时 **30 秒**（与判官超时一致，不至于把整个 agent 轮次拖死）。
- **按工具覆盖超时**：PDF 提取是 192 页 16 MB 的活，30 秒不够。
  `wiki_ingest_pdf` 用 **600 秒**，其余工具 30 秒。
- 超时 / server 崩了 → **本次调用**返回可读错误串；
  **下次调用自动重启子进程**（懒重建），一个会话里不会因为一次崩溃就永久失联。
- `atexit` 注册清理：`terminate()` → 3 秒后还没死就 `kill()`。
  Windows 上不留孤儿进程（仓库里已经因为孤儿进程踩过坑，见 `tools.py:886`）。

**结果解析（MCP SDK 2.3.0 实测）**：

- 工具函数返回 `dict` 时，**`structured_content` 是 `None`**；
  整个 dict 被 JSON 序列化进**一个 TextContent 块**。
  → 客户端必须 `json.loads(result["content"][0]["text"])` 才能拿到字段。
- 工具函数抛 `ToolError` → 客户端收到
  `{"content":[{"text":"Error executing tool <name>: <你的消息>","type":"text"}],"isError":true}`
  —— **消息原文保留**。
- 抛别的异常 → 客户端只收到 `"Error executing tool <name>"`，细节被 SDK 掩盖，
  traceback 只进服务端 stderr。**所以 server 侧每个可预期失败都要自己 catch
  → 抛 `ToolError`**，否则 agent 只会看到一句没信息的话。
- 工具崩溃**不会**让 server 进程退出（实测：崩一次之后下一次调用照常成功）。
  所以「自动重启」只需要处理**进程死亡**，不用管工具异常。

**失败语义**：server 起不来 / 超时 / 协议错 / 工具返回 `isError:true`
→ 工具返回一句可读的中文错误，**统一以 `Error: ` 开头**
（`tools.py:737` 的 `is_failure_result` 只看开头前缀；MCP 原生的
`"Error executing tool ..."` **不以 `Error:` 开头**，认不出来，必须由客户端改写）。
不抛异常（跟现有 `bash` / `read_file` 工具的风格一致）。
知识库挂了不该让整个实验台挂掉 —— agent 会如实告诉用户「知识库不可用」。

### 4.8 消费方：Claude Code

仓库根目录 `.mcp.json`：

```json
{
  "mcpServers": {
    "knowledge": {
      "command": "${CLAUDE_PROJECT_DIR}/.venv/Scripts/python.exe",
      "args": ["-m", "knowledge_server.server", "--root", "knowledge"]
    }
  }
}
```

`--root` 传相对路径时，server 以**进程工作目录**为基准解析；
Claude Code 启动 MCP server 时工作目录是项目根，行为一致。
（server 内部会把 root 解析成绝对路径再落盘，避免歧义。）

### 4.9 与 `skills/pdh-locking/SKILL.md` 的分工

| | skill | wiki |
|---|---|---|
| 权威范围 | **操作**：端点、字段、失败语义、工作流 | **原理**：物理机制、公式、文献依据 |
| 例子 | 「`/lock/manual` 返回 200 但 `status` 可能是 `error`」 | 「为什么 PDH 要用相位调制而不是强度调制」 |
| 变化频率 | 跟着 linien-gui 的代码变 | 跟着论文和实验认知变 |

- **冲突时的仲裁**：操作契约以 skill 为准（它对着真实服务核过）；
  物理规律以 wiki 为准。wiki 不得改写端点契约，skill 不得改写物理结论。
- **不迁移**：skill 里现有的「为什么」注释**保留原样**，不抽进 wiki
  （这是此前明确决定过的）。wiki 从论文和源码独立长出来。
- **skill 里的指针这一条放到第二阶段**：
  第一阶段结束时库里是空的 —— 现在就把 agent 指向一个空库，
  只会让它更频繁地说「知识库里没有」。等有了第一批页面再加。

### 4.10 PDF 摄入（吸收 nashsu 的 PDF 逻辑）

用户明确要求吸收 `nashsu/llm_wiki` 处理 PDF 的逻辑。它的做法（Rust）：
`pdfium-render` 的 FFI → `extract_pdf_markdown()` 逐页抽文本，
输出 `## Page N` 标题 + 页内文本 + 内嵌图片引用；
提取结果缓存在 `raw/sources/.cache/<name>.pdf.txt`；
搜索读缓存不读二进制；二进制扩展名走提取、文本扩展名直接读。

**吸收什么、丢掉什么**：

| nashsu 的做法 | 我们的取舍 | 理由 |
|---|---|---|
| `## Page N` 页锚 markdown | **吸收** | 页锚让「这个数字在哪一页」可查，承重数字能指到具体页 —— grounding invariant 的升级版 |
| 二进制 vs 文本分流 | **吸收**（但分流点在工具层） | `wiki_ingest_raw` 收文本，`wiki_ingest_pdf` 收 PDF；其他二进制格式（docx 等）直接报错，不猜 |
| 提取结果缓存 `.cache/*.txt` | **丢掉** | nashsu 缓存是因为它的 `raw/` 存**原始二进制**，搜索每次要重解析。我们的 `raw/<slug>.md` **直接存提取后的文本** —— raw 文件本身就是缓存，检索永远读 md，不需要第二份缓存，也不需要往 gitignore 里加例外 |
| 图片提取 + `![](url)` 内嵌 | **丢掉** | v1 没有多模态；图片引用指向不了任何地方。整页扫描图在文本里留 `[此页无可提取文本]` 标记 |
| pdfium 全局 `OnceLock` + `Mutex`（pdfium 非线程安全） | **吸收（等价物）** | `pypdfium2` 的 `PdfDocument` 同样不是线程安全的 → `pdf_extract.py` 里一把模块级 `threading.Lock` 把提取串行化 |
| `spawn_blocking`（提取要 10 s+，不能卡住 UI） | **吸收（等价物）** | MCP SDK 的同步工具函数本来就在 `anyio.to_thread.run_sync` 的工作线程上跑（`mcp/server/mcpserver/tools/base.py:164`），不阻塞事件循环；**真正的瓶颈是客户端 30 秒超时** → 按工具覆盖成 600 秒（§4.7） |

**选型**：`pypdfium2`（Python 侧的 pdfium，**与 nashsu 的 `pdfium-render` 同一个引擎**）。
- 预编译 wheel，**不需要 C++ 工具链**（`uv pip install --dry-run pypdfium2` 解析到 `pypdfium2==5.15.2`），符合本仓库「wheel 优先」的依赖策略。
- 引擎和 nashsu 一致 → 提取行为可对照；CJK 文本提取质量好。
- 备选 `pypdf` 是纯 Python，文本提取质量更差，且本仓库**当前一个 PDF 库都没装**。
- **装包需要用户明确授权**（先前一次自动安装被权限分类器拦下：
  *"installs an agent-chosen external package; explicit user authorization of the pypdfium2/PyPI source is required."*）。
  → 计划里把「装 `pypdfium2`」列为一个需要用户点头的显式步骤。

**落盘格式**（`raw/<slug>.md`）：

```
---
title: 超稳激光系统稳频环路研究
source: C:\Users\uestc\Downloads\超稳激光系统稳频环路研究_冀文超.pdf
source_sha256: <PDF 字节的 sha256>
source_bytes: 16636638
pages: 192
extracted_by: pypdfium2 <version>
extracted_at: 2026-12-01
---

## Page 1

<提取的文本>

## Page 2

<提取的文本>
```

- **页锚用 `## Page N`**（1 起），页内文本原样保留 —— 不重排、不改写、
  不「清洗格式噪声」。Karpathy 的 source fidelity 要求「数字逐字可查」，
  页锚把「可查」精确到页。
- 某页提取不到文本（扫描图）→ 该页正文写一行 `[此页无可提取文本]`，
  **不留空白页**（否则模型会以为这页没内容而跳过引用）。
- 原始 PDF **不进仓库**：只记路径 + sha256 + 字节数做凭据。16 MB 二进制
  不该进 git；`raw/` 里存的是可 grep 的文本。

**约束（server 侧）**：

- `path` 必须是存在的文件、后缀 `.pdf`（大小写不敏感）、大小 ≤ 200 MB。
- **只允许创建**：`raw/<slug>.md` 已存在 → 报错（raw 不可变，§4.6）。
- 提取失败（加密且密码错、损坏）→ `ToolError` 带明确原因，agent 知道换个路子。
- 目标 PDF **加密但用户口令为空**是常态（`/V 4 /R 4`，`EncryptMetadata true`）
  → 用空口令打开；真要口令才报错。
- 落盘仍走 §4.6 的全部写约束：slug 校验、路径沙箱、原子写。

**为什么不做成「agent 自己用 Read 工具读 PDF 再写 raw」**：
Read 工具一次把整篇塞进上下文，192 页会把 agent 的窗口吃光，
而且模型转述时必然改写数字 —— 违反 source fidelity。
提取必须是**机器做的确定性步骤**：文本进 raw，模型只在 raw 上做蒸馏。

### 4.11 知识库管理页面（页面后置，后端先留缝）

用户要「知识库也能有一个简单的页面管理知识体系」，但明确说**前端后面再说，
先完成后端**。所以这一阶段**不做页面**，只把页面将来要用的东西定死 ——
不这么定，页面接上来时就得回头改 server 和存储层。

**页面将来要干什么**（决定了后端必须留什么缝）：

1. 看有哪些领域、每个领域有哪些页（列表 + 摘要）→ `wiki_search(domain, "", limit=…)`
2. 看一页全文、frontmatter、反链（页面与页面之间谁引用谁）→ `wiki_read`
3. 改一页 / 新建一页 → `wiki_write_page`
4. 看 raw 素材清单、灌一份新素材 → `wiki_ingest_raw` / `wiki_ingest_pdf`
5. 看操作历史 → `wiki/log.md`

**后端现在必须保证的三件事**（本阶段的硬约束）：

1. **写约束只有一份实现，且在 `storage.py` 里**。
   `storage.py` **不 import `mcp`**（§4.2）—— 将来页面那侧的 HTTP 适配层
   可以 `from knowledge_server.storage import ...` 直接复用同一套
   路径沙箱 / slug 校验 / etag CAS / raw 只写一次 / index 重建 / log 追加，
   **而不是重写一遍**。规则改一处，两边同时改。
   → 验收：`python -c "import knowledge_server.storage"` 在**没装 mcp 的环境**里
   也得能跑通（用 AST 断言 storage.py 不 import mcp 更直接）。
2. **文件格式是对外契约，不是内部实现**。
   `raw/<slug>.md` / `wiki/pages/<slug>.md` / `wiki/index.md` / `wiki/log.md`
   的路径和 frontmatter 字段名现在就固定（§4.1 / §4.4），
   页面直接渲染这些文件，不经过 server 加工。
3. **server 不持有状态**。所有状态都在 `knowledge/` 目录里。
   页面侧读目录、server 侧读目录，看到的是同一份事实。

**页面将来怎么接**（决定，不在本次范围）：

- 页面住在 LabPilot 的前端（`frontend/`，Vite/React），
  数据面走 LabPilot 自己的 FastAPI（`src/agent/websocket_server.py` 的
  NotificationHub app）加一组 `/knowledge/*` 路由。
- 那组路由是**第三个适配层**（server.py 是 MCP 适配层），但它**只调
  `storage.py`，不自己实现任何写约束**。
- 页面侧的写**不另开通道**：不直接 `open()` 写文件、不新增「HTTP 写文件」接口。
  走的就是 `storage.py` 里 MCP 工具用的那同一组函数。

**本次范围外、但已知要补的缺口**（写清楚，免得后面以为是漏了）：

| 缺口 | 页面为什么需要 | 本阶段怎么办 |
|---|---|---|
| 删页 / 归档页 | 写坏了的页要能删；Karpathy 的模型里归档页是「某次问答的存档」 | 本阶段**不做删除工具**（MCP 侧没有破坏性写工具，agent 也删不了 raw）。页面阶段加 `storage.delete_page()` + 一个 `wiki_delete_page` 工具（`destructive_hint=True`），并约定归档优先于删除 |
| raw 清单（列出 `raw/` 下所有文件） | 页面要展示「素材库」 | 现在只有 `wiki_search`（搜的是 `wiki/pages/`）。页面阶段加 `storage.list_raw()` + `wiki_list_raw` 工具 |
| 读 log | 页面要展示操作历史 | 现在 `wiki_log_append` 只写不读。页面阶段加 `storage.read_log()` + `wiki_log_read` 工具 |
| 服务进程状态 / 索引重建 | 页面要显示「server 在线」 | 页面自己读目录即可，不需要 server 状态 |

**为什么不把这三个读取工具现在做掉**：它们没有对应的用户需求
（用户没提「要列出素材」），而且会扩大 LLM 的选择空间
（§4.3 的原则：工具少一点，模型少错一步）。等页面阶段连同页面一起加，
一次加齐。

---

## 5. 关键决策速查

| 决策 | 选择 | 理由 |
|---|---|---|
| 知识库位置 | 仓库内 `knowledge/`，进版本库 | 要 diff、要回滚、要能 review |
| 领域组织 | 一个领域一个目录，服务通用 | PDH 只是第一个，以后加目录即可 |
| 库内结构 | 平铺 + frontmatter 分类 | 避免 slug/topic 歧义，工具签名干净 |
| schema 文件名 | `SCHEMA.md` | `.gitignore` 有裸 `CLAUDE.md`，改名比改 gitignore 干净 |
| server 位置 | 仓库顶层 `knowledge_server/`，自包含 | 不 import LabPilot，可整体拷走，指向任意 root |
| 传输 | stdio | Claude Code 配置最简单；同步天然适配 agent 主循环；不起端口 |
| 客户端 | 手写同步 stdio 客户端 | agent 主循环是同步的；async 桥接风险大于收益 |
| 工具名 | `wiki_*`（领域无关） | 一个工具集服务所有领域，靠 `domain` 参数区分 |
| 工具注册 | 客户端侧硬编码 schema | import 期起子进程会破测试隔离 |
| 检索 | 全文子串匹配 + 标题加权 | 几十页规模够用；不引入向量依赖 |
| 写并发 | 纯内容 etag 的乐观并发 | mtime 会造成误报冲突；纯内容更准 |
| index / log | server 自动维护 | 模型不碰，就不会忘；全量重建 index 最终一致 |
| 闸门 | L0 白名单确定性放行（auto + manual） | 用户拍板；判官对这类工具没有额外判断力 |
| 写约束 | 全部由 server 侧保证 | 沙箱 + slug 校验 + CAS + raw 只写一次 |
| 依赖声明 | 显式声明 `mcp>=2.3.0` | 现在只是 litellm 的传递依赖，litellm 一变就 ImportError |
| PDF 提取 | `pypdfium2`（与 nashsu 同一引擎）+ 页锚 markdown | 预编译 wheel 不需工具链；页锚把「数字在哪一页」变可查 |
| PDF 缓存 | **不做**（raw/<slug>.md 本身就是提取后的文本） | nashsu 要缓存是因为它 raw 存二进制；我们存文本，缓存没有存在理由 |
| PDF 图片 | **不提取** | v1 无多模态；整页扫描图留 `[此页无可提取文本]` 标记 |
| 管理页面 | 本阶段不做，只留后端缝 | 前端后置；`storage.py` 不 import mcp → 页面侧 HTTP 层可直接复用同一套写约束 |
| 写约束的单一实现位置 | `knowledge_server/storage.py` | MCP 适配层和将来的页面 HTTP 层都只调它，不各自实现一遍规则 |

---

## 6. 验证计划

### 第一阶段：空库建起来（本次实现范围）

1. **server 单元测试**：搜索命中/不命中；读的 etag 稳定性（同样内容 → 同样 etag）；
   写已存在页不带 etag → 冲突；带对 etag → 成功；带错 etag → 冲突；
   ingest 同名 → 拒绝；slug 非法 → 拒绝；`../` 逃逸 → 拒绝；
   保留名 `index`/`log` → 拒绝；未知 domain → 拒绝。
2. **index / log 自动维护**：写一页后 index 里有它；再写一页 index 里有两页；
   log.md 里有自动追加的记录。
3. **客户端测试**：起真 server，6 个工具都能调通；**server 不回话 → 工具在 30s 内
   返回错误串，不挂死**（Windows 重点）；**server 崩了 → 下次调用自动重启**；
   **server 起来但工具返回 `isError:true` → 客户端把它改写成 `Error: ` 开头的串**
   （`is_failure_result` 才认得出）。
4. **闸门测试**：6 个知识库工具在 auto 模式下 L0 放行、**判官不被调用**；
   manual 模式下也放行。
5. **布局契约测试**：`knowledge/pdh/{SCHEMA.md,wiki/index.md,wiki/log.md}` 存在且格式正确。
6. **独立性测试**：`knowledge_server` 不 import 任何 `src.*`（可以用 AST 或
   `sys.modules` 检查断言）；**`knowledge_server/storage.py` 不 import `mcp`**
   （AST 断言）—— 这是 §4.11 留给页面侧的那条缝。
7. **PDF 测试**（§4.10）：
   - 提取一份小 PDF → `raw/<slug>.md` 含 `## Page 1` / `## Page 2` 页锚，
     frontmatter 有 `pages` / `source_sha256`；
   - 提取**空文本页** → 该页正文是 `[此页无可提取文本]`；
   - `path` 指向不存在的文件 / 非 `.pdf` 后缀 / 超 200 MB → `ToolError`；
   - `raw/<slug>.md` 已存在 → 拒绝（raw 不可变）；
   - 提取中的 PDF 报错 → 抛 `ToolError` 且**消息带原因**（不是 SDK 掩盖后的
     `"Error executing tool ..."`）。
8. **端到端**：REPL 里问一个原理问题，agent 调 `wiki_search`（此时库里没东西，
   agent 应如实说「知识库里没有相关内容」而不是编）；
   再灌一次 PDF，agent 调 `wiki_ingest_pdf` → `wiki_search` 能搜到页锚里的词。

### 第二阶段：灌内容（另开一次工作）

初始内容来源（用户指定）：**linien 源码** + **一篇 PDF 论文**
（`C:\Users\uestc\Downloads\超稳激光系统稳频环路研究_冀文超.pdf`，16.6 MB、192 页、
加密但用户口令为空）。

- linien 源码：`/c/Project/linien_nlol_private`（`linien-gui/`、`linien-server/`、
  `docs/`、`Guide_chinese.md`）里的 PDH 相关实现与注释，摘录成 `raw/*.md`。
- PDF：**第一阶段已经把提取能力做进 server 了**（§4.10），
  这一阶段只要 `wiki_ingest_pdf(domain="pdh", slug=..., path=...)` 灌进去，
  再蒸馏成 wiki 页。原始 PDF 不进仓库（只记路径 + sha256）。
- 蒸馏成 wiki 页后做一遍**证据核查**：页面里的承重数字（公式系数、频率上限、带宽）
  必须能在它链接的 raw 文件里逐字找到 —— 借 `Astro-Han` 的 `check_evidence.py` 思路。
  页锚让核查更准：能指到具体页。
- 第二阶段末尾再在 `skills/pdh-locking/SKILL.md` 里加「原理问题查知识库」的指针。
- 第三阶段（页面）：管理页面（§4.11）。

---

## 7. 实施顺序

1. `knowledge/pdh/` 骨架 + `SCHEMA.md` + `wiki/index.md` + `wiki/log.md`
2. `knowledge_server/` —— storage → errors → server（6 个工具）
3. `knowledge_server/pdf_extract.py` —— 页锚提取（依赖 `pypdfium2`，**需用户授权安装**）
4. `src/agent/mcp_client.py` —— 同步 stdio 客户端 + 6 个工具包装
5. authz 白名单接入（`rules.py` 两处）
6. `.mcp.json`（Claude Code 侧）
7. `pyproject.toml` / `requirements.txt` 显式声明 `mcp>=2.3.0` + `pypdfium2`
8. 测试 + 端到端验证
9. （第二阶段）灌内容 + skill 指针
10. （第三阶段）管理页面（§4.11）

---

## 8. 留给实现者的

- 顶层不要出现 `mcp/` 目录（遮蔽 SDK）。
- `knowledge/` 里不要放任何叫 `CLAUDE.md` 的文件。
- `knowledge/` **不要**加进 `paths.PROTECTED_DIRS`（`src/agent/authz/protect.py:106`）——
  快照兜底会在每次 bash 之后把保护区还原，MCP 写的知识库页会被连坐回滚。保持现状。
- `mcp` 2.3.0 没有 `mask_error_details`；错误处理自己 catch → 抛 `ToolError`。
- 客户端 `initialize` 必须**裸**（不带 `params._meta` 信封），`protocolVersion` 送 `2025-11-25`；
  第一个请求决定协议年代，带了信封会走 modern 分支然后被拒。
- MCP stdio 消息是**行分隔 JSON**（不是 LSP 那种 `Content-Length` 头）。
- Windows 子进程管道：`subprocess.Popen(..., text=True, encoding="utf-8", bufsize=1)`。
  **没有 `newline=` 这个 kwarg** —— `Popen` 不接受它（`TypeError: Popen.__init__()
  got an unexpected keyword argument 'newline'`）；`newline` 是 `open()` 的参数。
  `bufsize=1` 在 `text=True` 下就是行缓冲，写一行 flush 一行。
- 子进程 `cwd=WORKDIR`（`src` 未被安装为包，`python -m` 要在仓库根跑）。
- 工具错误串统一以 `Error: ` / `错误: ` 开头，好让 `tools.py:737` 的
  `is_failure_result` 认得出失败。
  ⚠️ MCP 原生错误串是 `"Error executing tool <name>: ..."`，**不以 `Error:` 开头**，
  `is_failure_result` 认不出来 → 客户端必须把 `isError:true` 的结果改写成
  `Error: ` 前缀再返回。
- **MCP SDK 2.3.0 实测结论**（`tmp/proto/` 下的探针验过，别凭记忆写）：
  - 工具返回 `dict` → `structured_content` 是 `None`，整个 dict 塞在
    `content[0].text` 里是 **JSON 字符串** → 客户端要 `json.loads`。
  - 抛 `ToolError` → 客户端拿到 `"Error executing tool <name>: <消息原文>"`，
    `isError:true`。**消息原文保留**。
  - 抛别的异常 → 客户端只拿到 `"Error executing tool <name>"`，细节被掩盖，
    traceback 只进 stderr。→ server 侧可预期的失败一律自己 catch → `ToolError`。
  - **工具崩溃不会让 server 进程退出**（崩一次之后下一次调用照常成功）
    → 客户端的「自动重启」只需处理**进程死亡**。
- `knowledge_server/storage.py` **不许 import `mcp`**（§4.11 的页面缝）。
- 顶层不要出现 `mcp/` 目录（遮蔽 SDK）。PDF 提取模块叫 `pdf_extract.py`
  而不是 `pdf.py` —— 顶层同名文件会在某些导入路径下变成裸 `pdf` 模块。
- 现有测试全绿是基线（444 passed）。

---

## 9. 参照实现对照

三个上游都看了，取舍如下：

| 项目 | 形态 | 取舍 |
|---|---|---|
| `Astro-Han/karpathy-llm-wiki` | **不是 MCP server**，是一份 skill（SKILL.md + 模板 + `check_evidence.py` 证据校验脚本） | 抄**方法论**：三层结构（raw / wiki / schema）、grounding invariant（承重数字必须能在 raw 里逐字找到）、证据核查脚本的思路 |
| `flsteven87/llm-wiki-mcp` | 真 MCP server（FastMCP + 4 工具 + 4 个 skill） | 抄**机制**：etag 乐观并发、原子写、路径沙箱、显式 `ToolAnnotations`、`WikiError → ToolError`。但它的 etag 含 `mtime_ns` 会误报冲突，我们改成纯内容 etag |
| `nashsu/llm_wiki` | Tauri 桌面应用 + Rust 实现（35,428 行）+ React 前端（94,797 行）+ Node MCP 代理（1,621 行）+ 浏览器剪藏扩展 | 抄**三处**：① `llm-wiki.md` 就是 Karpathy 那篇 idea 文件原文，是最好的上位参考；② 路径校验写法（必须 `wiki/` 前缀、`.md` 后缀、拒绝 `..`/点开头段、拒绝反斜杠、字节数上限）；③ `allow_overwrite` 显式开关（§4.4）。**不引入它的实现** —— 见下 |

**我们自己的 server 是这四样东西的合成**：方法论来自 Karpathy/Astro-Han，
server 机制来自 flsteven87，路径与覆盖语义来自 nashsu，
领域与约束来自 LabPilot 自己。

### 9.1 为什么不用 nashsu 的实现（改造 vs 自写的评估）

先厘清一个表面相似：**两边都叫 Tauri + Rust，但完全不是一回事。**

| | nashsu/llm_wiki | LabPilot |
|---|---|---|
| Rust 代码量 | `src-tauri/` **35,428 行**（41 文件）—— 应用内核 | `frontend/src-tauri/` **46 行** —— 纯壳（起 Python 后端 + webview） |
| 核心逻辑在哪 | Rust（fs / agent / vectorstore / api_server） | Python（`src/agent/`） |

三个决定性的事实：

1. **它的 MCP server 是纯代理** —— 11 个工具全部转发给桌面应用的本地 HTTP API
   （`127.0.0.1:19828`）。真正干活的是 `src-tauri/`。
2. **它没有 headless 入口** —— `main.rs` 就是 `llm_wiki_lib::run()`（起 Tauri app）；
   API server 在 Tauri 的 setup hook 里启动（`src-tauri/src/lib.rs:606`），
   `bind_server_with_retry(&app)` 依赖 `AppHandle` 拿 `app_data_dir` 和配置路径。
   `commands/` 16 个文件里 **11 个依赖 tauri**、117 处 `AppHandle` 渗透 ——
   要 headless 化得写新 binary 并解耦这一层。
3. **它的写入约束在那 1600 行 TS 代理里**（`wikiWritePathArg`：必须 `wiki/` 前缀、
   `.md` 后缀、拒绝 `..`、拒绝点开头段、拒绝反斜杠、字节数上限），
   **不在 Rust 核心里** —— Rust 那边的 `fs.rs` 用的是 `require_absolute_path`
   （只要求绝对路径），模型是「桌面应用信任本地用户」。

**结论：我们要抄的是那 1600 行 TS 的约束语义，不是 35,428 行 Rust。**
而这层语义已经抄进本设计（§4.4 / §4.6）。

**改造 vs 自写**：

| 维度 | 改造 nashsu | 自写（flsteven87 路线） |
|---|---|---|
| 首个可用版本 | 数天，且卡在 Rust 编译（Rust 1.88、`pdfium-render`、`lancedb`+`arrow`、`office_oxide`、`anydoc`、`calamine`） | 半天到一天 |
| 运行时依赖 | Rust 工具链 + Node 20 + Tauri 打包 + **常驻 GUI 进程** | Python + 已装的 `mcp` |
| 独立启动（§2 目标 7） | ❌ 天生依赖桌面应用 | ✅ `python -m knowledge_server.server --root knowledge` |
| 与 LabPilot 栈契合 | ❌ 引入 Rust/Node 构建链进纯 Python 实验台 | ✅ 纯 Python |
| 功能上限 | 高：LanceDB 向量、四信号图谱 + Louvain、review 队列、多模态 PDF、剪藏、去重、页面历史 | 低：6 个工具 + 全文检索 + PDF 文本提取 |
| 长期维护 | fork 活跃项目（v0.6.13），3.5 万行 Rust + 9.5 万行 React 跟上游 | ~300 行，全自己掌控 |
| 知识库形态 | 受 app 项目管理约束（自带 `.llm-wiki/` 去重队列、页面历史、embedding 缓存） | 一堆 md + git，完全自由 |
| 向量检索 | LanceDB（Rust 内嵌） | LabPilot **已有 chromadb**（`src/agent/memory/`），Python 侧不缺 |

**判断**：它是**个人知识库产品**（UI、图谱、剪藏、复习队列）；
我们要的是**实验台的一个原理查询服务**（几十页、纯文本、两个 agent 用）。
为后者拖进一整套 Tauri + Node + Rust 产品链，是拿产品级方案解决库级问题。

**改选 nashsu 的触发条件**：将来要处理大量 PDF（含多模态图片）、要做向量检索、
要做知识图谱或 review 工作流 —— 那时它的 `pdfium-render` + LanceDB + 图谱是真值。
即便那时，更合理的做法仍是**只借鉴摄入/检索思路**（PDF 文本提取装 `pypdfium2`，
多模态用 Claude Code 的 Read 工具，检索用已有的 chromadb），而不是 fork 整个桌面应用。

### 9.2 nashsu 的 PDF 逻辑：抄哪一段

用户点名要吸收 nashsu 处理 PDF 的逻辑。它的 PDF 管线在 Rust 侧
（`src-tauri/src/commands/extract_images.rs` + `src-tauri/src/fs.rs`）：

| nashsu 的机制 | 代码位置 | 我们的对应物 |
|---|---|---|
| 逐页抽文本，输出 `## Page N` 页锚 markdown | `extract_pdf_markdown()` | `knowledge_server/pdf_extract.py` → `## Page N`（**直接抄这个格式**） |
| `ExtractOptions`：`min_width/min_height=100`、`max_images=500`、`skip_full_page_images=true`、`full_page_coverage_ratio=0.90`、`full_page_min_text_chars=80` | `extract_images.rs` | **丢掉** —— 全部是图片相关（v1 不提图） |
| pdfium 不是线程安全 → 全局 `OnceLock` + `Mutex` | `fs.rs` 的 `PDFIUM` / `PDFIUM_LOCK` / `lock_pdfium()` | `pdf_extract.py` 里一把模块级 `threading.Lock`（**等价物，必抄**） |
| DLL 路径解析（env → Tauri 资源目录 → exe 相对 → OS loader） | `pdfium_candidate_paths()` | **丢掉** —— Python wheel 自带 pdfium 二进制，没有 DLL 查找问题 |
| 提取结果缓存在 `raw/sources/.cache/<name>.pdf.txt`，搜索读缓存不读二进制 | `fs.rs` + `agent/tools.rs` | **丢掉** —— 我们的 `raw/<slug>.md` 直接就是提取后的文本，raw 文件本身即缓存（§4.10） |
| 二进制扩展名走提取、文本扩展名直接读 | `agent/tools.rs` | **吸收**（分流点不同）：`wiki_ingest_pdf` vs `wiki_ingest_raw` |
| 提取要 10 s+，不能卡住调用方 → `spawn_blocking` | `commands/` | **等价物** —— MCP 的同步工具函数本来就跑在 `anyio.to_thread` 工作线程；真瓶颈是客户端超时 → 按工具放宽到 600 s |
| 页面已有文字就不必再插整页扫描图 | `has_meaningful_page_text()` / `should_skip_full_page_image_decision()` | **翻译成文本规则** —— 抽不出文字的页写 `[此页无可提取文本]` |

**一句话**：nashsu 的 PDF 逻辑值得抄的是「**页锚 + 线程安全 + 非阻塞**」三件事，
不值得抄的是「**图片管线 + 缓存层 + DLL 查找**」三件事 ——
前者的动机我们一样，后者的动机是它要把 PDF 留在 `raw/` 里而我们要留下文本。

