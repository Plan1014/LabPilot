"""storage 写侧：CAS、raw 只写一次、index 重建、log 追加、原子写。"""

from concurrent.futures import ThreadPoolExecutor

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


# --- 并发（MCP SDK 对 tools/call 是并发分发的）---


def _concurrent(store, fn, n=6):
    """并发跑 fn(i) → 返回每个线程的结果（异常也当结果收回来）。"""
    st, _ = store

    def attempt(i):
        try:
            return ("ok", fn(st, i))
        except WikiError as exc:
            return ("wiki_error", exc)
        except Exception as exc:          # 裸 OSError 等 —— 不该漏出来
            return ("raw_error", exc)

    with ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(attempt, range(n)))


def test_concurrent_writes_to_different_slugs_all_succeed(store):
    """两个线程写不同页：都要成功。

    曾经的 bug：临时文件名只带 pid → 两个线程的 index 重建撞在同一个
    `.index.md.tmp-<pid>` 上，两次写一起失败。
    """
    st, dom = store
    results = _concurrent(store, lambda s, i: s.write_page(
        domain="pdh", slug=f"p{i:02d}", body=PAGE))
    bad = [r for r in results if r[0] != "ok"]
    assert bad == [], f"并发写不同 slug 竟然失败了：{bad}"
    for i in range(len(results)):
        assert (dom / "wiki" / "pages" / f"p{i:02d}.md").is_file()


def test_concurrent_writes_to_same_slug_never_leak_raw_oserror(store):
    """两个线程写同一页：可以都成功（弱 CAS），但失败必须是带原因的 WikiError。"""
    def attempt(st, i):
        return st.write_page(domain="pdh", slug="same", body=PAGE + f"版本{i}\n")

    results = _concurrent(store, attempt)
    for kind, payload in results:
        assert kind != "raw_error", f"泄漏了裸异常：{payload!r}"
        if kind == "wiki_error":
            assert str(payload).strip(), "WikiError 必须带原因"


def test_write_failure_is_reported_as_wiki_error_with_reason(store):
    """写不动了（目标是目录）→ 必须报 WikiError 并说清原因，不能是裸 OSError。

    裸 OSError 会被 server 层漏过去，最后变成 SDK 掩盖后的
    "Error executing tool <name>" —— 模型看不到原因。
    """
    st, dom = store
    (dom / "wiki" / "pages" / "p1.md").mkdir()      # 目标是目录，写不进去
    with pytest.raises(WikiError) as exc:
        st.write_page(domain="pdh", slug="p1", body=PAGE)
    assert "失败" in str(exc.value)


def test_concurrent_ingest_raw_same_slug_has_exactly_one_winner(store):
    """raw 不可变：并发摄入同一素材，只有一个人成功，文件内容不交叉污染。"""
    st, dom = store

    def attempt(s, i):
        return s.ingest_raw(domain="pdh", slug="src1", content=f"原文{i}\n")

    results = _concurrent(store, attempt)
    oks = [r for r in results if r[0] == "ok"]
    assert len(oks) == 1, f"应当只有一个人成功，实际 {len(oks)} 个"
    for kind, payload in results:
        assert kind != "raw_error", f"泄漏了裸异常：{payload!r}"
        if kind == "wiki_error":
            assert "不能覆盖" in str(payload)
    text = (dom / "raw" / "src1.md").read_text(encoding="utf-8")
    assert text.count("原文") == 1, "raw 文件被交叉污染了"


def test_ingest_pdf_log_records_source_path(store, tmp_path):
    """摄入的源文件要留在日志里 —— 出了事要查得到（I5 的可追溯性底线）。"""
    from tests.pdf_fixture import write_minimal_pdf
    st, dom = store
    pdf = write_minimal_pdf(tmp_path / "p.pdf", ["Hello Page One"])
    st.ingest_pdf(domain="pdh", slug="src1", path=str(pdf))
    log = (dom / "wiki" / "log.md").read_text(encoding="utf-8")
    assert "Source:" in log
    assert str(pdf) in log
