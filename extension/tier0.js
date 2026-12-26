(function (root) {
  "use strict";

  const PRICE_RE =
    /[-+]?(?:[$€£¥]\s*)?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?(?:[$€£¥]\s*)?\d+(?:\.\d+)?/;

  function parsePrice(text) {
    if (text == null) return null;
    if (typeof text === "number") return Number.isFinite(text) ? text : null;
    const raw = String(text).replace(/\u00a0/g, " ").trim();
    if (!raw) return null;
    const match = raw.match(PRICE_RE);
    if (!match) return null;
    const token = match[0].replace(/[$€£¥,\s]/g, "");
    const value = Number(token);
    return Number.isFinite(value) ? value : null;
  }

  function computeSpread(sell, buy, warnBps) {
    const threshold = warnBps == null ? 10 : Number(warnBps);
    if (sell == null || buy == null) {
      return {
        sell: sell,
        buy: buy,
        mid: null,
        spread: null,
        spreadBps: null,
        highSpread: false,
        warnBps: threshold,
      };
    }
    const bid = Number(sell);
    const ask = Number(buy);
    const spread = ask - bid;
    const mid = (ask + bid) / 2;
    const spreadBps = mid ? (spread / mid) * 10000 : null;
    return {
      sell: bid,
      buy: ask,
      mid: mid,
      spread: spread,
      spreadBps: spreadBps,
      highSpread: spreadBps != null && spreadBps > threshold,
      warnBps: threshold,
    };
  }

  // riskPct limits the loss on the account. The stop distance is a separate thing: a multiple of the
  // stock's own daily range (ATR). Without an ATR there is no share count, never a guessed one.
  function computeRiskBudget(equityEur, riskPct, fxUsdToEur, price, atr, stopAtrMult) {
    const equity = equityEur == null ? 1000 : Number(equityEur);
    const pct = riskPct == null ? 1 : Number(riskPct);
    const fx = fxUsdToEur == null ? 0.935 : Number(fxUsdToEur);
    const mult = Number(stopAtrMult) > 0 ? Number(stopAtrMult) : 1;
    const budgetEur = equity * (pct / 100);
    const budgetUsd = fx ? budgetEur / fx : null;
    const stopDistance = price > 0 && Number(atr) > 0 ? Number(atr) * mult : null;
    const rawShares = budgetUsd && stopDistance ? budgetUsd / stopDistance : null;
    // Round down so the planned loss never exceeds the budget.
    const step = rawShares != null && rawShares < 1 ? 100 : 10;
    const shares = rawShares == null ? null : Math.floor(rawShares * step + 1e-9) / step;
    return {
      equityEur: equity,
      riskPct: pct,
      fxUsdToEur: fx,
      budgetEur: budgetEur,
      budgetUsd: budgetUsd,
      budgetRatio: equity ? budgetEur / equity : null,
      stopAtrMult: mult,
      stopDistance: stopDistance,
      stopDistancePct: stopDistance ? (stopDistance / price) * 100 : null,
      shares: shares,
      notionalUsd: shares == null ? null : shares * price,
    };
  }

  function buildTier0(sell, buy, opts) {
    const options = opts || {};
    const spread = computeSpread(sell, buy, options.spreadWarnBps);
    const risk = computeRiskBudget(
      options.equityEur,
      options.riskPct,
      options.fxUsdToEur,
      spread.mid,
      options.atr,
      options.stopAtrMult
    );
    const distance = risk.stopDistance;
    return Object.assign({}, spread, risk, {
      // A long enters at BUY and a short at SELL.
      longStop: distance && spread.buy > distance ? spread.buy - distance : null,
      shortStop: distance ? spread.sell + distance : null,
      rules: ["每日最多 2 笔", "下单必带止损"],
    });
  }

  const api = { parsePrice, computeSpread, computeRiskBudget, buildTier0 };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  root.T212Tier0 = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
