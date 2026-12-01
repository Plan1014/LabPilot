"""storage 写侧：CAS、raw 只写一次、index 重建、log 追加、原子写。"""

import pytest

from knowledge_server.errors import WikiError
from knowledge_server.storage import Store

PAGE = "---\ntitle: T\ntopic: x\n---\n\n正文 100MHz\n"


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "knowledge"
    dom = root / "pdh"
    (dom / "wiki" / "pages").mkdir(parents=True)
    (dom / "raw").mkdir(parents=True)
    return Store([root]), dom


def test_write_page_creates_file_and_returns_etag(store):
    st, dom = store
    out = st.write_page(domain="pdh", slug="error-signal", body=PAGE)
    assert out["slug"] == "error-signal"
    assert len(out["etag"]) == 16
    assert (dom / "wiki" / "pages" / "error-signal.md").read_text(encoding="utf-8") == PAGE


def test_write_page_rejects_invalid_slug(store):
    st, _ = store
    with pytest.raises(WikiError):
        st.write_page(domain="pdh", slug="Error-Signal", body=PAGE)


def test_write_page_rejects_reserved_slug(store):
    st, _ = store
    with pytest.raises(WikiError):
        st.write_page(domain="pdh", slug="index", body=PAGE)


def test_update_without_etag_is_rejected(store):
    st, _ = store
    st.write_page(domain="pdh", slug="p1", body=PAGE)
    with pytest.raises(WikiError):
        st.write_page(domain="pdh", slug="p1", body=PAGE + "改了\n")


def test_update_with_wrong_etag_conflicts_and_reports_current(store):
    st, _ = store
    st.write_page(domain="pdh", slug="p1", body=PAGE)
    with pytest.raises(WikiError) as exc:
        st.write_page(domain="pdh", slug="p1", body=PAGE + "改了\n", etag="deadbeefdeadbeef")
    assert "deadbeefdeadbeef" in str(exc.value) or "etag" in str(exc.value).lower()


def test_update_with_correct_etag_succeeds(store):
    st, _ = store
    first = st.write_page(domain="pdh", slug="p1", body=PAGE)
    second = st.write_page(domain="pdh", slug="p1", body=PAGE + "改了\n", etag=first["etag"])
    assert second["etag"] != first["etag"]


def test_allow_overwrite_forces_and_leaves_trace(store):
    st, dom = store
    st.write_page(domain="pdh", slug="p1", body=PAGE)
    st.write_page(domain="pdh", slug="p1", body=PAGE + "改了\n", allow_overwrite=True)
    log = (dom / "wiki" / "log.md").read_text(encoding="utf-8")
    assert "Overwrite: forced" in log


def test_write_page_rebuilds_index(store):
    st, dom = store
    st.write_page(domain="pdh", slug="p1", body=PAGE)
    st.write_page(domain="pdh", slug="p2", body=PAGE.replace("T", "T2"))
    index = (dom / "wiki" / "index.md").read_text(encoding="utf-8")
    assert "p1" in index and "p2" in index


def test_write_page_appends_log(store):
    st, dom = store
    st.write_page(domain="pdh", slug="p1", body=PAGE)
    log = (dom / "wiki" / "log.md").read_text(encoding="utf-8")
    assert "write" in log and "p1" in log


def test_ingest_raw_creates_file_with_generated_frontmatter(store):
    st, dom = store
    out = st.ingest_raw(domain="pdh", slug="src1", content="原文内容", source="http://x/y")
    text = (dom / "raw" / "src1.md").read_text(encoding="utf-8")
    assert text.startswith("---")
    assert "source: http://x/y" in text
    assert "原文内容" in text
    assert out["path"].endswith("src1.md")


def test_ingest_raw_rejects_duplicate(store):
    st, _ = store
    st.ingest_raw(domain="pdh", slug="src1", content="a")
    with pytest.raises(WikiError):
        st.ingest_raw(domain="pdh", slug="src1", content="b")


def test_ingest_raw_with_frontmatter_content_stores_verbatim(store):
    st, dom = store
    content = "---\ntitle: 自带\n---\n\n正文\n"
    st.ingest_raw(domain="pdh", slug="src1", content=content)
    assert (dom / "raw" / "src1.md").read_text(encoding="utf-8") == content


def _ingest_pdf(store, pdf):
    st, _ = store
    return st.ingest_pdf(domain="pdh", slug="src1", path=str(pdf))


def test_ingest_pdf_creates_page_anchored_file(store, tmp_path):
    from tests.pdf_fixture import write_minimal_pdf
    pdf = write_minimal_pdf(tmp_path / "p.pdf", ["Hello Page One"])
    out = _ingest_pdf(store, pdf)
    text = (store[1] / "raw" / "src1.md").read_text(encoding="utf-8")
    assert "## Page 1" in text
    assert out["pages"] == 1


def test_ingest_pdf_rejects_duplicate(store, tmp_path):
    from tests.pdf_fixture import write_minimal_pdf
    pdf = write_minimal_pdf(tmp_path / "p.pdf", ["Hello Page One"])
    _ingest_pdf(store, pdf)
    with pytest.raises(WikiError):
        _ingest_pdf(store, pdf)


def test_log_append_format(store):
    st, dom = store
    out = st.log_append(domain="pdh", operation="query", title="查了 PDH 原理",
                        extra_lines=["- Found: 3 pages"])
    log = (dom / "wiki" / "log.md").read_text(encoding="utf-8")
    assert "query" in log and "查了 PDH 原理" in log
    assert "- Found: 3 pages" in log
    assert out["entry"].startswith("## ")


def test_atomic_write_leaves_no_temp_files(store):
    st, dom = store
    st.write_page(domain="pdh", slug="p1", body=PAGE)
    leftovers = [p.name for p in (dom / "wiki" / "pages").iterdir() if ".tmp" in p.name]
    assert leftovers == []
