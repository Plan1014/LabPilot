"""mcp 和 pypdfium2 必须显式声明。

mcp 现在只是 litellm 的传递依赖 —— litellm 一变就 ImportError。
pypdfium2 是 PDF 提取的运行时依赖，不能只活在某台机器的 venv 里。
"""

import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_pyproject_declares_mcp_and_pypdfium2():
    data = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    deps = data["project"]["dependencies"]
    joined = " ".join(deps)
    assert "mcp>=" in joined, f"pyproject.toml 未显式声明 mcp：{deps}"
    assert "pypdfium2>=" in joined, f"pyproject.toml 未显式声明 pypdfium2：{deps}"


def test_requirements_txt_declares_mcp_and_pypdfium2():
    text = (REPO / "requirements.txt").read_text(encoding="utf-8")
    assert "mcp>=" in text
    assert "pypdfium2>=" in text
