"""同步 stdio MCP 客户端 —— 真起子进程，重点是 Windows 上不挂死。"""

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.agent.mcp_client import DEFAULT_TIMEOUT, McpStdioClient

REPO = Path(__file__).resolve().parents[1]


def _server_argv(root: Path) -> list[str]:
    return [sys.executable, "-m", "knowledge_server.server", "--root", str(root)]


@pytest.fixture
def kb(tmp_path):
    root = tmp_path / "knowledge"
    dom = root / "pdh"
    (dom / "wiki" / "pages").mkdir(parents=True)
    (dom / "raw").mkdir(parents=True)
    return root, dom


def test_call_search_returns_json_text(kb):
    root, dom = kb
    (dom / "wiki" / "pages" / "p1.md").write_text(
        "---\ntitle: 误差信号\n---\n\n载波 100MHz\n", encoding="utf-8")
    client = McpStdioClient(_server_argv(root), cwd=REPO)
    try:
        out = client.call("wiki_search", {"domain": "pdh", "query": "100MHz"})
    finally:
        client.close()
    data = json.loads(out)
    assert data["hits"][0]["slug"] == "p1"


def test_call_tool_error_becomes_error_prefixed_string(kb):
    """MCP 原生错误串不以 'Error:' 开头 —— 客户端必须改写，否则 is_failure_result 认不出。"""
    root, dom = kb
    client = McpStdioClient(_server_argv(root), cwd=REPO)
    try:
        out = client.call("wiki_read", {"domain": "pdh", "slug": "Bad-Slug"})
    finally:
        client.close()
    assert out.startswith("Error: ")
    assert "slug" in out


def test_missing_server_returns_error_string_not_exception():
    client = McpStdioClient(["definitely-not-a-real-binary-xyz"], cwd=REPO)
    try:
        out = client.call("wiki_search", {"query": "x"})
    finally:
        client.close()
    assert out.startswith("Error: ")


def test_silent_server_times_out_instead_of_hanging(tmp_path):
    """server 活着但不回话 —— 必须在超时内返回错误串，不挂死 agent 轮次。"""
    silent = tmp_path / "silent.py"
    silent.write_text("import sys\nsys.stdin.readline()\n", encoding="utf-8")
    client = McpStdioClient([sys.executable, str(silent)], cwd=REPO, timeout=2.0)
    try:
        start = time.monotonic()
        out = client.call("wiki_search", {"query": "x"})
        elapsed = time.monotonic() - start
    finally:
        client.close()
    assert out.startswith("Error: ")
    assert elapsed < 20, "超时必须生效"


def test_client_restarts_after_process_death(kb):
    root, dom = kb
    client = McpStdioClient(_server_argv(root), cwd=REPO)
    try:
        first = client.call("wiki_search", {"domain": "pdh", "query": ""})
        assert json.loads(first)["hits"] == []
        client._proc.kill()          # 模拟进程死亡
        client._proc.wait(timeout=10)
        second = client.call("wiki_search", {"domain": "pdh", "query": ""})
        assert json.loads(second)["hits"] == []
    finally:
        client.close()


def test_knowledge_tools_are_registered():
    from src.agent.mcp_client import KNOWLEDGE_TOOLS
    assert {t.name for t in KNOWLEDGE_TOOLS} == {
        "wiki_search", "wiki_read", "wiki_write_page",
        "wiki_ingest_raw", "wiki_ingest_pdf", "wiki_log_append",
    }


def test_tools_list_contains_knowledge_tools():
    from src.agent.tools import TOOLS
    names = {getattr(t, "name", None) for t in TOOLS}
    assert "wiki_search" in names
    assert "wiki_write_page" in names


def test_error_string_is_recognized_as_failure():
    from src.agent.tools import is_failure_result
    assert is_failure_result("Error: 知识库服务超时")
