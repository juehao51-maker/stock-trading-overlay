"""Contradiction checks, using the real IREN analysis and candles of 2026-12-24."""

from app.mock_data import render_mock_analysis
from app.prompts import SYSTEM_PROMPT, SYSTEM_PROMPT_NO_KLINE
from app.verifier import check_consistency, stated_bias, verify_plans

MID, ATR = 13.73, 1.6512
DAILY = {"atr14": ATR, "sma50": 18.3358, "vol_ratio_20d": 0.81}
LEVELS = {
    "5日高点": 14.774, "5日低点": 11.84, "20日高点": 17.17, "20日低点": 11.07, "SMA20": 13.665,
    "SMA50": 18.3358, "前收": 12.65, "当日高点": 13.96, "当日低点": 12.42, "VWAP": 13.5054,
}
IREN = """1. 偏向
   - 偏多 55% / 震荡 30% / 偏空 15%
   - 依据：SMA20 13.66位于中间价13.73附近，5日涨4.17%、20日涨6.93%，量比0.81显示温和承接
2. 关键位
   - 支撑：13.66（SMA20），12.90（现价-0.5×ATR），12.65（前收）
   - 阻力：13.96（当日高点），14.14（现价+0.25×ATR），14.56（现价+0.5×ATR）
   - 失效位：11.84（5日低点），17.17（20日高点）
3. 多方参考方案
   - 入场：13.96（当日高点突破）
   - 止损：12.73（入场-0.75×ATR）
   - 目标：15.38（现价+1×ATR）
4. 空方参考方案
   - 入场：13.32（现价-0.25×ATR）
   - 止损：14.56（入场+1×ATR）
   - 目标：11.84（5日低点）
5. 证伪条件
   - 收盘跌破13.66且放量，结构转为偏空
6. 风险提示
   - 当前点差29.13 bps
"""


def check(text, daily=DAILY, levels=LEVELS, short_session=True, mid=MID):
    return check_consistency(text, verify_plans(text, mid, 0.04, ATR), mid, daily, levels, short_session)


def test_the_real_iren_analysis_is_flagged():
    assert check(IREN) == [
        "偏多却没提 SMA50 18.34：现价低 25%，属偏空信息",
        "量比 0.81（低于平均，当日为短交易日）不能说明有承接",
        "证伪位 13.66 离现价仅 0.04×ATR，正常波动就会触发",
        "证伪位 13.66 与多方止损 12.73 矛盾：判断已失效，方案仍在持有",
        "多方目标 15.38 之前漏了阻力：5日高点 14.77",
        "空方目标 11.84 之前漏了支撑：当日低点 12.42",
    ]


def test_a_corrected_analysis_is_clean():
    text = (
        IREN.replace("偏多 55% / 震荡 30% / 偏空 15%", "偏多")
        .replace("量比0.81显示温和承接", "量比0.81未见放量\n   - 反面依据：现价低于 SMA50 18.34 约 25%")
        .replace("14.56（现价+0.5×ATR）\n", "14.77（5日高点）\n")
        .replace("12.65（前收）", "12.65（前收），12.42（当日低点）")
        .replace("收盘跌破13.66且放量，结构转为偏空", "多方：跌破 12.73；空方：站上：14.56，连续 2 日，涨幅 5.5%")
    )
    assert check(text) == []


def test_sma50_is_only_flagged_when_it_contradicts_the_bias():
    bearish = IREN.replace("偏多 55% / 震荡 30% / 偏空 15%", "偏空")
    assert not any("SMA50" in w for w in check(bearish))
    assert any(w.startswith("震荡却没提 SMA50") for w in check(IREN.replace("偏多 55%", "偏多 10%")))
    assert not any("SMA50" in w for w in check(IREN, daily={**DAILY, "sma50": 14.0}))
    assert not any("SMA50" in w for w in check(IREN, daily={**DAILY, "sma50": None}))


def test_volume_and_integer_falsifier():
    assert not any("量比" in w for w in check(IREN, daily={**DAILY, "vol_ratio_20d": 1.8}, short_session=False))
    assert any("短交易日" in w for w in check(IREN, daily={**DAILY, "vol_ratio_20d": 1.8}))
    assert any("证伪位 14.00 离现价仅" in w for w in check(IREN.replace("跌破13.66", "站上 14")))


def test_target_closer_than_the_stop_is_flagged():
    near = verify_plans(IREN.replace("15.38（现价+1×ATR）", "14.77（5日高点）"), MID, 0.04, ATR)["long"]
    assert near["rr"] == 0.66 and near["warnings"] == ["目标比止损近（盈亏比 <1）"]
    assert verify_plans(IREN, MID, 0.04, ATR)["long"]["warnings"] == []


def test_no_candles_means_no_consistency_check():
    assert check(IREN, daily=None, levels=None) == []
    assert check("") == [] and stated_bias("") is None


def test_probabilities_are_gone_from_prompts_and_demo():
    for prompt in (SYSTEM_PROMPT, SYSTEM_PROMPT_NO_KLINE):
        assert "概率分布" not in prompt and "不要输出偏多、震荡、偏空的概率" in prompt
    assert "反面依据" in SYSTEM_PROMPT and "反面依据" not in SYSTEM_PROMPT_NO_KLINE
    assert "概率" not in render_mock_analysis("IREN")
