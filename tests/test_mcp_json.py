"""Claude Code 侧的 MCP 接线，以及两侧知识库根目录的一致性。"""

import json
import os
import subprocess
import threading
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
    # 启动方式必须与 cwd 无关 —— 见下面两个测试。
    assert entry["command"] == "uv"
    args = entry["args"]
    assert args[:4] == ["run", "--no-sync", "python", "-c"]
    assert args[-2:] == ["--root", "knowledge"]


def test_mcp_json_bootstrap_inserts_the_project_root_on_sys_path():
    """`-c` 的引导代码必须把**绝对**的项目根放进 sys.path。

    `knowledge_server` 不在打包列表里（`packages = ["src"]`，`package = false`），
    所以只能靠 sys.path 找到它。而展开期的 `${CLAUDE_PROJECT_DIR:-.}` 会变成
    字面量 `.`（Claude Code 自己的环境里没有这个变量），相对路径在会话从子
    目录启动时会指错地方 —— 只有运行时从环境里取绝对值才靠得住。
    """
    data = _load_mcp_json()
    bootstrap = data["mcpServers"]["knowledge"]["args"][4]
    assert "sys.path.insert" in bootstrap
    assert "CLAUDE_PROJECT_DIR" in bootstrap


def test_mcp_json_bootstrap_finds_the_project_root_by_walking_up():
    """引导代码必须从 cwd 往上找 `.mcp.json`，不能只信 CLAUDE_PROJECT_DIR。

    实测（`claude mcp list`，会话从 `src/` 启动）：Claude Code 注入的
    `CLAUDE_PROJECT_DIR` 是**会话 cwd**（`…/LabPilot/src`），不是仓库根 ——
    所以拿它当项目根，会插错 sys.path，也把 `--root knowledge` 指到
    `src/knowledge`（另一个不存在的库）。
    `.mcp.json` 所在目录才是 Claude Code 认的项目根：它是往上找到
    `.mcp.json` 的那个目录，仓库根与它同目录（`knowledge_server/`、
    `knowledge/` 都在那儿）。
    """
    data = _load_mcp_json()
    bootstrap = data["mcpServers"]["knowledge"]["args"][4]
    assert ".mcp.json" in bootstrap, "引导代码没有往上找 .mcp.json"
    assert "parents" in bootstrap, "引导代码没有从 cwd 往上走"
    assert "KNOWLEDGE_PROJECT_ROOT" in bootstrap, "引导代码没把项目根告诉 server"


def test_resolve_root_prefers_the_bootstrap_project_root(monkeypatch):
    """引导代码认出的项目根优先于 CLAUDE_PROJECT_DIR。"""
    from knowledge_server.server import resolve_root
    monkeypatch.setenv("KNOWLEDGE_PROJECT_ROOT", str(REPO))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(REPO / "src"))
    assert resolve_root("knowledge") == REPO / "knowledge"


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


def test_mcp_json_has_no_expansion_time_relative_paths():
    """配置里不能有靠展开期变量拼出来的路径。

    Claude Code 展开 `${VAR:-default}` 时用的是**它自己**的环境，那里面没有
    `CLAUDE_PROJECT_DIR` —— 于是 `${CLAUDE_PROJECT_DIR:-.}` 会展开成字面量
    `.`，相对路径在会话从子目录启动时就指错地方。绝对路径只能**运行时**从
    进程环境里取（`CLAUDE_PROJECT_DIR` 是有文档保证会注入的），所以配置里
    不该出现任何展开期路径。
    """
    raw = MCP_JSON.read_text(encoding="utf-8")
    assert "${" not in raw, "配置里还有展开期变量 —— 展开时没有这个环境变量"


def _spawn_server(entry: dict, cwd: Path) -> subprocess.Popen:
    """按 `.mcp.json` 的写法起一个 server 进程（不过 shell，Claude Code 也是这样 spawn 的）。

    `CLAUDE_PROJECT_DIR` 给的是**会话 cwd**，跟 Claude Code 实测行为一致
    （它注入的是会话所在目录，不是仓库根）。
    """
    args = list(entry["args"])
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = str(cwd)
    for key, value in (entry.get("env") or {}).items():
        env[key] = value
    return subprocess.Popen(
        [entry["command"], *args],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", cwd=str(cwd), env=env,
    )


def _read_lines(proc: subprocess.Popen, count: int, timeout: float = 60) -> list[str]:
    lines: list[str] = []
    reader = threading.Thread(
        target=lambda: lines.extend([proc.stdout.readline() for _ in range(count)]))
    reader.daemon = True
    reader.start()
    reader.join(timeout=timeout)
    return lines


def test_knowledge_server_starts_from_a_subdirectory():
    """真按 `.mcp.json` 的写法起一次 server，cwd 放在仓库的**子目录**里。

    这是「接线真的能用」的承重测试。Claude Code 是在会话 cwd 里往上找
    `.mcp.json` 的，所以会话 cwd 必定在项目树内 —— 但它可能是任意深度
    的子目录，而 server 进程的 cwd 没有文档保证（实测就是会话 cwd）。
    所以启动方式不能依赖 cwd：解释器靠 `uv` 往上找项目，模块路径靠运行时
    从 `CLAUDE_PROJECT_DIR` 取绝对值。
    """
    data = _load_mcp_json()
    entry = data["mcpServers"]["knowledge"]
    subdir = REPO / "src"
    if not subdir.is_dir():
        pytest.skip(f"没有子目录可试：{subdir}")

    proc = _spawn_server(entry, subdir)
    try:
        proc.stdin.write(json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        }) + "\n")
        proc.stdin.flush()

        lines = _read_lines(proc, 1)
        if not lines:
            proc.kill()
            pytest.fail(f"server 没有回话（cwd={subdir}）：{proc.stderr.read()}")
        msg = json.loads(lines[0])
        assert msg["id"] == 1
        assert msg["result"]["serverInfo"]["name"] == "knowledge"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_knowledge_server_serves_the_repo_library_from_a_subdirectory():
    """从子目录起 server，接上的必须是仓库里那个库（不是 cwd 底下的另一个）。"""
    data = _load_mcp_json()
    entry = data["mcpServers"]["knowledge"]

    proc = _spawn_server(entry, REPO / "src")
    try:
        for msg in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "0"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "wiki_search", "arguments": {"query": ""}}},
        ]:
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()

        lines = _read_lines(proc, 2)
        assert len(lines) == 2, f"没等到两条回话：{proc.stderr.read()}"
        payload = json.loads(json.loads(lines[1])["result"]["content"][0]["text"])
        assert payload["domain"] == "pdh"
        assert payload["total"] >= 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
