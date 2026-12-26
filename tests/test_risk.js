#!/usr/bin/env node
"use strict";
// 止损与股数计算。运行: node tests/test_risk.js
const assert = require("assert");
const { buildTier0 } = require("../extension/tier0.js");

const near = (a, b, tol) => assert.ok(Math.abs(a - b) <= (tol || 1e-9), a + " != " + b);
const base = { equityEur: 1000, riskPct: 1, fxUsdToEur: 0.935 };

// RKLB:ATR 4.12 -> 预算 10.6952 美元 / 4.12 = 2.60 股,向下取 2.5
const r = buildTier0(56.43, 56.47, Object.assign({ atr: 4.12, stopAtrMult: 1 }, base));
near(r.budgetUsd, 10.00 / 0.935);
near(r.stopDistance, 4.12);
near(r.shares, 2.5);
near(r.longStop, 56.47 - 4.12);
near(r.shortStop, 56.43 + 4.12);
near(r.stopDistancePct, (4.12 / 56.45) * 100);
near(r.notionalUsd, 2.5 * 56.45);

// 任何波幅和倍数下,计划亏损都不超过预算
for (const atr of [0.05, 0.9, 4.12, 17.3, 60]) {
  for (const stopAtrMult of [0.5, 1, 2]) {
    const x = buildTier0(100, 100.1, Object.assign({ atr, stopAtrMult }, base));
    assert.ok(x.shares * x.stopDistance <= x.budgetUsd + 1e-6);
    assert.ok(x.shares > 0);
  }
}

// 风险比例只影响亏损上限,不影响止损距离
const half = buildTier0(56.43, 56.47, Object.assign({}, base, { atr: 4.12, riskPct: 0.5 }));
near(half.stopDistance, 4.12);
near(half.budgetUsd, r.budgetUsd / 2);

// 没有 ATR、没有报价或 ATR 无效时,不给股数
for (const atr of [null, undefined, 0, -1, NaN]) {
  const x = buildTier0(56.43, 56.47, Object.assign({ atr }, base));
  assert.strictEqual(x.shares, null);
  assert.strictEqual(x.longStop, null);
  assert.strictEqual(x.shortStop, null);
}
assert.strictEqual(buildTier0(null, null, Object.assign({ atr: 4 }, base)).shares, null);

// 倍数填错时按 1 倍处理;止损价不会变成负数
near(buildTier0(10, 10.1, Object.assign({ atr: 1, stopAtrMult: 0 }, base)).stopDistance, 1);
assert.strictEqual(buildTier0(1, 1.01, Object.assign({ atr: 5 }, base)).longStop, null);

// 模型写出的偏多/偏空概率没有统计依据,只保留方向
const source = require("fs").readFileSync(require("path").join(__dirname, "../extension/content.js"), "utf8");
const body = source.match(/function dropProbabilities\(line\) \{[\s\S]*?\n  \}/)[0];
const dropProbabilities = new Function(body + "; return dropProbabilities;")();
assert.strictEqual(dropProbabilities("   - 偏多 55% / 震荡 30% / 偏空 15%"), "   - 偏多");
assert.strictEqual(dropProbabilities("- 震荡 41%，偏空 34%，偏多 25%。"), "- 震荡。");
assert.strictEqual(dropProbabilities("- 5日涨4.17%，现价低于 SMA50 25%"), "- 5日涨4.17%，现价低于 SMA50 25%");

console.log("all risk checks passed");
