"""同步 stdio MCP 客户端 —— 真起子进程，重点是 Windows 上不挂死。"""

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from src.agent.mcp_client import DEFAULT_TIMEOUT, McpStdioClient

REPO = Path(__file__).resolve().parents[1]

# 假 MCP server：回 initialize / tools/list，tools/call 按脚本化的方式回话。
# 用来把「协议层的怪情况」复现出来 —— 真的 knowledge_server 不会这么干。
_FAKE_SERVER = '''
import json, sys, time

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        out = {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "serverInfo": {"name": "fake", "version": "0"}}}
    elif method == "tools/list":
        out = {"jsonrpc": "2.0", "id": mid, "result": {"tools": []}}
    elif method == "tools/call":
        args = msg["params"].get("arguments") or {}
        mode = args.get("mode")
        if mode == "protocol-error":
            out = {"jsonrpc": "2.0", "id": mid, "error": {
                "code": -32601, "message": "Method not found: tools/call"}}
        elif mode == "stale-id":
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": 9999, "result": {
                "content": [{"type": "text", "text": "旧响应"}]}}) + "\\n")
            sys.stdout.flush()
            out = {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": "对的响应"}]}}
        else:
            # 回声：把参数原样回给调用方，并按 n 倒序延迟 —— 没有按 id 匹配时
            # 串包是必然的（先回的会被别的线程抢走）。
            n = args.get("n", 0)
            time.sleep(0.05 * (5 - n))
            out = {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": json.dumps(args, ensure_ascii=False)}]}}
    else:
        out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "no such method"}}
    sys.stdout.write(json.dumps(out) + "\\n")
    sys.stdout.flush()
'''


def _fake_client(tmp_path, timeout=15.0):
    script = tmp_path / "fake_mcp_server.py"
    script.write_text(_FAKE_SERVER, encoding="utf-8")
    return McpStdioClient([sys.executable, str(script)], cwd=REPO, timeout=timeout)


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


def test_jsonrpc_protocol_error_becomes_error_prefixed_string(tmp_path):
    """协议层错误（method not found 等）也必须以 'Error: ' 开头并带原因。

    曾经的结果是空串 —— 模型拿到一个没有原因的空白 tool_result。
    """
    client = _fake_client(tmp_path)
    try:
        out = client.call("wiki_search", {"mode": "protocol-error"})
    finally:
        client.close()
    assert out.startswith("Error: ")
    assert "Method not found" in out


def test_response_with_wrong_id_is_not_taken_as_ours(tmp_path):
    """_recv 必须按 id 匹配响应 —— 先到的旧响应不能被当成本次调用的结果。"""
    client = _fake_client(tmp_path)
    try:
        out = client.call("wiki_search", {"mode": "stale-id"})
    finally:
        client.close()
    assert out == "对的响应"


def test_concurrent_calls_do_not_cross_talk(tmp_path):
    """两个会话共用一个 client（模块级单例）→ 并发调用不能串包。

    串包的后果很重：会话 A 拿到会话 B 的知识页内容，B 一直等到超时。
    """
    client = _fake_client(tmp_path)
    try:
        client.call("wiki_search", {"warmup": True})      # 先把进程拉起来
        results = {}

        def worker(i):
            results[i] = client.call("wiki_search", {"n": i})

        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(worker, range(4)))
    finally:
        client.close()
    assert len(results) == 4
    for i, out in results.items():
        assert json.loads(out)["n"] == i, f"调用 {i} 拿到了别人的响应：{out!r}"
