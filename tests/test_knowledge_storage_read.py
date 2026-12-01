"""storage 读侧：领域解析、slug 校验、检索、读页、etag、反链。"""

import os
import time
from pathlib import Path

import pytest

from knowledge_server.errors import WikiError
from knowledge_server.storage import Store, parse_frontmatter


def _make_domain(root: Path, name: str) -> Path:
    dom = root / name
    (dom / "wiki" / "pages").mkdir(parents=True)
    (dom / "raw").mkdir(parents=True)
    return dom


def _write_page(dom: Path, slug: str, body: str) -> Path:
    p = dom / "wiki" / "pages" / f"{slug}.md"
    p.write_text(body, encoding="utf-8")
    return p


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "knowledge"
    dom = _make_domain(root, "pdh")
    _write_page(dom, "error-signal", (
        "---\n"
        "title: 误差信号\n"
        "topic: locking-theory\n"
        "type: principle\n"
        "updated: 2026-12-01\n"
        "---\n\n"
        "# 误差信号\n\nPDH 用相位调制产生 error signal，载波频率 100MHz。\n"
    ))
    _write_page(dom, "pid-tuning", (
        "---\n"
        "title: PID 整定\n"
        "topic: pid-tuning\n"
        "type: principle\n"
        "---\n\n"
        "# PID 整定\n\n见 error-signal 页。带宽上限 10kHz。\n"
    ))
    return Store([root]), dom


def test_search_empty_query_lists_all_pages(store):
    st, _ = store
    hits = st.search(domain="pdh", query="")["hits"]
    assert {h["slug"] for h in hits} == {"error-signal", "pid-tuning"}


def test_search_matches_body_case_insensitive(store):
    st, _ = store
    hits = st.search(domain="pdh", query="100MHz")["hits"]
    assert [h["slug"] for h in hits] == ["error-signal"]
    hits = st.search(domain="pdh", query="100mhz")["hits"]
    assert [h["slug"] for h in hits] == ["error-signal"]


def test_search_title_scores_higher_than_body(store):
    st, _ = store
    hits = st.search(domain="pdh", query="误差信号")["hits"]
    assert hits[0]["slug"] == "error-signal"
    assert hits[0]["score"] > 0


def test_search_hit_has_snippets(store):
    st, _ = store
    hit = st.search(domain="pdh", query="载波频率")["hits"][0]
    assert hit["snippets"], "命中必须带上下文片段"
    assert any("载波频率" in s for s in hit["snippets"])


def test_search_respects_limit(store):
    st, _ = store
    hits = st.search(domain="pdh", query="error", limit=1)["hits"]
    assert len(hits) == 1


def test_search_empty_query_lists_every_page_regardless_of_limit(store):
    """spec §4.3：query 传空串 = 列出全部页。

    limit 只在有检索词时生效 —— 列不全的 inventory 等于没有 inventory：
    agent 会据此断言「库里就这几页」，然后不再往下查。
    """
    st, _ = store
    hits = st.search(domain="pdh", query="", limit=1)["hits"]
    assert {h["slug"] for h in hits} == {"error-signal", "pid-tuning"}


def test_search_empty_query_is_not_truncated_by_default_limit(tmp_path):
    """默认 limit=10 也不能把空 query 的清单截断。"""
    root = tmp_path / "knowledge"
    dom = _make_domain(root, "pdh")
    for i in range(12):
        _write_page(dom, f"p{i:02d}", "---\ntitle: T\n---\n\n正文\n")
    st = Store([root])
    hits = st.search(domain="pdh", query="")["hits"]
    assert len(hits) == 12


def test_search_with_non_integer_limit_raises_wiki_error(store):
    """limit 传错类型要说人话，不能抛裸 ValueError（会被 SDK 掩盖成没原因的失败）。"""
    st, _ = store
    with pytest.raises(WikiError):
        st.search(domain="pdh", query="x", limit="abc")


def test_read_returns_body_frontmatter_and_etag(store):
    st, _ = store
    out = st.read(domain="pdh", slug="error-signal")
    assert out["title"] == "误差信号"
    assert out["topic"] == "locking-theory"
    assert out["type"] == "principle"
    assert out["frontmatter"]["title"] == "误差信号"
    assert out["body"].startswith("---")
    assert "100MHz" in out["body"]
    assert len(out["etag"]) == 16


def test_read_etag_is_content_based_not_mtime(store):
    """mtime 变了但内容没变 → etag 不变（否则 git checkout 会误报冲突）。"""
    st, dom = store
    before = st.read(domain="pdh", slug="error-signal")["etag"]
    p = dom / "wiki" / "pages" / "error-signal.md"
    os.utime(p, (time.time() + 100, time.time() + 100))
    after = st.read(domain="pdh", slug="error-signal")["etag"]
    assert before == after


def test_read_links_out_and_in(store):
    st, _ = store
    pid = st.read(domain="pdh", slug="pid-tuning")
    assert "error-signal" in pid["links_out"]
    err = st.read(domain="pdh", slug="error-signal")
    assert "pid-tuning" in err["links_in"]


def test_read_unknown_slug_raises(store):
    st, _ = store
    with pytest.raises(WikiError):
        st.read(domain="pdh", slug="no-such-page")


@pytest.mark.parametrize("slug", ["Error-Signal", "error_signal", "e", "a" * 65, "..", "a--b", ""])
def test_invalid_slug_rejected(store, slug):
    st, _ = store
    with pytest.raises(WikiError):
        st.read(domain="pdh", slug=slug)


@pytest.mark.parametrize("slug", ["index", "log"])
def test_reserved_slug_rejected(store, slug):
    st, _ = store
    with pytest.raises(WikiError):
        st.read(domain="pdh", slug=slug)


def test_unknown_domain_raises(store):
    st, _ = store
    with pytest.raises(WikiError):
        st.read(domain="nosuch", slug="error-signal")


def test_multiple_domains_without_domain_raises(tmp_path):
    root = tmp_path / "knowledge"
    _make_domain(root, "pdh")
    _make_domain(root, "phase-noise")
    st = Store([root])
    assert sorted(st.list_domains()) == ["pdh", "phase-noise"]
    with pytest.raises(WikiError) as exc:
        st.read(domain="", slug="x")
    assert "pdh" in str(exc.value) and "phase-noise" in str(exc.value)


def test_single_domain_omitted_domain_uses_it(store):
    st, _ = store
    assert st.read(domain="", slug="error-signal")["domain"] == "pdh"


def test_read_rejects_symlink_escape(tmp_path):
    """页文件是指向库外的符号链接 → 拒绝（不能顺着链接读到别处去）。"""
    root = tmp_path / "knowledge"
    dom = _make_domain(root, "pdh")
    outside = tmp_path / "outside.md"
    outside.write_text("secret", encoding="utf-8")
    link = dom / "wiki" / "pages" / "leak.md"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("本机不允许建符号链接")
    st = Store([root])
    with pytest.raises(WikiError):
        st.read(domain="pdh", slug="leak")


def test_parse_frontmatter_handles_missing_and_lists():
    assert parse_frontmatter("no frontmatter here") == {}
    fm = parse_frontmatter("---\ntitle: T\ntags: [a, b]\n---\n\nbody")
    assert fm["title"] == "T"
    assert fm["tags"] == ["a", "b"]
