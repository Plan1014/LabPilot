"""知识库存储层 —— 全部写约束的唯一实现。

这个模块**不 import mcp**：MCP 工具层（server.py）和将来的管理页面 HTTP 层
都只调它，规则改一处两边同时生效（设计文档 §4.11）。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from knowledge_server.errors import WikiError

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

    # ---------- 读侧 ----------

    def search(self, domain: str = "", query: str = "", limit: int = 10) -> dict:
        """全文检索。query 为空时列出全部页。"""
        name = self.resolve_domain(domain)
        limit = max(1, min(int(limit), MAX_SEARCH_LIMIT))
        q = (query or "").strip()
        ql = q.lower()

        hits = []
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
        return {"domain": name, "hits": hits[:limit]}

    def read(self, domain: str = "", slug: str = "") -> dict:
        """读一页全文（含 frontmatter）与其链接关系。"""
        name = self.resolve_domain(domain)
        self._validate_slug(slug)
        path = self._page_path(name, slug)
        if not path.is_file():
            raise WikiError(f"页面不存在：{name}/{slug}")

        text = path.read_text(encoding="utf-8", errors="replace")
        fm = parse_frontmatter(text)
        body = _strip_frontmatter(text)
        existing = self._existing_slugs(name)

        links_out = sorted(s for s in existing if s != slug and self._mentions(body, s))
        links_in = sorted(
            other.stem
            for other in self._page_files(name)
            if other.stem != slug
            and self._mentions(_strip_frontmatter(other.read_text(encoding="utf-8", errors="replace")), slug)
        )

        return {
            "domain": name,
            "slug": slug,
            "title": fm.get("title") or slug,
            "topic": fm.get("topic") or "",
            "type": fm.get("type") or "",
            "body": text,
            "frontmatter": fm,
            "etag": self._etag(path),
            "links_out": links_out,
            "links_in": links_in,
        }
