"""PDF 文本提取 —— 产出带页锚的 markdown。

抄 nashsu/llm_wiki 的三条逻辑（设计文档 §4.10）：
1. `## Page N` 页锚 —— 让「这个数字在哪一页」可查；
2. 提取串行化 —— pdfium 文档不是线程安全的，一把模块级锁；
3. 抽不出文字的页留 `[此页无可提取文本]` 标记，不留空白页。

不抄它的图片管线、缓存层和 DLL 查找（那些是它把 PDF 留在 raw/ 里的后果）。
"""

from __future__ import annotations

import datetime
import hashlib
import threading
from pathlib import Path

from knowledge_server.errors import WikiError

MAX_PDF_BYTES = 200 * 1024 * 1024
PAGE_MARKER = "[此页无可提取文本]"

# pdfium 的 PdfDocument 不是线程安全的 —— 同一时刻只允许一个提取。
_PDF_LOCK = threading.Lock()


def _pdfium_version() -> str:
    """pypdfium2 版本号。5.x 没有 `V_PYPDFIUM2` 常量，版本在 `version.PYPDFIUM_INFO`。"""
    try:
        import pypdfium2
    except ImportError:  # pragma: no cover
        return "pypdfium2"
    info = getattr(getattr(pypdfium2, "version", None), "PYPDFIUM_INFO", None)
    if info:
        return f"pypdfium2 {info}"
    legacy = getattr(pypdfium2, "V_PYPDFIUM2", None)
    if legacy:
        return f"pypdfium2 {legacy}"
    return "pypdfium2"


def _extract_page_text(page) -> str:
    """取一页的文本。取不到就返回空串（不要因为一页坏掉就整篇失败）。"""
    try:
        textpage = page.get_textpage()
        if hasattr(textpage, "get_text_range"):
            text = textpage.get_text_range()
        else:  # pragma: no cover —— 老 API 兜底
            text = textpage.get_text_bounded(0, 0, page.get_width(), page.get_height())
        return (text or "").rstrip()
    except Exception:
        return ""


def extract_pages(path: str | Path) -> list[str]:
    """提取 PDF 每页的文本。第 i 项是第 i+1 页；抽不出文字的页是空串。"""
    p = Path(path)
    if not p.is_file():
        raise WikiError(f"PDF 不存在：{p}")
    if p.suffix.lower() != ".pdf":
        raise WikiError(f"只支持 PDF 文件，收到 {p.name}")
    size = p.stat().st_size
    if size > MAX_PDF_BYTES:
        raise WikiError(f"PDF 太大（{size} 字节，上限 {MAX_PDF_BYTES}）")

    try:
        import pypdfium2
    except ImportError:
        raise WikiError("未安装 pypdfium2，无法提取 PDF") from None

    with _PDF_LOCK:
        try:
            # 空口令：多数「禁止复制」的论文 PDF 就是空用户口令 + 权限口令。
            doc = pypdfium2.PdfDocument(str(p), password="")
        except Exception:
            raise WikiError(
                f"无法打开 PDF（可能需要口令或文件已损坏）：{p}"
            ) from None
        try:
            pages: list[str] = []
            for i in range(len(doc)):
                pages.append(_extract_page_text(doc[i]))
        finally:
            try:
                doc.close()
            except Exception:  # pragma: no cover
                pass
    return pages


def _yaml_value(value: str) -> str:
    """frontmatter 值的转义：含换行或冒号就用双引号包起来。"""
    if value == "":
        return '""'
    if "\n" in value or ":" in value or '"' in value:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        escaped = escaped.replace("\n", "\\n")
        return f'"{escaped}"'
    return value


def build_raw_markdown(
    path: str | Path,
    title: str | None = None,
    published: str | None = None,
) -> tuple[str, dict]:
    """把 PDF 变成带页锚的 raw markdown。返回 `(完整内容, 元信息)`。"""
    p = Path(path)
    pages = extract_pages(p)
    data = p.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    size = len(data)
    extracted_by = _pdfium_version()

    frontmatter = "\n".join([
        "---",
        f"title: {_yaml_value(title if title else p.stem)}",
        f"source: {_yaml_value(str(p.resolve()))}",
        f"source_sha256: {sha256}",
        f"source_bytes: {size}",
        f"pages: {len(pages)}",
        f"extracted_by: {_yaml_value(extracted_by)}",
        f"extracted_at: {datetime.date.today().isoformat()}",
        f"published: {_yaml_value(published or '')}",
        "---",
    ])

    body_parts = [frontmatter, ""]
    for n, text in enumerate(pages, start=1):
        body_parts.append(f"## Page {n}")
        body_parts.append("")
        body_parts.append(text if text else PAGE_MARKER)
        body_parts.append("")

    markdown = "\n".join(body_parts).rstrip() + "\n"
    meta = {
        "pages": len(pages),
        "sha256": sha256,
        "bytes": size,
        "extracted_by": extracted_by,
    }
    return markdown, meta
