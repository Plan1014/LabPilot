# PDH 稳频环路 —— 原理知识库规约（schema 层）

本目录是 PDH（ Pound-Drever-Hall）稳频环路的**原理**知识库：只讲物理机制、
公式与文献依据，**不讲端点契约**（端点、字段、失败语义以 `skills/pdh-locking/SKILL.md` 为准）。

---

## 目录结构

```
pdh/
├── SCHEMA.md      ← 本文件：写作规约
├── raw/           ← 不可变原始素材（论文文本、源码摘录）。只创建，不覆盖、不删除
└── wiki/
    ├── index.md   ← 自动生成：一行一页
    ├── log.md     ← append-only 操作日志
    └── pages/     ← 蒸馏后的知识页
```

---

## 页面 frontmatter 必填字段

每个 `wiki/pages/<slug>.md` 以 frontmatter 开头：

| 字段 | 含义 | 写法 |
|---|---|---|
| `title` | 页面标题 | 一行文字 |
| `topic` | 主题分类 | kebab-case，如 `locking-theory` / `noise` / `pid-tuning` |
| `type` | 页面类型 | `principle`（原理页）/ `reference`（文献摘要）/ `archive`（问答存档） |
| `tags` | 关键词 | `[a, b]` 形式，便于检索 |
| `sources` | 来源 | 作者 / 出版物 + 日期，多个用 `;` 分隔 |
| `raw` | 原始素材链接 | 指向 `raw/` 的相对链接，多个用 `;` 分隔 |
| `updated` | 内容最后实质变更日期 | `YYYY-MM-DD`，**不是文件时间戳** |

例：

```markdown
---
title: PDH 误差信号的产生
topic: locking-theory
type: principle
tags: [PDH, error signal, 相位调制]
sources: 冀文超《超稳激光系统稳频环路研究》2024
raw: ../../raw/ji-wenchao-thesis.md
updated: 2026-12-01
---
```

---

## 链接约定

- 从 `wiki/pages/<slug>.md` 引用原始素材：`../../raw/<slug>.md`
  （从 `wiki/pages/` 往上两级是领域根，再到 `raw/`）。
- 引用同域其他知识页：`<slug>.md`（同目录相对路径）。
- 引用其它领域的页：`../../<domain>/wiki/pages/<slug>.md`。

---

## 承重数字（load-bearing numbers）

**定义**：公式系数、频率上限、带宽、阈值、增益这类「写错就出事」的数字。

**规矩**：承重数字必须能在该页 `raw` 字段指向的素材里**逐字**找到。
找不到就不要写精确值 —— 写个量级，或者干脆不写。
派生值（自己算出来的和、差、比值）必须把参与计算的各成分都写出来，
让每个成分都能被找到。

这是知识库的核心纪律：页面上的每个数字都要能追回原始出处。

---

## 语言

- 正文用中文。
- 技术术语保留英文原文：PDH、error signal、piezo、ring-down、linewidth、servo。
- 首次出现的术语给中英对照：`误差信号（error signal）`。

---

## 写作纪律

1. **一页一个概念**。文件名按概念命名，不按原始素材命名。
2. **不重复**。别的页已经讲过的内容，一句话带过并给链接，不要重写一遍。
3. **矛盾不静默改写**。发现与已有页冲突时，用 `Status: Disputed` 块标注，
   写清双方出处，并交叉链接到对方页面。旧结论不要悄悄删掉。
4. **只讲原理**。`/lock/manual` 返回什么、字段怎么拼 —— 那是 skill 的事，不是这里的事。
5. **来源可追**。每个非平凡的论断都要有 `raw` 支撑；没有素材支撑的想法，
   标成 `type: archive`（那是对话存档，不是知识）。
