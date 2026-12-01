"""Claude Code 侧的 MCP 接线。"""

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_mcp_json_registers_knowledge_server():
    data = json.loads((REPO / ".mcp.json").read_text(encoding="utf-8"))
    assert "knowledge" in data["mcpServers"]
    entry = data["mcpServers"]["knowledge"]
    assert entry["command"].endswith(".venv/Scripts/python.exe")
    assert entry["args"] == ["-m", "knowledge_server.server", "--root", "knowledge"]


def test_mcp_json_is_not_gitignored():
    """配置要被提交 —— 不然换个机器就接不上。"""
    import subprocess
    r = subprocess.run(["git", "check-ignore", ".mcp.json"], cwd=REPO,
                       capture_output=True, text=True)
    assert r.returncode != 0, ".mcp.json 被 .gitignore 忽略了"
