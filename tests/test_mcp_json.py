"""Claude Code 侧的 MCP 接线，以及两侧知识库根目录的一致性。"""

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MCP_JSON = REPO / ".mcp.json"


def _load_mcp_json() -> dict:
    if not MCP_JSON.exists():
        pytest.skip("`.mcp.json` 没有提交到版本库（需要用户显式批准才能提交）")
    return json.loads(MCP_JSON.read_text(encoding="utf-8"))


def test_mcp_json_registers_knowledge_server():
    data = _load_mcp_json()
    assert "knowledge" in data["mcpServers"]
    entry = data["mcpServers"]["knowledge"]
    assert entry["command"].endswith(".venv/Scripts/python.exe")
    args = entry["args"]
    assert args[:3] == ["-m", "knowledge_server.server", "--root"]


def test_mcp_json_root_resolves_to_the_project_knowledge_dir(monkeypatch):
    """相对 root 由 server 按 CLAUDE_PROJECT_DIR 解析，不是按进程 cwd。

    Claude Code 会把项目根注入被拉起的 server 进程的环境里
    （`CLAUDE_PROJECT_DIR`），这是有文档保证的；server 进程的 cwd 没有。
    """
    from knowledge_server.server import resolve_root
    data = _load_mcp_json()
    args = data["mcpServers"]["knowledge"]["args"]
    raw = args[args.index("--root") + 1]
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(REPO))
    assert resolve_root(raw) == REPO / "knowledge"


def test_resolve_root_does_not_depend_on_process_cwd(tmp_path, monkeypatch):
    from knowledge_server.server import resolve_root
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(REPO))
    monkeypatch.chdir(tmp_path)
    assert resolve_root("knowledge") == REPO / "knowledge"
    assert resolve_root(str(REPO / "knowledge")) == REPO / "knowledge"


def test_mcp_json_is_not_gitignored():
    """配置要被提交 —— 不然换个机器就接不上。"""
    import subprocess
    r = subprocess.run(["git", "check-ignore", ".mcp.json"], cwd=REPO,
                       capture_output=True, text=True)
    assert r.returncode != 0, ".mcp.json 被 .gitignore 忽略了"


def test_repo_root_is_derived_from_source_not_cwd(monkeypatch, tmp_path):
    """仓库根从源码位置推导，不看进程 cwd。"""
    from src.agent import paths
    monkeypatch.setattr(paths, "WORKDIR", tmp_path)      # 模拟「从别的目录启动」
    assert paths.repo_root() == REPO


def test_both_writers_resolve_to_the_same_knowledge_root():
    """Claude Code 侧与主 agent 侧必须指向同一个库。

    Claude Code 侧：`${CLAUDE_PROJECT_DIR}/knowledge`（.mcp.json 所在目录）。
    主 agent 侧：`repo_root()/knowledge`。两边都得是仓库根下的 knowledge/。
    """
    from src.agent.mcp_client import KB_ROOT
    from src.agent.paths import repo_root
    assert repo_root() == REPO
    assert KB_ROOT == REPO / "knowledge"
