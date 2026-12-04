from pathlib import Path

from src.style import STYLE_RULES


def test_style_rules_are_in_claude_md():
    """사양이 두 곳(CLAUDE.md, style.py)에 있으므로 글이 달라지면 바로 알 수 있게 한다."""
    md = Path("CLAUDE.md").read_text(encoding="utf-8")
    for rule in STYLE_RULES:
        assert rule in md, rule
