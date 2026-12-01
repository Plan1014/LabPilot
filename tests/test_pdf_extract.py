"""PDF → 页锚 markdown。

覆盖 nashsu/llm_wiki 的三条逻辑：页锚格式、抽不出文字的页留标记、提取串行化。
"""

import threading

import pytest

from knowledge_server.errors import WikiError
from knowledge_server.pdf_extract import (
    MAX_PDF_BYTES,
    build_raw_markdown,
    extract_pages,
)
from tests.pdf_fixture import write_minimal_pdf

pdfium = pytest.importorskip("pypdfium2")


def test_extract_pages_returns_text_per_page(tmp_path):
    pdf = write_minimal_pdf(tmp_path / "a.pdf", ["Hello Page One", "Hello Page Two"])
    pages = extract_pages(pdf)
    assert len(pages) == 2
    assert "Hello Page One" in pages[0]
    assert "Hello Page Two" in pages[1]


def test_build_raw_markdown_has_page_anchors_and_frontmatter(tmp_path):
    pdf = write_minimal_pdf(tmp_path / "a.pdf", ["Hello Page One", "Hello Page Two"])
    md, meta = build_raw_markdown(pdf, title="超稳激光")
    assert md.startswith("---")
    assert "title: 超稳激光" in md
    assert "pages: 2" in md
    assert meta["pages"] == 2
    assert len(meta["sha256"]) == 64
    assert "## Page 1" in md and "## Page 2" in md
    assert md.index("## Page 1") < md.index("## Page 2")


def test_page_text_is_preserved_verbatim(tmp_path):
    pdf = write_minimal_pdf(tmp_path / "a.pdf", ["载波频率 100MHz"])
    md, _ = build_raw_markdown(pdf)
    assert "载波频率 100MHz" in md


def test_empty_page_gets_marker(tmp_path):
    """抽不出文字的页（扫描图）留标记，不留空白页。"""
    pdf = write_minimal_pdf(tmp_path / "a.pdf", ["Hello", ""])
    md, _ = build_raw_markdown(pdf)
    assert "[此页无可提取文本]" in md


def test_missing_file_raises_wiki_error(tmp_path):
    with pytest.raises(WikiError):
        build_raw_markdown(tmp_path / "nope.pdf")


def test_non_pdf_suffix_raises_wiki_error(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("not a pdf", encoding="utf-8")
    with pytest.raises(WikiError):
        build_raw_markdown(p)


def test_oversized_pdf_rejected(tmp_path, monkeypatch):
    import knowledge_server.pdf_extract as mod
    p = tmp_path / "a.pdf"
    p.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setattr(mod, "MAX_PDF_BYTES", 4)
    with pytest.raises(WikiError):
        build_raw_markdown(p)


def test_broken_pdf_raises_wiki_error(tmp_path):
    p = tmp_path / "broken.pdf"
    p.write_bytes(b"this is not a pdf at all")
    with pytest.raises(WikiError):
        build_raw_markdown(p)


def test_concurrent_extractions_both_succeed(tmp_path):
    """pdfium 文档不是线程安全的 —— 提取必须串行化，两个并发调用都要对。"""
    pdf = write_minimal_pdf(tmp_path / "a.pdf", ["Hello Page One"])
    results = []
    errors = []

    def work():
        try:
            results.append(extract_pages(pdf))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(results) == 4
