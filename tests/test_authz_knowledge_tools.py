"""知识库工具的闸门 —— L0 确定性放行，判官与人工都不下场。

理由：知识库写操作的约束是结构性的（路径沙箱 + slug 校验 + etag CAS +
raw 只写一次），全在 MCP server 里。判官看不到这些约束，只会一律 escalate。
"""

import pytest

from src.agent import paths
from src.agent.authz import authorize, ledger, rules
from src.agent.authz import judge as judge_module

KNOWLEDGE_TOOLS = [
    "wiki_search", "wiki_read", "wiki_write_page",
    "wiki_ingest_raw", "wiki_ingest_pdf", "wiki_log_append",
]


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "WORKDIR", tmp_path)
    monkeypatch.setattr(rules, "SKILLS_DIR", tmp_path / "skills")
    (tmp_path / "src").mkdir()
    (tmp_path / "tmp").mkdir()
    (tmp_path / "data").mkdir()
    ledger.reset_session_grants()      # 清掉别的测试留下的授权，避免 L0 台账抢先命中
    yield tmp_path
    ledger.reset_session_grants()


@pytest.fixture
def no_judge(monkeypatch):
    def _no_judge(*a, **k):
        raise AssertionError("知识库工具不该调判官")
    monkeypatch.setattr(judge_module, "judge", _no_judge)


@pytest.mark.parametrize("tool_name", KNOWLEDGE_TOOLS)
def test_knowledge_tools_are_l0_whitelisted(tool_name):
    ok, rule = rules.is_l0_whitelisted(tool_name, {"domain": "pdh"})
    assert ok is True
    assert rule == "mcp_knowledge_tool"


@pytest.mark.parametrize("tool_name", KNOWLEDGE_TOOLS)
def test_knowledge_tools_allowed_in_auto_mode_without_judge(tool_name, workdir, no_judge):
    v = authorize(tool_name, {"domain": "pdh", "slug": "x"}, mode="auto")
    assert v.decision == "allow"
    assert v.layer == "L0"


@pytest.mark.parametrize("tool_name", KNOWLEDGE_TOOLS)
def test_knowledge_tools_allowed_in_manual_mode(tool_name, workdir, no_judge):
    v = authorize(tool_name, {"domain": "pdh", "slug": "x"}, mode="manual")
    assert v.decision == "allow"
    assert v.layer == "L0"


def test_l1_still_denies_known_write_targets(workdir):
    """放行知识库工具不影响 L1 对 write_file 的硬拒。"""
    reason = rules.find_denied_write_target("write_file", {"path": "src/x.py"})
    assert reason is not None


def test_unrelated_tool_still_not_whitelisted(workdir):
    ok, rule = rules.is_l0_whitelisted("some_unknown_tool", {})
    assert ok is False
