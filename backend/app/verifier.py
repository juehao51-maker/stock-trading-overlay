"""Deterministic checks on model output: plan math and prewarm context sanity."""

from __future__ import annotations

import re
import statistics
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

ENTRY_DEVIATION_WARN_PCT = 15.0
CONTEXT_MISMATCH_PCT = 20.0
# A stop closer than this many spreads can be hit by the spread alone.
MIN_STOP_SPREADS = 3
MIN_STOP_ATR = Decimal("0.4")
MAX_STOP_ATR = Decimal("3.0")
CONTEXT_MAX_AGE_SEC = 600.0

_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_HEADING_RE = re.compile(
    r"^[ \t#>*]*[1-6][ \t]*[.、)）．][ \t*]*(偏向|关键位|多方|空方|证伪|风险)", re.MULTILINE
)
_STOP_LABEL_RE = re.compile(r"止损[^\n]*?(\d+(?:\.\d+)?)\s*[×x*倍]\s*ATR", re.IGNORECASE)
_FIELDS = {
    "entry": r"(?:入场|进场)",
    "stop": r"止损",
    "target": r"(?:目标|止盈)",
}
# Phrases that only fit the crypto token sharing the ANT ticker.
_WRONG_ASSET_RE = re.compile(r"aragon|治理提案|治理投票|提案投票|链上治理|DAO\s*投票|代币解锁", re.IGNORECASE)
_NEGATED_ASSET_RE = re.compile(
    r"(?:非|不是|并非|勿与|不要与|区别于|无关)[^，。；;\n]{0,12}aragon[^，。；;\n]*", re.IGNORECASE
)
_PRICE_IN_TEXT_RE = re.compile(
    r"(?<![\d.:：])(?:\$\s*(?:" + _NUM + r")|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+)"
    r"(?![\d.]*\s*(?:%|％|bps|倍|亿|万|小时|分钟|天))",
    re.IGNORECASE,
)


def _dec(token: str) -> Decimal:
    return Decimal(token.replace(",", ""))


def _round(value: Decimal, places: str) -> float:
    return float(value.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def _section(text: str, name: str) -> str | None:
    heads = list(_HEADING_RE.finditer(text))
    for i, head in enumerate(heads):
        if head.group(1) == name:
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            return text[head.end() : end]
    return None


# Numbers that belong to an indicator name or multiple, not to a price.
_INDICATOR_RE = re.compile(
    r"(?:SMA|EMA|MA|ATR)\s*[（(]?\s*\d+\s*[）)]?|\d+(?:\.\d+)?\s*(?:[×x*倍]\s*)?ATR|\d+\s*日|\b5m\b",
    re.IGNORECASE,
)


def _field(section: str, label: str) -> Decimal | None:
    pattern = re.compile(
        label
        + r"(?:\s*[1一](?=\s*\**\s*[:：]))?[^\d\n/|;；,，]{0,16}?("
        + _NUM
        + r")(?:\s*(?:-|–|—|~|～|至|到)\s*\$?\s*("
        + _NUM
        + r"))?"
    )
    match = pattern.search(_INDICATOR_RE.sub("", section))
    if not match:
        return None
    low = _dec(match.group(1))
    return (low + _dec(match.group(2))) / 2 if match.group(2) else low


def compute_plan(
    side: str,
    entry: Decimal | float | str,
    stop: Decimal | float | str,
    target: Decimal | float | str,
    mid: float | None = None,
    spread: float | None = None,
    atr14: float | None = None,
) -> dict[str, Any]:
    e, s, t = (Decimal(str(v)) for v in (entry, stop, target))
    risk, reward = (e - s, t - e) if side == "long" else (s - e, e - t)
    warnings: list[str] = []
    if risk <= 0:
        warnings.append("止损方向错误")
    if reward <= 0:
        warnings.append("目标方向错误")
    valid = risk > 0 and reward > 0
    rr = reward / risk if valid else None
    if valid and rr < 1:
        warnings.append("目标比止损近（盈亏比 <1）")
    if valid and spread and risk < Decimal(str(round(spread, 6))) * MIN_STOP_SPREADS:
        warnings.append(f"止损距离不足 {MIN_STOP_SPREADS} 倍点差")
    if valid and atr14 and atr14 > 0:
        atr = Decimal(str(atr14))
        if risk < MIN_STOP_ATR * atr:
            warnings.append("止损偏窄（<0.4×ATR），易被日内噪音扫出")
        elif risk > MAX_STOP_ATR * atr:
            warnings.append("止损偏宽（>3×ATR）")

    deviation = None
    if mid and mid > 0:
        m = Decimal(str(mid))
        for label, level in (("入场价", e), ("止损价", s), ("目标价", t)):
            pct = (level - m) / m * 100
            if label == "入场价":
                deviation = _round(pct, "0.1")
            if abs(pct) > Decimal(str(ENTRY_DEVIATION_WARN_PCT)):
                warnings.append(f"{label}偏离现价 >15%")

    return {
        "status": "ok" if valid else "invalid",
        "entry": float(e),
        "stop": float(s),
        "target": float(t),
        "risk": _round(risk, "0.0001"),
        "reward": _round(reward, "0.0001"),
        "rr": _round(rr, "0.01") if rr is not None else None,
        "breakeven_win_pct": _round(Decimal(100) / (1 + rr), "0.1") if rr is not None else None,
        "entry_deviation_pct": deviation,
        "stop_atr": _round(risk / Decimal(str(atr14)), "0.01") if valid and atr14 and atr14 > 0 else None,
        "warnings": warnings,
    }


def verify_plans(
    text: str,
    mid: float | None = None,
    spread: float | None = None,
    atr14: float | None = None,
) -> dict[str, Any]:
    """Recompute R:R and breakeven win rate from the 入场/止损/目标 numbers in the text."""
    out: dict[str, Any] = {"mid": mid}
    for side, heading in (("long", "多方"), ("short", "空方")):
        section = _section(text, heading)
        levels = {k: _field(section, v) if section else None for k, v in _FIELDS.items()}
        if any(v is None for v in levels.values()):
            out[side] = {"status": "missing", "rr": None, "breakeven_win_pct": None,
                         "warnings": ["未解析到完整的入场/止损/目标"]}
            continue
        plan = compute_plan(side, levels["entry"], levels["stop"], levels["target"], mid, spread, atr14)
        label = _STOP_LABEL_RE.search(section)
        if label and plan["stop_atr"] and abs(float(label.group(1)) - plan["stop_atr"]) > 0.1:
            plan["warnings"].append(f"止损文字标注 {label.group(1)}×ATR，按价格实际为 {plan['stop_atr']:.2f}×ATR")
        out[side] = plan
    return out


_CITED_LEVEL_RE = re.compile(r"(" + _NUM + r")\s*[（(]([^（）()\n]{1,30})[）)]")
_DERIVED_RE = re.compile(r"ATR|[+\-−±×]|上方|下方|之间", re.IGNORECASE)
_INDICATOR_NAME_RE = re.compile(r"ATR|SMA|均线|VWAP|[高低]点", re.IGNORECASE)


def check_citations(text: str, levels: dict[str, float] | None) -> list[str]:
    """Compare prices quoted under a level's name with the real level. levels=None means no candles."""
    if levels is None:
        return ["没有K线却引用了技术指标"] if _INDICATOR_NAME_RE.search(text) else []
    problems = []
    for token, basis in _CITED_LEVEL_RE.findall(text):
        if _DERIVED_RE.search(basis):
            continue
        # Longest name first, so 20日高点 is not read as a shorter name inside it.
        name = next((n for n in sorted(levels, key=len, reverse=True) if n in basis), None)
        if name is None:
            continue
        quoted, real = float(_dec(token)), levels[name]
        if abs(quoted - real) > max(real * 0.002, 0.011):
            problem = f"{name}标为 {quoted:.2f}，实际 {real:.2f}"
            if problem not in problems:
                problems.append(problem)
    return problems


def check_level_sides(text: str, mid: float | None) -> list[str]:
    """Support must sit below the live price and resistance above it."""
    section = _section(text, "关键位")
    if not section or not mid:
        return []
    problems = []
    for name, wrong_side, word in (("支撑", 1, "高于"), ("阻力", -1, "低于")):
        for line in re.findall(rf"^[ \t\-*•]*{name}[^\n]*", section, re.MULTILINE):
            for token, _basis in _CITED_LEVEL_RE.findall(line):
                price = float(_dec(token))
                if (price - mid) * wrong_side > 0.005:
                    problems.append(f"{name} {price:.2f} {word}现价")
    return problems


_BIAS_PCT_RE = re.compile(r"(偏多|偏空|震荡)\s*[:：约为]?\s*(\d+(?:\.\d+)?)\s*[%％]")
_BIAS_RE = re.compile(r"偏多|偏空|震荡")
_FALSIFY_PRICE_RE = re.compile(
    r"(?<![\d.,])(" + _NUM + r")(?![\d.,]*\s*(?:%|％|bps|倍|根|个|日|天|小时|分钟|年|月|[×x*]))", re.IGNORECASE
)
_VOLUME_PRAISE_RE =re.compile(r"承接|放量|资金流入|买盘|量能充足")


def stated_bias(text: str) -> str | None:
    """偏多 / 偏空 / 震荡 from section 1. When percentages are present, the largest one counts."""
    section = _section(text, "偏向") or ""
    shares = _BIAS_PCT_RE.findall(section)
    if shares:
        return max(shares, key=lambda item: float(item[1]))[0]
    first = _BIAS_RE.search(section)
    return first.group(0) if first else None


def check_consistency(
    text: str,
    plans: dict[str, Any],
    mid: float | None,
    daily: dict[str, Any] | None,
    levels: dict[str, float] | None,
    short_session: bool = False,
) -> list[str]:
    """Contradictions and omissions that the arithmetic checks cannot see. Needs candles."""
    atr = (daily or {}).get("atr14")
    if not mid or not daily or not atr:
        return []
    problems = []
    bias_text = _section(text, "偏向") or ""
    bias = stated_bias(text)

    sma50 = daily.get("sma50")
    if bias and sma50 and not re.search(r"(?:SMA|MA)\s*50|50\s*日均线", text, re.IGNORECASE):
        below = mid < sma50
        if abs(mid - sma50) >= 0.5 * atr and bias != ("偏空" if below else "偏多"):
            gap = abs(mid / sma50 - 1) * 100
            problems.append(
                f"{bias}却没提 SMA50 {sma50:.2f}：现价{'低' if below else '高'} {gap:.0f}%，属{'偏空' if below else '偏多'}信息"
            )

    ratio = daily.get("vol_ratio_20d")
    if ratio is not None and (ratio < 1 or short_session):
        parts = [p for p in re.split(r"[，,。；;、\n]", bias_text) if "量比" in p and not re.search(r"[不未无没缺非]", p)]
        if any(_VOLUME_PRAISE_RE.search(part) for part in parts):
            why = "，".join(w for w in ("低于平均" if ratio < 1 else "", "当日为短交易日" if short_session else "") if w)
            problems.append(f"量比 {ratio:.2f}（{why}）不能说明有承接")

    falsify = _INDICATOR_RE.sub("", _section(text, "证伪") or "")
    prices = {float(_dec(token)) for token in _FALSIFY_PRICE_RE.findall(falsify)}
    # Day counts, years and other stray numbers are nowhere near the price.
    for price in sorted(p for p in prices if abs(p / mid - 1) < 0.5):
        side, name = ("long", "多方") if price < mid else ("short", "空方")
        stop = (plans.get(side) or {}).get("stop")
        if stop is not None and abs(price - stop) < 0.02 * atr:
            continue  # same level as the stop, which has its own distance check
        distance = abs(price - mid) / atr
        if distance < float(MIN_STOP_ATR):
            problems.append(f"证伪位 {price:.2f} 离现价仅 {distance:.2f}×ATR，正常波动就会触发")
        # The idea is already called wrong while the plan would still hold the position.
        if stop is not None and (price - stop if side == "long" else stop - price) > 0.25 * atr:
            problems.append(f"证伪位 {price:.2f} 与{name}止损 {stop:.2f} 矛盾：判断已失效，方案仍在持有")

    for side, name, word in (("long", "多方", "阻力"), ("short", "空方", "支撑")):
        plan = plans.get(side) or {}
        if plan.get("status") != "ok":
            continue
        low, high = sorted((plan["entry"], plan["target"]))
        missed = [
            f"{label} {price:.2f}"
            for label, price in sorted((levels or {}).items(), key=lambda item: item[1])
            if low + 0.1 * atr < price < high - 0.1 * atr
            and not re.search(r"(?<!\d)" + re.escape(label) + r"(?!\d)", text)
            and f"{price:.2f}" not in text
        ]
        if missed:
            problems.append(f"{name}目标 {plan['target']:.2f} 之前漏了{word}：{'、'.join(missed)}")
    return problems


def mentions_wrong_asset(text: str) -> bool:
    return bool(_WRONG_ASSET_RE.search(_NEGATED_ASSET_RE.sub("", text)))


def _deviation_pct(reference: float, mid: float) -> float:
    return abs(reference - mid) / mid * 100.0


def check_prewarm_context(
    snapshot: dict[str, Any] | None,
    live_mid: float | None,
    age_sec: float | None = None,
    max_age_sec: float = CONTEXT_MAX_AGE_SEC,
) -> str | None:
    """Return a Chinese reason when the prewarm context must not be used, else None."""
    if not snapshot:
        return None
    text = str(snapshot.get("raw_text") or snapshot.get("summary") or "")
    if mentions_wrong_asset(text):
        return "预热内容疑似同名的其他资产"
    if age_sec is not None and age_sec > max_age_sec:
        return "预热内容已过期"
    if not live_mid or live_mid <= 0:
        return None
    anchor = snapshot.get("anchor_mid")
    if anchor and _deviation_pct(float(anchor), live_mid) > CONTEXT_MISMATCH_PCT:
        return f"预热锚定价 {float(anchor):.2f} 与现价 {live_mid:.2f} 偏离超过 20%"
    if snapshot.get("source") == "local-kline":
        return None  # wide 20-day ranges are real there, not a sign of a wrong instrument
    prices = [
        float(token.replace("$", "").replace(",", "").strip())
        for token in _PRICE_IN_TEXT_RE.findall(text)
    ]
    if len(prices) >= 2:
        typical = statistics.median(prices)
        if _deviation_pct(typical, live_mid) > CONTEXT_MISMATCH_PCT:
            return f"预热价位约 {typical:.2f} 与现价 {live_mid:.2f} 偏离超过 20%"
    return None
