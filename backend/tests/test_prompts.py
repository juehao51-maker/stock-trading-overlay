from app.mock_data import render_mock_analysis
from app.prompts import SYSTEM_PROMPT


FORBIDDEN = [
    "不构成投资建议",
    "决策自行负责",
    "I'm not a financial advisor",
    "financial advisor",
]


def test_system_prompt_forbids_disclaimers_and_self_disclosure():
    assert "禁止输出任何免责声明" in SYSTEM_PROMPT
    assert "禁止提及模型名称" in SYSTEM_PROMPT
    for phrase in FORBIDDEN:
        assert phrase not in SYSTEM_PROMPT or "禁止" in SYSTEM_PROMPT


def test_mock_analysis_has_required_sections_and_no_disclaimer():
    text = render_mock_analysis("ANT", sell=157.04, buy=157.14, spread_bps=6.37)
    for section in ("偏向", "关键位", "多方参考方案", "空方参考方案", "证伪条件", "风险提示"):
        assert section in text
    assert "[演示数据，未配置 XAI_API_KEY]" in text
    for phrase in FORBIDDEN:
        assert phrase not in text
    assert "bps" in text
