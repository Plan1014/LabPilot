"""加密 PDF + 空口令 —— Review Focus 第 1 条的自动化回归。

用户的种子论文就是这种文件（/V 4 /R 4，用户口令为空、权限口令才设）。
以前这条只有人工验证兜着：现在有一份真加密的 fixture 钉住它。
"""

import pytest

from knowledge_server.pdf_extract import build_raw_markdown, extract_pages
from tests.pdf_encrypted_fixture import write_encrypted_pdf

pdfium = pytest.importorskip("pypdfium2")


def test_encrypted_pdf_is_really_encrypted(tmp_path):
    """fixture 必须是真的加密 —— 别的口令打不开，否则下面的测试都是空转。"""
    pdf = write_encrypted_pdf(tmp_path / "enc.pdf", ["Secret Page"])
    with pytest.raises(Exception):
        pdfium.PdfDocument(str(pdf), password="wrong-password")


def test_encrypted_pdf_opens_with_empty_password(tmp_path):
    pdf = write_encrypted_pdf(tmp_path / "enc.pdf", ["Secret Page One", "Secret Page Two"])
    pages = extract_pages(pdf)
    assert len(pages) == 2
    assert "Secret Page One" in pages[0]
    assert "Secret Page Two" in pages[1]


def test_extract_pages_opens_with_empty_password(tmp_path, monkeypatch):
    """承重纪律：必须以空口令打开 —— 多数「禁止复制」的论文就是空用户口令。"""
    seen = {}
    real = pdfium.PdfDocument

    def spy(path, password=None, **kw):
        seen["password"] = password
        return real(path, password=password, **kw)

    monkeypatch.setattr(pdfium, "PdfDocument", spy)
    pdf = write_encrypted_pdf(tmp_path / "enc.pdf", ["Secret Page"])
    extract_pages(pdf)
    assert seen.get("password") == ""


def test_encrypted_pdf_page_anchors_and_frontmatter(tmp_path):
    pdf = write_encrypted_pdf(tmp_path / "enc.pdf", ["Encrypted Page"])
    md, meta = build_raw_markdown(pdf, title="加密论文")
    assert "## Page 1" in md
    assert "Encrypted Page" in md
    assert meta["pages"] == 1


def test_ingest_encrypted_pdf_into_storage(tmp_path):
    """整条摄入路径走一遍加密文件。"""
    from knowledge_server.storage import Store
    root = tmp_path / "knowledge"
    dom = root / "pdh"
    (dom / "wiki" / "pages").mkdir(parents=True)
    (dom / "raw").mkdir(parents=True)
    pdf = write_encrypted_pdf(tmp_path / "enc.pdf", ["Encrypted Page One"])
    st = Store([root])
    out = st.ingest_pdf(domain="pdh", slug="enc-src", path=str(pdf))
    text = (dom / "raw" / "enc-src.md").read_text(encoding="utf-8")
    assert "## Page 1" in text
    assert "Encrypted Page One" in text
    assert out["pages"] == 1
