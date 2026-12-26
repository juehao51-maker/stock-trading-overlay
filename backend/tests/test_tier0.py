from app.tier0 import build_tier0, compute_risk_budget, compute_spread, parse_price


def test_parse_price_handles_currency_and_commas():
    assert parse_price("$13.71") == 13.71
    assert parse_price("€1,000.00") == 1000.00
    assert parse_price(" 157.14 ") == 157.14
    assert parse_price("BUY $13.75") == 13.75
    assert parse_price("") is None


def test_iren_spread_bps_and_high_spread_alert():
    result = compute_spread(13.71, 13.75, warn_bps=10)
    assert abs(result["spread"] - 0.04) < 1e-9
    assert result["mid"] == 13.73
    assert result["spread_bps"] > 10
    assert result["high_spread"] is True


def test_ant_spread_below_warn_threshold():
    result = compute_spread(157.04, 157.14, warn_bps=10)
    assert result["spread_bps"] < 10
    assert result["high_spread"] is False


def test_one_percent_stop_budget_and_fx():
    risk = compute_risk_budget(equity_eur=1000, risk_pct=1, fx_usd_to_eur=0.935, price=13.73)
    assert abs(risk["budget_eur"] - 10.00) < 1e-9
    assert abs(risk["budget_ratio"] - 0.01) < 1e-12
    assert abs(risk["budget_usd"] - (10.00 / 0.935)) < 1e-9
    assert risk["one_pct_stop_distance"] == 13.73 * 0.01
    assert risk["shares_at_one_pct_stop"] > 0


def test_build_tier0_includes_rules():
    payload = build_tier0(13.71, 13.75)
    assert payload["high_spread"] is True
    assert "每日最多 2 笔" in payload["rules"]
    assert "下单必带止损" in payload["rules"]
