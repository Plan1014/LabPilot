"""MCP 工具层 —— 薄适配 + 错误翻译 + 独立性。"""

import ast
from pathlib import Path

import pytest

from knowledge_server.errors import WikiError

REPO = Path(__file__).resolve().parents[1]
PKG = REPO / "knowledge_server"


@pytest.fixture
def store(tmp_path):
    from knowledge_server.storage import Store
    root = tmp_path / "knowledge"
    dom = root / "pdh"
    (dom / "wiki" / "pages").mkdir(parents=True)
    (dom / "raw").mkdir(parents=True)
    return Store([root]), dom


def _imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_no_module_imports_labpilot_src():
    """server 必须能脱离 LabPilot 独立启动。"""
    for f in PKG.glob("*.py"):
        for name in _imports_of(f):
            assert not name.startswith("src"), f"{f.name} import 了 {name}"
            assert name != "src"


def test_storage_does_not_import_mcp():
    """§4.11 的页面缝：storage 只能被复用，不能依赖 MCP。"""
    assert "mcp" not in _imports_of(PKG / "storage.py")


def test_tools_listed_are_the_six():
    import asyncio
    from knowledge_server.server import build_server
    server = build_server([])
    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} == {
        "wiki_search", "wiki_read", "wiki_write_page",
        "wiki_ingest_raw", "wiki_ingest_pdf", "wiki_log_append",
    }


def test_tools_declare_annotations():
    import asyncio
    from knowledge_server.server import build_server
    server = build_server([])
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert tools["wiki_search"].annotations.read_only_hint is True
    assert tools["wiki_read"].annotations.read_only_hint is True
    assert tools["wiki_write_page"].annotations.read_only_hint is False
    assert tools["wiki_ingest_raw"].annotations.destructive_hint is False


def test_wiki_search_tool_returns_dict(store):
    from knowledge_server.server import tool_functions
    st, dom = store
    (dom / "wiki" / "pages" / "p1.md").write_text(
        "---\ntitle: 误差信号\n---\n\n载波 100MHz\n", encoding="utf-8")
    out = tool_functions(st)["wiki_search"](domain="pdh", query="100MHz")
    assert out["hits"][0]["slug"] == "p1"


def test_wiki_read_tool_raises_tool_error_with_message(store):
    from mcp.server.mcpserver.exceptions import ToolError
    from knowledge_server.server import tool_functions
    st, _ = store
    with pytest.raises(ToolError) as exc:
        tool_functions(st)["wiki_read"](domain="pdh", slug="Bad-Slug")
    assert "slug" in str(exc.value)


def test_wiki_ingest_pdf_tool_error_is_tool_error(store, tmp_path):
    from mcp.server.mcpserver.exceptions import ToolError
    from knowledge_server.server import tool_functions
    st, _ = store
    with pytest.raises(ToolError):
        tool_functions(st)["wiki_ingest_pdf"](
            domain="pdh", slug="s1", path=str(tmp_path / "nope.pdf"))
