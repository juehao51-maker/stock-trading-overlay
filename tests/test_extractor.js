#!/usr/bin/env node
"use strict";

const fs = require("fs");
const path = require("path");
const { spawnSync } = require("child_process");

const root = path.resolve(__dirname, "..");
const extensionDir = path.join(root, "extension");
const files = [
  "extractor.js",
  "tier0.js",
  "content.js",
  "background.js",
  "popup.js",
  "options.js",
];

let failed = 0;

function assert(cond, message) {
  if (!cond) {
    failed += 1;
    console.error("FAIL:", message);
  } else {
    console.log("ok:", message);
  }
}

for (const file of files) {
  const full = path.join(extensionDir, file);
  const check = spawnSync(process.execPath, ["--check", full], { encoding: "utf8" });
  assert(check.status === 0, "syntax " + file + (check.stderr ? " :: " + check.stderr.trim() : ""));
}

const extractor = require(path.join(extensionDir, "extractor.js"));
const tier0 = require(path.join(extensionDir, "tier0.js"));

assert(extractor.parsePrice("$13.71") === 13.71, "parse $ price");
assert(extractor.parsePrice("€1,000.00") === 1000, "parse euro comma price");
assert(extractor.parsePrice("157.14") === 157.14, "parse plain price");
assert(extractor.normalizeTicker("Nvidia") === "NVDA", "map Nvidia");
assert(extractor.normalizeTicker("Anthropic") === "ANT", "map Anthropic");
assert(extractor.normalizeTicker("Sandisk") === "SNDK", "map Sandisk");
assert(extractor.normalizeTicker("IREN") === "IREN", "keep ticker");
assert(extractor.normalizeTicker("SELL") === null, "SELL is not a ticker");
assert(extractor.normalizeTicker("BUY") === null, "BUY is not a ticker");
assert(extractor.normalizeTicker("Oracle") === "ORCL", "map Oracle");
assert(extractor.normalizeTicker("Nvidia") === "NVDA", "Nvidia is not ticker NVIDIA");
assert(extractor.normalizeTicker("NVDA") === "NVDA", "keep NVDA");

const { parse } = require("./mini_dom.js");
const html = fs.readFileSync(path.join(__dirname, "mock_t212.html"), "utf8");

function eq(actual, expected, message) {
  assert(actual === expected, message + " -> " + JSON.stringify(actual));
}

// Right sidebar open: quote, name and change come from the front panel.
let doc = parse(html);
let got = extractor.extractFromDocument(doc);
eq(got.symbol, "BE", "front panel symbol");
eq(got.companyName, "Bloom Energy", "front panel company");
eq(got.sell, 212.31, "front panel SELL");
eq(got.buy, 212.63, "front panel BUY");
eq(got.changePct, -2.33, "signed change");
eq(got.timeframe, null, "range-bar 1m is not a timeframe");

// The t34u screenshots: Anthropic tab active, sidebar collapsed, Sandisk panel mounted behind the chart.
doc = parse(html);
doc.querySelector("#front-panel").remove();
doc.querySelector("#chart").style.width = "1660px";
got = extractor.extractFromDocument(doc);
eq(got.symbol, "ANT", "collapsed sidebar: active tab symbol");
eq(got.companyName, "Anthropic", "collapsed sidebar: company");
eq(got.sell, null, "collapsed sidebar: hidden Sandisk 87.42 not used");
eq(got.buy, null, "collapsed sidebar: hidden Sandisk 87.47 not used");
eq(got.changePct, null, "collapsed sidebar: no bogus 0%");
eq(got.timeframe, null, "collapsed sidebar: no bogus 1m");

// Chart closed: the Sandisk panel is now in front and its quote is valid.
doc = parse(html);
doc.querySelector("#modal").remove();
got = extractor.extractFromDocument(doc);
eq(got.symbol, "SNDK", "home panel symbol");
eq(got.companyName, "Sandisk", "home panel company");
eq(got.sell, 87.42, "home panel SELL");
eq(got.buy, 87.47, "home panel BUY");
eq(got.changePct, null, "watchlist 1.58% not used as change");

// Front panel without data-testids: the name above the quote decides, not the hidden panel.
doc = parse(html.replace(/ data-testid="instrument-(title-ticker|header-title)"/g, ""));
got = extractor.extractFromDocument(doc);
eq(got.symbol, "BE", "no test ids: symbol");
eq(got.companyName, "Bloom Energy", "no test ids: company");
eq(got.sell, 212.31, "no test ids: SELL");

// A company outside the built-in map resolves through the watchlist name label.
doc = parse(html);
doc.querySelector("#front-panel").remove();
doc.querySelector("#tab-ant").textContent = "Rocket Lab";
eq(extractor.extractFromDocument(doc).symbol, "RKLB", "watchlist name resolves ticker");

eq(extractor.parseChange("↘ 5.07 (2.33%) at close").changePct, -2.33, "arrow down");
eq(extractor.parseChange("↗ 1.20 (0.85%)").changePct, 0.85, "arrow up");
eq(extractor.parseChange("+1.08 (8.55%) at close").changePct, 8.55, "plus sign");
eq(extractor.parseChange("5.07 (2.33%)", "rgb(240, 60, 60)").changePct, -2.33, "icon arrow, red text");
eq(extractor.parseChange("5.07 (2.33%)", "rgb(255, 255, 255)").changePct, null, "unknown direction is null");
eq(extractor.parseChange("0%").changePct, null, "bare 0% ignored");

const diag = extractor.collectDomDiagnostic(parse(html));
const diagText = JSON.stringify(diag);
assert(!/€0\.00|portfolio/.test(diagText), "diagnostic has no account or portfolio data");
assert(diag.matches[0].front && diag.matches.some((m) => m.t.includes("$212.31")), "diagnostic lists the front panel first");
assert(diagText.length < 200000, "diagnostic under 200 KB, got " + diagText.length);

const contentSource = fs.readFileSync(path.join(extensionDir, "content.js"), "utf8");
assert(!/\.click\(|document\.cookie|localStorage/.test(contentSource), "content script stays read-only");
eq((contentSource.match(/innerHTML/g) || []).length, 2, "innerHTML only in the static template and one comment");

const demo = fs.readFileSync(path.join(extensionDir, "demo_fixture.html"), "utf8");
assert(demo.includes("SELL") && demo.includes("BUY"), "demo fixture has SELL/BUY");
assert(demo.includes("NVDA") && demo.includes("ANT") && demo.includes("SPCX"), "demo fixture watchlist symbols");

const spread = tier0.computeSpread(13.71, 13.75, 10);
assert(Math.abs(spread.spread - 0.04) < 1e-9, "IREN spread $0.04");
assert(spread.spreadBps > 10, "IREN spread > 10 bps");
assert(spread.highSpread === true, "IREN high spread warning");

const ant = tier0.computeSpread(157.04, 157.14, 10);
assert(ant.highSpread === false, "ANT spread under 10 bps");

const budget = tier0.computeRiskBudget(1000, 1, 0.935, 13.73);
assert(Math.abs(budget.budgetEur - 10.00) < 1e-9, "1% of 1000 = 10.00");
assert(budget.budgetUsd > 10 && budget.budgetUsd < 11, "FX converts budget to USD");

if (failed) {
  console.error("\n" + failed + " check(s) failed");
  process.exit(1);
}
console.log("\nall extractor checks passed");
