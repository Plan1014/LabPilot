"""知识库存储层 —— 全部写约束的唯一实现。

这个模块**不 import mcp**：MCP 工具层（server.py）和将来的管理页面 HTTP 层
都只调它，规则改一处两边同时生效（设计文档 §4.11）。
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import os
import re
import time
import uuid
from pathlib import Path

from knowledge_server.errors import WikiError
from knowledge_server.frontmatter import yaml_scalar
from knowledge_server.pdf_extract import build_raw_markdown

SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
RESERVED_SLUGS = frozenset({"index", "log"})
MIN_SLUG_LEN = 2
MAX_SLUG_LEN = 64

MAX_SEARCH_LIMIT = 200
SNIPPET_MAX_CHARS = 200
MAX_SNIPPETS = 3
MAX_BODY_HITS = 5


def parse_frontmatter(text: str) -> dict:
    """解析文件开头的 `---` 块。

    任何异常情况都返回已解析到的那部分，绝不抛错 —— server 不校验 frontmatter 形状。
    """
    fm: dict = {}
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return fm
    for line in lines[1:]:
        stripped = line.strip()
        if stripped == "---":
            return fm
        if ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            items = [p.strip().strip("'\"") for p in inner.split(",")] if inner else []
            fm[key] = [p for p in items if p]
        else:
            fm[key] = value.strip("'\"")
    # 没有闭合的 ---：返回已解析的部分
    return fm


def _strip_frontmatter(text: str) -> str:
    """返回 frontmatter 之后的正文（没有 frontmatter 则返回全文）。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[i + 1:])
    return text


@contextlib.contextmanager
def _io_guard(what: str):
    """把 I/O 故障收敛成 WikiError。

    server 层只 catch WikiError（再翻成 MCP 的 ToolError）。裸的 OSError
    漏过去会被 SDK 掩盖成 "Error executing tool <name>" —— 模型看到的是
    一句没有原因的英文失败。
    """
    try:
        yield
    except WikiError:
        raise
    except OSError as exc:
        raise WikiError(f"{what}失败：{exc}") from exc


def _replace(src: Path, dst: Path, attempts: int = 12) -> None:
    """os.replace + 重试。

    Windows 上两个线程/进程同时替换同一个目标时，后到的那个会拿到
    WinError 5（目标正被另一个 replace 占用）。这是并发写的正常现象，
    不是错误 —— 重试几次就好。
    """
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.01 * (i + 1))


def _atomic_write(path: Path, text: str) -> None:
    """临时文件 + fsync + rename —— 写一半崩了也不会留半个文件。

    临时名**每次都唯一**（pid + uuid）：MCP SDK 对 tools/call 是并发分发的，
    同一进程里的两个线程若算出同一个临时名，就会互相截断/抢 rename ——
    轻则报一句没原因的错，重则内容交叉污染。
    """
    with _io_guard(f"写入 {path.name}"):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            _replace(tmp, path)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise


def _atomic_create(path: Path, text: str) -> None:
    """排他创建 —— 目标已存在就报错，**绝不覆盖**。

    raw 的「只写一次」必须在文件系统层原子成立：先查存在再写，中间那一瞬
    两个写者都能通过检查（TOCTOU），后写的会静默盖掉先写的 —— 那等于把
    知识库的地基换掉，而 sha256 会指向后来那份。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as exc:
        raise WikiError(f"原始素材已存在，不能覆盖：{path.name}") from exc
    except OSError as exc:
        raise WikiError(f"写入失败：{path}：{exc}") from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    except BaseException as exc:
        # 写一半崩了 → 别把半成品留在 raw/ 里冒充「不可变的原始素材」。
        try:
            path.unlink()
        except OSError:
            pass
        if isinstance(exc, OSError):
            raise WikiError(f"写入失败：{path}：{exc}") from exc
        raise


class Store:
    """知识库的读写门面。所有路径约束都在这里落地。"""

    def __init__(self, roots):
        self._roots = [Path(r).resolve() for r in roots]

    # ---------- 领域 ----------

    def list_domains(self) -> list[str]:
        """所有领域名（排序）。含 `wiki/` 子目录的一级子目录算一个领域。"""
        seen: list[str] = []
        for root in self._roots:
            if not root.is_dir():
                continue
            for child in sorted(root.iterdir()):
                if not child.is_dir():
                    continue
                if not (child / "wiki").is_dir():
                    continue
                if child.name not in seen:
                    seen.append(child.name)
        return sorted(seen)

    def resolve_domain(self, domain: str) -> str:
        """把领域名解析成唯一领域。空串表示「只有一个领域时用它」。"""
        domains = self.list_domains()
        if domain:
            if domain in domains:
                return domain
            raise WikiError(f"未知领域 {domain!r}，可用领域：{', '.join(domains)}")
        if not domains:
            raise WikiError("知识库为空：没有找到任何领域目录")
        if len(domains) == 1:
            return domains[0]
        raise WikiError(f"存在多个领域（{', '.join(domains)}），请显式指定 domain")

    def domain_dir(self, domain: str) -> Path:
        """领域目录（绝对、已 resolve）。"""
        name = self.resolve_domain(domain)
        for root in self._roots:
            candidate = (root / name)
            if (candidate / "wiki").is_dir():
                return candidate.resolve()
        raise WikiError(f"未知领域 {name!r}")

    # ---------- 内部工具 ----------

    def _validate_slug(self, slug: str) -> str:
        if not isinstance(slug, str) or not SLUG_RE.match(slug):
            raise WikiError(
                "slug 非法：只允许小写 kebab-case（^[a-z0-9]+(-[a-z0-9]+)*$），"
                f"收到 {slug!r}"
            )
        if not (MIN_SLUG_LEN <= len(slug) <= MAX_SLUG_LEN):
            raise WikiError(
                f"slug 长度非法：必须在 {MIN_SLUG_LEN}..{MAX_SLUG_LEN} 之间，收到 {slug!r}"
            )
        if slug in RESERVED_SLUGS:
            raise WikiError(f"slug 非法：{slug!r} 是保留名")
        return slug

    def _page_path(self, domain: str, slug: str) -> Path:
        base = self.domain_dir(domain) / "wiki" / "pages" / f"{slug}.md"
        resolved = base.resolve()
        if not resolved.is_relative_to(self.domain_dir(domain)):
            raise WikiError("路径逃逸：目标不在知识库目录内")
        return resolved

    def _raw_path(self, domain: str, slug: str) -> Path:
        base = self.domain_dir(domain) / "raw" / f"{slug}.md"
        resolved = base.resolve()
        if not resolved.is_relative_to(self.domain_dir(domain)):
            raise WikiError("路径逃逸：目标不在知识库目录内")
        return resolved

    def _etag(self, path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]

    def _page_files(self, domain: str) -> list[Path]:
        pages_dir = self.domain_dir(domain) / "wiki" / "pages"
        if not pages_dir.is_dir():
            return []
        return sorted(pages_dir.glob("*.md"))

    def _existing_slugs(self, domain: str) -> set[str]:
        return {p.stem for p in self._page_files(domain)}

    @staticmethod
    def _mentions(body: str, slug: str) -> bool:
        """正文是否提到某个 slug（覆盖 markdown 链接与裸提及）。"""
        pattern = rf"(?<![A-Za-z0-9-]){re.escape(slug)}(?![A-Za-z0-9-])"
        return re.search(pattern, body) is not None

    @staticmethod
    def _today() -> str:
        return datetime.date.today().isoformat()

    # ---------- 读侧 ----------

    def search(self, domain: str = "", query: str = "", limit: int = 10) -> dict:
        """全文检索。query 为空时列出全部页（limit 对它无效）。

        空 query = 列出全部页，是 spec §4.3 定下的语义：这样不必另设一个
        inventory 工具。列不全的 inventory 等于没有 inventory —— agent 会
        断言「库里就这几页」，然后不再往下查。
        """
        name = self.resolve_domain(domain)
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            raise WikiError(f"limit 非法：必须是整数，收到 {limit!r}")
        limit = max(1, min(limit, MAX_SEARCH_LIMIT))
        q = (query or "").strip()
        ql = q.lower()
        if not ql:
            limit = MAX_SEARCH_LIMIT          # 列出全部页（上限 MAX_SEARCH_LIMIT）

        hits = []
        with _io_guard("检索"):
            for path in self._page_files(name):
                text = path.read_text(encoding="utf-8", errors="replace")
                fm = parse_frontmatter(text)
                body = _strip_frontmatter(text)
                slug = path.stem
                title = fm.get("title") or slug
                topic = fm.get("topic") or ""

                score = 0
                snippets: list[str] = []
                if not ql:
                    for line in body.splitlines():
                        s = line.strip()
                        if s:
                            snippets.append(s[:SNIPPET_MAX_CHARS])
                            break
                else:
                    if ql in title.lower():
                        score += 3
                    if ql in slug.lower():
                        score += 2
                    body_count = min(body.lower().count(ql), MAX_BODY_HITS)
                    score += body_count
                    for line in body.splitlines():
                        s = line.strip()
                        if s and ql in s.lower():
                            snippets.append(s[:SNIPPET_MAX_CHARS])
                            if len(snippets) >= MAX_SNIPPETS:
                                break

                hits.append({
                    "slug": slug,
                    "title": title,
                    "topic": topic,
                    "score": score,
                    "snippets": snippets,
                })

        if ql:
            hits = [h for h in hits if h["score"] > 0]
            hits.sort(key=lambda h: (-h["score"], h["slug"]))
        else:
            hits.sort(key=lambda h: h["slug"])
        total = len(hits)
        return {"domain": name, "hits": hits[:limit], "total": total}

    def read(self, domain: str = "", slug: str = "") -> dict:
        """读一页全文（含 frontmatter）与其链接关系。"""
        name = self.resolve_domain(domain)
        self._validate_slug(slug)
        path = self._page_path(name, slug)
        if not path.is_file():
            raise WikiError(f"页面不存在：{name}/{slug}")

        with _io_guard("读取"):
            text = path.read_text(encoding="utf-8", errors="replace")
            fm = parse_frontmatter(text)
            body = _strip_frontmatter(text)
            existing = self._existing_slugs(name)

            links_out = sorted(s for s in existing if s != slug and self._mentions(body, s))
            links_in = sorted(
                other.stem
                for other in self._page_files(name)
                if other.stem != slug
                and self._mentions(
                    _strip_frontmatter(other.read_text(encoding="utf-8", errors="replace")),
                    slug,
                )
            )
            etag = self._etag(path)

        return {
            "domain": name,
            "slug": slug,
            "title": fm.get("title") or slug,
            "topic": fm.get("topic") or "",
            "type": fm.get("type") or "",
            "body": text,
            "frontmatter": fm,
            "etag": etag,
            "links_out": links_out,
            "links_in": links_in,
        }

    # ---------- 写侧 ----------

    def rebuild_index(self, domain: str = "") -> None:
        """按当前页重建 `wiki/index.md`（一行一页）。"""
        name = self.resolve_domain(domain)
        rows = []
        with _io_guard("重建索引"):
            for path in self._page_files(name):
                text = path.read_text(encoding="utf-8", errors="replace")
                fm = parse_frontmatter(text)
                slug = path.stem
                title = (fm.get("title") or slug).replace("|", "\\|")
                topic = (fm.get("topic") or "").replace("|", "\\|")
                updated = fm.get("updated") or datetime.date.fromtimestamp(
                    path.stat().st_mtime
                ).isoformat()
                rows.append(f"| [{slug}](pages/{slug}.md) | {title} | {topic} | {updated} |")

        lines = [
            f"# 知识库索引（{name}）",
            "",
            "<!-- 本文件由 knowledge_server 自动重建，请勿手改。 -->",
            "",
            "| 页面 | 标题 | 主题 | 更新时间 |",
            "|---|---|---|---|",
        ]
        lines.extend(rows)
        _atomic_write(self.domain_dir(name) / "wiki" / "index.md", "\n".join(lines) + "\n")

    def append_log(self, domain: str = "", entry: str = "") -> None:
        """往 `wiki/log.md` 追加一条记录（O_APPEND 单次写）。"""
        name = self.resolve_domain(domain)
        log_path = self.domain_dir(name) / "wiki" / "log.md"
        with _io_guard("写日志"):
            log_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError:
                fd = None
            if fd is not None:
                try:
                    os.write(fd, f"# 知识库日志（{name}）\n\n".encode("utf-8"))
                finally:
                    os.close(fd)
            fd = os.open(log_path, os.O_WRONLY | os.O_APPEND)
            try:
                os.write(fd, entry.encode("utf-8"))
            finally:
                os.close(fd)

    def write_page(
        self,
        domain: str = "",
        slug: str = "",
        body: str = "",
        etag: str | None = None,
        allow_overwrite: bool = False,
    ) -> dict:
        """写一页（新建或 CAS 更新）。返回 `{domain, slug, etag}`。"""
        name = self.resolve_domain(domain)
        self._validate_slug(slug)
        path = self._page_path(name, slug)
        exists = path.is_file()

        with _io_guard("读取"):
            current = self._etag(path) if exists else ""
        if exists:
            if etag is None and not allow_overwrite:
                raise WikiError(
                    f"页面已存在：{name}/{slug}。要更新请带上 etag（当前 {current}），"
                    "或显式 allow_overwrite=True"
                )
            if etag is not None and etag != current:
                raise WikiError(
                    f"etag 冲突：{name}/{slug} 已被别人改过"
                    f"（当前 etag {current}，你拿到的是 {etag}）。请重新读取后再合并写入"
                )
        elif etag is not None:
            raise WikiError(f"页面不存在，无法校验 etag：{name}/{slug}")

        _atomic_write(path, body)
        self.rebuild_index(name)

        title = parse_frontmatter(body).get("title") or slug
        lines = [
            f"## [{self._today()}] write | {title}",
            f"- Page: pages/{slug}.md",
        ]
        if allow_overwrite and exists:
            lines.append("- Overwrite: forced")
        self.append_log(name, "\n".join(lines) + "\n")

        with _io_guard("读取"):
            new_etag = self._etag(path)
        return {"domain": name, "slug": slug, "etag": new_etag}

    def ingest_raw(
        self,
        domain: str = "",
        slug: str = "",
        content: str = "",
        source: str | None = None,
        published: str | None = None,
    ) -> dict:
        """摄入一份原始素材（只写一次）。返回 `{domain, path}`。"""
        name = self.resolve_domain(domain)
        self._validate_slug(slug)
        path = self._raw_path(name, slug)
        if path.exists():
            raise WikiError(f"原始素材已存在，不能覆盖：{name}/raw/{slug}.md")

        if content.lstrip().startswith("---"):
            # 调用方自带 frontmatter —— 原样存，source/published 忽略。
            text = content
        else:
            frontmatter = "\n".join([
                "---",
                f"title: {yaml_scalar(slug)}",
                f"source: {yaml_scalar(source or '')}",
                f"published: {yaml_scalar(published or '')}",
                f"ingested_at: {self._today()}",
                "---",
                "",
            ])
            text = frontmatter + content + "\n"

        _atomic_create(path, text)
        self.append_log(
            name,
            f"## [{self._today()}] ingest | {slug}\n"
            f"- Raw: raw/{slug}.md\n"
            f"- Source: {source or ''}\n",
        )
        return {"domain": name, "path": str(path)}

    def ingest_pdf(
        self,
        domain: str = "",
        slug: str = "",
        path: str = "",
        title: str | None = None,
        published: str | None = None,
    ) -> dict:
        """把一个本地 PDF 摄入成带页锚的 raw 素材（只写一次）。"""
        name = self.resolve_domain(domain)
        self._validate_slug(slug)
        target = self._raw_path(name, slug)
        if target.exists():
            raise WikiError(f"原始素材已存在，不能覆盖：{name}/raw/{slug}.md")

        markdown, meta = build_raw_markdown(path, title=title, published=published)
        _atomic_create(target, markdown)
        self.append_log(
            name,
            f"## [{self._today()}] ingest | {slug}\n"
            f"- Raw: raw/{slug}.md\n"
            f"- Source: {path}\n"
            f"- Sha256: {meta['sha256']}\n"
            f"- Pages: {meta['pages']}\n",
        )
        return {
            "domain": name,
            "path": str(target),
            "pages": meta["pages"],
            "sha256": meta["sha256"],
        }

    def log_append(
        self,
        domain: str = "",
        operation: str = "",
        title: str = "",
        extra_lines: list[str] | None = None,
    ) -> dict:
        """往操作日志追加一条语义记录。返回 `{domain, entry}`。"""
        name = self.resolve_domain(domain)
        if not operation:
            raise WikiError("operation 不能为空")
        lines = [f"## [{self._today()}] {operation} | {title}"]
        for line in extra_lines or []:
            lines.append(line)
        entry = "\n".join(lines) + "\n"
        self.append_log(name, entry)
        return {"domain": name, "entry": entry}
