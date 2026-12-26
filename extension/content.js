/* Strictly read-only overlay. Never clicks, never places orders, never reads cookies. */
(function () {
  "use strict";

  if (window.__T212_GROK_OVERLAY__) return;
  window.__T212_GROK_OVERLAY__ = true;

  const HOST_ID = "t212-grok-overlay-host";
  const DEFAULTS = {
    backendUrl: "http://127.0.0.1:8765",
    equityEur: 1000,
    riskPct: 1,
    fxUsdToEur: 0.935,
    spreadWarnBps: 10,
    stopAtrMult: 1,
    symbolSelector: "",
    sellSelector: "",
    buySelector: "",
    timeframeSelector: "",
    changeSelector: "",
    overlayLeft: null,
    overlayTop: null,
    collapsed: false,
    pinned: false,
  };

  const state = {
    settings: Object.assign({}, DEFAULTS),
    quote: null,
    atr: null,
    klineLoading: false,
    manual: { enabled: false, symbol: "", sell: "", buy: "" },
    analysisText: "",
    planCheck: null,
    streaming: false,
    prewarmUsable: false,
    prewarmAt: null,
    symbol: null,
    symbolSince: 0,
    missingSince: 0,
    lastPair: "",
    carriedPair: "",
    analyzed: false,
    generation: 0,
    renderQueued: false,
    streamPort: null,
    drag: null,
  };

  function storageGet() {
    return new Promise(function (resolve) {
      if (!chrome || !chrome.storage || !chrome.storage.sync) {
        resolve(Object.assign({}, DEFAULTS));
        return;
      }
      chrome.storage.sync.get(DEFAULTS, function (items) {
        resolve(Object.assign({}, DEFAULTS, items || {}));
      });
    });
  }

  function storageSet(patch) {
    if (chrome && chrome.storage && chrome.storage.sync) {
      chrome.storage.sync.set(patch);
    }
  }

  function $(sel) {
    return shadow.querySelector(sel);
  }

  let host = null;
  let shadow = null;

  const OVERLAY_CSS = `
    :host {
      all: initial;
      display: block;
      position: static;
      width: 0;
      height: 0;
      overflow: visible;
    }
    *, *::before, *::after { box-sizing: border-box; }
    .card, .card * { font-family: "Segoe UI", "PingFang SC", sans-serif; }
    .card {
      box-sizing: border-box;
      position: fixed;
      z-index: 2147483646;
      right: 16px;
      bottom: 16px;
      width: 340px;
      max-width: calc(100vw - 24px);
      max-height: calc(100vh - 24px);
      display: flex;
      flex-direction: column;
      overflow: hidden;
      background: rgba(15, 23, 32, 0.92);
      color: #e8eef5;
      border: 1px solid rgba(125, 211, 252, 0.22);
      border-radius: 12px;
      box-shadow: 0 12px 40px rgba(0,0,0,.45);
      backdrop-filter: blur(10px);
    }
    .card.collapsed .body { display: none; }
    .head {
      display: flex; align-items: center; gap: 8px;
      padding: 8px 10px; cursor: grab; user-select: none;
      background: rgba(8, 47, 73, 0.55);
      flex: 0 0 auto;
      min-width: 0;
    }
    .head:active { cursor: grabbing; }
    .sym { font-weight: 700; letter-spacing: .04em; min-width: 0; }
    .badge {
      font-size: 11px; padding: 2px 6px; border-radius: 999px;
      background: rgba(14, 165, 233, .18); color: #7dd3fc;
      white-space: nowrap;
    }
    .spacer { flex: 1; min-width: 0; }
    button.icon {
      border: 0; background: transparent; color: #cbd5e1; cursor: pointer;
      width: 22px; height: 22px; border-radius: 6px; flex: 0 0 auto;
    }
    button.icon:hover { background: rgba(255,255,255,.08); }
    button.icon.close { font-size: 16px; line-height: 1; }
    button.icon.close:hover { background: rgba(248,113,113,.22); color: #fca5a5; }
    .stopped-note {
      font-size: 12px; line-height: 1.5; padding: 8px; border-radius: 8px;
      border: 1px solid rgba(252,165,165,.35); background: rgba(127,29,29,.25); color: #fecaca;
      overflow-wrap: anywhere;
    }
    .body {
      padding: 10px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      min-width: 0;
      min-height: 0;
      flex: 1 1 auto;
      overflow-y: auto;
      overflow-x: hidden;
    }
    .row {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 8px;
      font-size: 12px;
      min-width: 0;
      max-width: 100%;
    }
    .row .muted { flex: 0 1 auto; min-width: 0; }
    .row .val {
      flex: 1 1 auto;
      min-width: 0;
      text-align: right;
      overflow-wrap: anywhere;
      word-break: break-word;
    }
    .muted { color: #94a3b8; }
    .warn { color: #fb7185; font-weight: 700; }
    .ok { color: #86efac; }
    .tier {
      border: 1px solid rgba(148,163,184,.18); border-radius: 8px; padding: 8px;
      background: rgba(2, 6, 23, .35);
      min-width: 0;
      max-width: 100%;
    }
    .tier h4 { margin: 0 0 6px; font-size: 11px; color: #7dd3fc; font-weight: 600; }
    .tier h4 { display: flex; align-items: center; gap: 6px; }
    .tier h4 .meta { margin-left: auto; color: #94a3b8; font-weight: 400; text-align: right; }
    .tag {
      font-size: 10px; font-weight: 400; padding: 1px 5px; border-radius: 999px;
      background: rgba(148,163,184,.16); color: #cbd5e1; white-space: nowrap;
    }
    .tag.on { background: rgba(34,197,94,.16); color: #86efac; }
    .hint { font-size: 11px; line-height: 1.4; color: #fbbf24; overflow-wrap: anywhere; }
    .hint:empty, [hidden] { display: none; }
    #prewarm { max-height: 120px; overflow-y: auto; color: #cbd5e1; }
    .kline { font-size: 11px; line-height: 1.5; color: #cbd5e1; overflow-wrap: anywhere; }
    .gap { height: 6px; }
    .plan { font-size: 12px; line-height: 1.5; }
    .plan + .plan { margin-top: 4px; }
    .plan .levels { color: #94a3b8; font-size: 11px; }
    .analysis {
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      word-break: break-word;
      font-size: 12px;
      line-height: 1.45;
      color: #e2e8f0;
      min-width: 0;
      max-width: 100%;
      overflow-x: hidden;
    }
    .manual {
      display: grid;
      grid-template-columns: minmax(0, 0.9fr) minmax(0, 1fr) minmax(0, 1fr) auto;
      gap: 4px;
      min-width: 0;
      max-width: 100%;
    }
    .manual input, .manual button {
      background: #0b1220; color: #e2e8f0; border: 1px solid #334155;
      border-radius: 6px; padding: 4px 6px; font-size: 11px;
      min-width: 0; width: 100%;
    }
    .manual button { width: auto; padding: 4px 8px; cursor: pointer; white-space: nowrap; }
    .rules { font-size: 11px; color: #fde68a; overflow-wrap: anywhere; }
  `;

  function ensureHost() {
    if (host && document.documentElement.contains(host)) return;
    host = document.createElement("div");
    host.id = HOST_ID;
    host.setAttribute("data-t212-grok-overlay", "1");
    shadow = host.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = OVERLAY_CSS;
    const card = document.createElement("div");
    card.className = "card";
    card.innerHTML = `
      <div class="head" data-drag="1">
        <span class="sym" id="sym">—</span>
        <span class="badge" id="latency">待命</span>
        <span class="spacer"></span>
        <button class="icon" id="pin" title="固定位置">📌</button>
        <button class="icon" id="refresh" title="刷新">↻</button>
        <button class="icon" id="collapse" title="折叠">▾</button>
        <button class="icon close" id="btnShutdown" title="停止本地后端服务" aria-label="停止后端">×</button>
      </div>
      <div class="body">
        <div class="stopped-note" id="stoppedNote" hidden></div>
        <div class="tier">
          <h4>Tier 0 · 本地即时</h4>
          <div class="row"><span class="muted">SELL / BUY</span><span class="val" id="px">—</span></div>
          <div class="row"><span class="muted">点差</span><span class="val" id="spread">—</span></div>
          <div class="row"><span class="muted" id="budgetLabel">单笔最多亏</span><span class="val" id="budget">—</span></div>
          <div class="row"><span class="muted">止损距离</span><span class="val" id="stopDist">—</span></div>
          <div class="row"><span class="muted">对应股数</span><span class="val" id="shares">—</span></div>
          <div class="row"><span class="muted">止损价 多 / 空</span><span class="val" id="stopPx">—</span></div>
          <div class="row"><span class="muted">周期 / 涨跌幅</span><span class="val" id="tf">—</span></div>
          <div class="hint" id="riskHint"></div>
          <div class="rules" id="rules">每日最多 2 笔 · 下单必带止损 · 跳空时亏损可能超预算</div>
          <div class="hint" id="quoteHint"></div>
        </div>
        <div class="tier">
          <h4>K线与波动率 <span class="meta" id="klineMeta"></span></h4>
          <div class="kline" id="kline">等待标的…</div>
        </div>
        <div class="tier">
          <h4>预热上下文 <span class="tag" id="prewarmSource" hidden></span><span class="meta" id="prewarmAge"></span></h4>
          <div class="analysis" id="prewarm">尚无预热上下文</div>
        </div>
        <div class="tier">
          <h4>实时流式分析 <span class="meta" id="streamMeta"></span></h4>
          <div class="analysis" id="analysis">等待报价…</div>
        </div>
        <div class="tier" id="checkCard" hidden>
          <h4>数学校验 <span class="meta">本地计算</span></h4>
          <div id="checkBody"></div>
        </div>
        <div class="manual">
          <input id="manSym" placeholder="代码" />
          <input id="manSell" placeholder="SELL" />
          <input id="manBuy" placeholder="BUY" />
          <button id="manApply">应用</button>
        </div>
      </div>
    `;
    shadow.appendChild(style);
    shadow.appendChild(card);
    document.documentElement.appendChild(host);
    bindUi();
    restorePosition();
  }

  function clampCardPosition() {
    const card = $(".card");
    if (!card) return;
    const rect = card.getBoundingClientRect();
    const maxLeft = Math.max(8, window.innerWidth - rect.width - 8);
    const maxTop = Math.max(8, window.innerHeight - rect.height - 8);
    const needsClamp =
      rect.left < 8 ||
      rect.top < 8 ||
      rect.right > window.innerWidth - 8 ||
      rect.bottom > window.innerHeight - 8;
    if (!needsClamp) return;
    const left = Math.min(Math.max(8, rect.left), maxLeft);
    const top = Math.min(Math.max(8, rect.top), maxTop);
    card.style.left = left + "px";
    card.style.top = top + "px";
    card.style.right = "auto";
    card.style.bottom = "auto";
  }

  function restorePosition() {
    const card = $(".card");
    const left = state.settings.overlayLeft;
    const top = state.settings.overlayTop;
    if (left != null && top != null) {
      card.style.left = left + "px";
      card.style.top = top + "px";
      card.style.right = "auto";
      card.style.bottom = "auto";
    } else {
      card.style.left = "auto";
      card.style.top = "auto";
      card.style.right = "16px";
      card.style.bottom = "16px";
    }
    if (state.settings.collapsed) card.classList.add("collapsed");
    clampCardPosition();
  }

  function bindUi() {
    $("#collapse").addEventListener("click", function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      const card = $(".card");
      card.classList.toggle("collapsed");
      storageSet({ collapsed: card.classList.contains("collapsed") });
    });
    $("#pin").addEventListener("click", function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      state.settings.pinned = !state.settings.pinned;
      storageSet({ pinned: state.settings.pinned });
      $("#pin").style.opacity = state.settings.pinned ? "1" : "0.55";
    });
    $("#refresh").addEventListener("click", function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      sendDomDiag(true);
      tick(true);
    });
    $("#btnShutdown").addEventListener("click", function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      shutdownBackend();
    });
    $("#manApply").addEventListener("click", function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      state.manual.symbol = $("#manSym").value.trim().toUpperCase();
      state.manual.enabled = !!state.manual.symbol;
      state.manual.sell = $("#manSell").value.trim();
      state.manual.buy = $("#manBuy").value.trim();
      tick(true);
    });

    const head = $(".head");
    head.addEventListener("mousedown", function (ev) {
      if (state.settings.pinned) return;
      if (ev.target && ev.target.closest && ev.target.closest("button")) return;
      const card = $(".card");
      const rect = card.getBoundingClientRect();
      state.drag = { dx: ev.clientX - rect.left, dy: ev.clientY - rect.top };
      ev.preventDefault();
    });
    window.addEventListener("mousemove", function (ev) {
      if (!state.drag) return;
      const card = $(".card");
      const maxLeft = Math.max(8, window.innerWidth - card.offsetWidth - 8);
      const maxTop = Math.max(8, window.innerHeight - card.offsetHeight - 8);
      const left = Math.min(Math.max(8, ev.clientX - state.drag.dx), maxLeft);
      const top = Math.min(Math.max(8, ev.clientY - state.drag.dy), maxTop);
      card.style.left = left + "px";
      card.style.top = top + "px";
      card.style.right = "auto";
      card.style.bottom = "auto";
    });
    window.addEventListener("mouseup", function () {
      if (!state.drag) return;
      const card = $(".card");
      clampCardPosition();
      const rect = card.getBoundingClientRect();
      storageSet({ overlayLeft: Math.round(rect.left), overlayTop: Math.round(rect.top) });
      state.drag = null;
    });
    window.addEventListener("resize", function () {
      clampCardPosition();
    });
  }

  function readQuote() {
    if (state.manual.enabled && state.manual.symbol) {
      return {
        symbol: state.manual.symbol,
        sell: T212Tier0.parsePrice(state.manual.sell),
        buy: T212Tier0.parsePrice(state.manual.buy),
        companyName: null,
        timeframe: null,
        changePct: null,
        source: "manual",
      };
    }
    return T212Extractor.extractFromDocument(document, {
      symbolSelector: state.settings.symbolSelector,
      sellSelector: state.settings.sellSelector,
      buySelector: state.settings.buySelector,
      timeframeSelector: state.settings.timeframeSelector,
      changeSelector: state.settings.changeSelector,
    });
  }

  function fmt(n, digits) {
    if (n == null || !Number.isFinite(n)) return "—";
    return Number(n).toFixed(digits == null ? 2 : digits);
  }

  function buildTier0(quote) {
    return T212Tier0.buildTier0(quote.sell, quote.buy, {
      equityEur: state.settings.equityEur,
      riskPct: state.settings.riskPct,
      fxUsdToEur: state.settings.fxUsdToEur,
      spreadWarnBps: state.settings.spreadWarnBps,
      stopAtrMult: state.settings.stopAtrMult,
      // The ATR belongs to state.symbol; never apply it to another symbol's quote.
      atr: quote.symbol && quote.symbol === state.symbol ? state.atr : null,
    });
  }

  function renderRisk(quote, tier0) {
    const sized = tier0.shares != null;
    $("#budgetLabel").textContent = "单笔最多亏 " + Number(fmt(tier0.riskPct, 2)) + "%";
    $("#budget").textContent = "€" + fmt(tier0.budgetEur, 2) + " · $" + fmt(tier0.budgetUsd, 2);
    $("#stopDist").textContent = sized
      ? "$" + fmt(tier0.stopDistance, 2) + " · " + fmt(tier0.stopDistancePct, 1) + "%（" + tier0.stopAtrMult + "×ATR）"
      : "—";
    $("#shares").textContent = sized
      ? fmt(tier0.shares, tier0.shares < 1 ? 2 : 1) + " 股 · 约 $" + fmt(tier0.notionalUsd, 0)
      : "—";
    $("#stopPx").textContent = sized ? fmt(tier0.longStop, 2) + " / " + fmt(tier0.shortStop, 2) : "—";
    $("#riskHint").textContent =
      sized || !quote.symbol || !hasQuote(quote)
        ? ""
        : state.klineLoading
          ? "正在读取波幅…"
          : "没有波幅数据，暂不计算股数。若后端未启动，请双击 start_backend.bat。";
  }

  function renderTier0(quote, tier0, elapsedMs) {
    $("#sym").textContent = quote.symbol || "—";
    $("#sym").title = quote.companyName || "";
    $("#px").textContent = (quote.sell != null ? fmt(quote.sell, 4) : "—") + " / " + (quote.buy != null ? fmt(quote.buy, 4) : "—");
    const spreadEl = $("#spread");
    if (tier0.spread == null) {
      spreadEl.textContent = "—";
      spreadEl.className = "val";
    } else {
      spreadEl.textContent = "$" + fmt(tier0.spread, 4) + " / " + fmt(tier0.spreadBps, 2) + " bps";
      spreadEl.className = "val " + (tier0.highSpread ? "warn" : "ok");
    }
    renderRisk(quote, tier0);
    $("#tf").textContent =
      (quote.timeframe || "—") +
      " · " +
      (quote.changePct == null ? "—" : (quote.changePct > 0 ? "+" : "") + fmt(quote.changePct, 2) + "%");
    $("#quoteHint").textContent =
      quote.symbol && !hasQuote(quote)
        ? "未读到 " + quote.symbol + " 的买卖价。请展开图表右侧报价栏（展开按钮在右上角，可能被悬浮窗挡住），或在下方手动输入。"
        : "";
    if (!state.streaming && !state.backendStopped) $("#latency").textContent = "Tier 0: " + Math.max(0, Math.round(elapsedMs)) + "ms";
  }

  function checkBackendBack() {
    if (!chrome || !chrome.runtime || !chrome.runtime.sendMessage) return;
    chrome.runtime.sendMessage({ type: "health" }, function (reply) {
      void chrome.runtime.lastError;
      if (reply && reply.ok) {
        showBackendStopped(false, "");
        state.analyzed = false;
        tick(false);
      }
    });
  }

  function hasQuote(quote) {
    return quote.sell > 0 && quote.buy >= quote.sell;
  }

  // Plain DOM only: model text never goes through innerHTML.
  function renderRich(el, text) {
    const lines = String(text || "").replace(/\n{3,}/g, "\n\n").trim().split("\n");
    const nodes = lines.map(function (line) {
      const row = document.createElement("div");
      if (!line.trim()) {
        row.className = "gap";
        return row;
      }
      const clean = line.replace(/^\s*#{1,6}\s+/, "");
      clean.split(/(\*\*[^*]+\*\*)/).forEach(function (part) {
        const bold = part.match(/^\*\*([^*]+)\*\*$/);
        if (bold) {
          const strong = document.createElement("strong");
          strong.textContent = bold[1];
          row.appendChild(strong);
        } else if (part) {
          row.appendChild(document.createTextNode(part.replace(/\*\*/g, "")));
        }
      });
      return row;
    });
    el.replaceChildren.apply(el, nodes);
  }

  function planLine(plan) {
    if (!plan) return null;
    if (plan.status === "ok") {
      return "   - 盈亏比 " + fmt(plan.rr, 2) + " · 保本胜率 " + fmt(plan.breakeven_win_pct, 1) + "%（已校验）";
    }
    return "   - 盈亏比 / 保本胜率：无法计算";
  }

  // The model's 偏多 55% / 震荡 30% / 偏空 15% has no statistical basis: keep only the leading direction.
  function dropProbabilities(line) {
    const share = /(偏多|震荡|偏空)\s*[:：约为]?\s*(\d+(?:\.\d+)?)\s*[%％]/g;
    const found = Array.from(line.matchAll(share));
    if (!found.length) return line;
    const top = found.reduce(function (a, b) {
      return Number(b[2]) > Number(a[2]) ? b : a;
    });
    const last = found[found.length - 1];
    return line.slice(0, found[0].index) + top[1] + line.slice(last.index + last[0].length);
  }

  // Remove the model's own 盈亏比 / 保本胜率 and put the backend-computed values in their place.
  function withVerifiedMath(text, check) {
    const ratio = /[\s/|｜，,；;、·（(-]*\**(?:盈亏比|风险回报比|保本胜率|盈亏平衡胜率)\**[^\n/|｜，,；;、。·）)]*[）)]?/g;
    const out = [];
    let side = null;
    function closeSection() {
      const line = side && check ? planLine(check[side]) : null;
      if (line) {
        while (out.length && !out[out.length - 1].trim()) out.pop();
        out.push(line, "");
      }
      side = null;
    }
    String(text || "").split("\n").forEach(function (line) {
      if (/^[\s#>*]*[1-6]\s*[.、)）．]/.test(line)) {
        closeSection();
        side = line.indexOf("多方") >= 0 ? "long" : line.indexOf("空方") >= 0 ? "short" : null;
      }
      line = dropProbabilities(line);
      const stripped = line.replace(ratio, "");
      if (stripped !== line && !/[^\s\-*•。.]/.test(stripped)) return;
      out.push(stripped);
    });
    closeSection();
    return out.join("\n");
  }

  function renderAnalysis() {
    state.renderQueued = false;
    renderRich($("#analysis"), withVerifiedMath(state.analysisText, state.planCheck));
  }

  function queueAnalysisRender() {
    if (state.renderQueued) return;
    state.renderQueued = true;
    setTimeout(function () {
      if (state.renderQueued) renderAnalysis();
    }, 60);
  }

  function renderKline(data) {
    const box = $("#kline");
    const daily = data && data.daily;
    const ok = !!data && data.status === "ok" && !!daily;
    state.atr = ok && daily.atr14 > 0 ? daily.atr14 : null;
    state.klineLoading = !data;
    if (state.quote) renderRisk(state.quote, buildTier0(state.quote));
    $("#klineMeta").textContent = ok
      ? data.source + " · " + (data.session_open ? "更新 " : "收盘 ") + data.as_of_cet
      : "";
    box.className = "kline" + (ok ? "" : " muted");
    if (!ok) {
      box.textContent = !data ? "读取中…" : data.reason || "无公开K线";
      return;
    }
    const lines = [];
    const add = function (parts) {
      const kept = parts.filter(Boolean);
      if (kept.length) lines.push(kept.join(" · "));
    };
    const range = function (label, low, high) {
      return low == null || high == null ? null : label + " " + fmt(low, 2) + "–" + fmt(high, 2);
    };
    add([
      daily.atr14 == null ? null : "ATR(14) $" + fmt(daily.atr14, 2) + " (" + fmt(daily.atr14_pct, 1) + "%)",
      daily.realized_vol_20d_pct == null ? null : "20日年化波动 " + fmt(daily.realized_vol_20d_pct, 0) + "%",
      data.atr_spread_ratio == null ? null : "ATR/点差 " + fmt(data.atr_spread_ratio, 0) + "×",
    ]);
    add([
      range("5日", daily.swing_low_5d, daily.swing_high_5d),
      range("20日", daily.swing_low_20d, daily.swing_high_20d),
    ]);
    add([
      daily.sma20 == null ? null : "SMA20 " + fmt(daily.sma20, 2),
      daily.sma50 == null ? null : "SMA50 " + fmt(daily.sma50, 2),
      data.intraday && data.intraday.session_vwap != null ? "VWAP " + fmt(data.intraday.session_vwap, 2) : null,
      daily.vol_ratio_20d == null ? null : "量比 " + fmt(daily.vol_ratio_20d, 2) + (data.short_session ? "（短交易日）" : ""),
    ]);
    box.replaceChildren.apply(
      box,
      lines.map(function (line) {
        const row = document.createElement("div");
        row.textContent = line;
        return row;
      })
    );
  }

  function formatAge(seconds) {
    const sec = Math.max(0, Math.round(seconds));
    if (sec < 60) return sec + "s";
    const min = Math.floor(sec / 60);
    if (min < 60) return min + "分钟";
    const hours = Math.floor(min / 60);
    const rest = min % 60;
    return rest ? hours + "小时" + rest + "分钟" : hours + "小时";
  }

  function renderPrewarmAge() {
    $("#prewarmAge").textContent =
      state.prewarmAt == null ? "" : "预热于 " + formatAge((Date.now() - state.prewarmAt) / 1000) + " 前";
  }

  function anchorMismatch(snapshot) {
    const quote = state.quote;
    if (!snapshot || !snapshot.anchor_mid || !quote || !hasQuote(quote)) return null;
    const mid = (quote.sell + quote.buy) / 2;
    return Math.abs(snapshot.anchor_mid - mid) / mid > 0.2 ? "预热锚定价与现价偏离超过 20%" : null;
  }

  function renderPrewarm(age, snapshot, backendReason) {
    const source = $("#prewarmSource");
    const reason = backendReason || anchorMismatch(snapshot);
    state.prewarmAt = snapshot && age != null ? Date.now() - age * 1000 : null;
    renderPrewarmAge();
    state.prewarmUsable = !!snapshot && !reason && snapshot.anchor_mid != null;
    if (!snapshot) {
      source.hidden = true;
      $("#prewarm").textContent = "尚无预热上下文";
      return;
    }
    source.hidden = false;
    source.textContent = snapshot.web_search ? "已联网" : "未联网";
    source.className = "tag" + (snapshot.web_search ? " on" : "");
    renderRich($("#prewarm"), reason ? "已忽略：" + reason + "。正在按现价重新预热。" : snapshot.raw_text || snapshot.summary);
  }

  function renderCheck(check) {
    const card = $("#checkCard");
    card.hidden = !check;
    if (!check) return;
    const rows = [
      ["多方", check.long],
      ["空方", check.short],
    ].map(function (item) {
      const plan = item[1] || {};
      const row = document.createElement("div");
      row.className = "plan";
      const main = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = item[0] + "　";
      main.appendChild(name);
      main.appendChild(
        document.createTextNode(
          plan.status === "ok"
            ? "盈亏比 " + fmt(plan.rr, 2) + " · 保本胜率 " + fmt(plan.breakeven_win_pct, 1) + "%"
            : "无法计算"
        )
      );
      row.appendChild(main);
      if (plan.entry != null) {
        const levels = document.createElement("div");
        levels.className = "levels";
        levels.textContent = 
          "入场 " + fmt(plan.entry, 2) + " / 止损 " + fmt(plan.stop, 2) + " / 目标 " + fmt(plan.target, 2) +
          (plan.stop_atr == null ? "" : " · 止损距离 " + fmt(plan.stop_atr, 2) + "×ATR");
        row.appendChild(levels);
      }
      (plan.warnings || []).forEach(function (text) {
        const warning = document.createElement("div");
        warning.className = "warn";
        warning.textContent = "⚠ " + text;
        row.appendChild(warning);
      });
      return row;
    });
    (check.citation_warnings || []).forEach(function (text) {
      const warning = document.createElement("div");
      warning.className = "plan warn";
      warning.textContent = "⚠ " + text;
      rows.push(warning);
    });
    const body = $("#checkBody");
    body.replaceChildren.apply(body, rows);
  }

  function resetStreamView(message) {
    state.analysisText = "";
    state.planCheck = null;
    state.renderQueued = false;
    $("#analysis").textContent = message;
    $("#streamMeta").textContent = "";
    renderCheck(null);
  }

  function parseSseBuffer(buffer, onEvent) {
    const parts = buffer.split("\n\n");
    const rest = parts.pop();
    parts.forEach(function (block) {
      let eventName = "message";
      const dataLines = [];
      block.split("\n").forEach(function (line) {
        if (line.indexOf("event:") === 0) eventName = line.slice(6).trim();
        if (line.indexOf("data:") === 0) dataLines.push(line.slice(5).trim());
      });
      if (!dataLines.length) return;
      let data = dataLines.join("\n");
      try {
        data = JSON.parse(data);
      } catch (_err) {
        /* keep string */
      }
      onEvent(eventName, data);
    });
    return rest;
  }

  function showBackendStopped(stopped, text) {
    state.backendStopped = stopped;
    const note = $("#stoppedNote");
    if (note) {
      note.hidden = !stopped;
      note.textContent = stopped ? text : "";
    }
    if (stopped) {
      const card = $(".card");
      card.classList.remove("collapsed");
      $("#latency").textContent = text === STOPPED_TEXT ? "后端已停止" : "后端未运行";
    }
  }

  const STOPPED_TEXT = "本地后端已停止，双击 start_backend.bat 可重新启动。";

  function onShutdownReply(reply) {
    if (reply && reply.ok) {
      showBackendStopped(true, STOPPED_TEXT);
      return;
    }
    if (reply && reply.status) {
      // Backend answered but refused (e.g. 403); it is still running.
      $("#latency").textContent = "停止失败 HTTP " + reply.status;
      return;
    }
    showBackendStopped(true, "后端未运行或已停止");
  }

  function shutdownBackend() {
    stopStream();
    state.generation += 1;
    state.streaming = false;
    if (chrome && chrome.runtime && chrome.runtime.sendMessage) {
      try {
        chrome.runtime.sendMessage({ type: "shutdown" }, function (reply) {
          if (chrome.runtime.lastError || !reply) {
            shutdownViaFetch();
            return;
          }
          onShutdownReply(reply);
        });
        return;
      } catch (_err) {
        /* fall through to direct fetch */
      }
    }
    shutdownViaFetch();
  }

  function shutdownViaFetch() {
    const base = String(state.settings.backendUrl || DEFAULTS.backendUrl).replace(/\/$/, "");
    fetch(base + "/api/shutdown", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-T212-Overlay-Action": "shutdown" },
      body: "{}",
    })
      .then(function (res) {
        onShutdownReply({ ok: res.ok, status: res.status });
      })
      .catch(function () {
        onShutdownReply(null);
      });
  }

  function stopStream() {
    if (state.streamPort) {
      try {
        state.streamPort.disconnect();
      } catch (_err) {
        /* ignore */
      }
      state.streamPort = null;
    }
    state.streaming = false;
  }

  function applyStreamEvent(eventName, data) {
    if (eventName === "kline" && data) {
      renderKline(data);
    } else if (eventName === "cached_snapshot" && data) {
      renderPrewarm(data.age_sec, data.snapshot, data.ignored_mismatch ? data.reason : null);
    } else if (eventName === "delta" && data && data.text) {
      if (data.ttft_ms != null) {
        $("#streamMeta").textContent = "Live stream · 首字 " + Math.round(data.ttft_ms) + "ms";
        $("#latency").textContent = "Live stream";
      }
      state.analysisText += data.text;
      queueAnalysisRender();
    } else if (eventName === "plan_check" && data) {
      state.planCheck = data;
      renderAnalysis();
      renderCheck(data);
    } else if (eventName === "notice" && data) {
      $("#analysis").textContent = data.message || "";
    } else if (eventName === "error") {
      state.streaming = false;
      state.analysisText += "\n[流式错误] " + ((data && data.message) || data || "");
      renderAnalysis();
    } else if (eventName === "done") {
      state.streaming = false;
      renderAnalysisIfText();
      if (!state.prewarmUsable) scheduleSnapshot(3);
    }
  }

  function renderAnalysisIfText() {
    if (state.analysisText) renderAnalysis();
  }

  function loadSnapshot() {
    const generation = state.generation;
    if (!state.symbol || !chrome || !chrome.runtime || !chrome.runtime.sendMessage) return;
    chrome.runtime.sendMessage({ type: "snapshot", symbol: state.symbol }, function (reply) {
      void chrome.runtime.lastError;
      if (generation !== state.generation || !reply || !reply.ok || !reply.data) return;
      if (reply.data.cached) renderPrewarm(reply.data.age_sec, reply.data.snapshot, null);
    });
  }

  // Shows candles even while the quote panel is collapsed and no analysis can run.
  function loadKline() {
    const symbol = state.symbol;
    if (!state.symbol || !chrome || !chrome.runtime || !chrome.runtime.sendMessage) return;
    const companyName = state.quote ? state.quote.companyName : null;
    chrome.runtime.sendMessage({ type: "kline", symbol: state.symbol, companyName: companyName }, function (reply) {
      void chrome.runtime.lastError;
      // Still valid after an analysis has started, but the stream's own candles (checked against the
      // live price) win if they arrived first.
      if (symbol !== state.symbol || !state.klineLoading) return;
      renderKline(reply && reply.ok && reply.data ? reply.data : { status: "unavailable", reason: "后端未连接" });
    });
  }

  // The backend re-anchors a missing or mismatched prewarm in the background; pick up the result.
  function scheduleSnapshot(attempts) {
    const generation = state.generation;
    setTimeout(function () {
      if (generation !== state.generation || state.prewarmUsable) return;
      loadSnapshot();
      if (attempts > 1) scheduleSnapshot(attempts - 1);
    }, 4000);
  }

  async function streamViaFetch(payload, onEvent) {
    const base = String(state.settings.backendUrl || DEFAULTS.backendUrl).replace(/\/$/, "");
    const response = await fetch(base + "/api/analyze/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!response.ok || !response.body) throw new Error("HTTP " + response.status);
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      buffer = parseSseBuffer(buffer, onEvent);
    }
  }

  function streamViaBackground(payload, onEvent) {
    return new Promise(function (resolve, reject) {
      if (!chrome || !chrome.runtime || !chrome.runtime.connect) {
        reject(new Error("no runtime"));
        return;
      }
      const port = chrome.runtime.connect({ name: "analyze-stream" });
      state.streamPort = port;
      let buffer = "";
      port.onMessage.addListener(function (msg) {
        if (!msg) return;
        if (msg.type === "chunk") {
          buffer += msg.text || "";
          buffer = parseSseBuffer(buffer, onEvent);
        } else if (msg.type === "error") {
          onEvent("error", { message: msg.error });
        } else if (msg.type === "end") {
          resolve();
        }
      });
      port.onDisconnect.addListener(function () {
        resolve();
      });
      port.postMessage({ type: "start", payload: payload });
    });
  }

  async function startAnalysis(quote) {
    stopStream();
    state.generation += 1;
    const generation = state.generation;
    const onEvent = function (eventName, data) {
      // Late events from an earlier symbol or refresh must not reach the current card.
      if (generation === state.generation) applyStreamEvent(eventName, data);
    };
    const payload = {
      symbol: quote.symbol,
      company_name: quote.companyName,
      sell: quote.sell,
      buy: quote.buy,
      timeframe: quote.timeframe,
      change_pct: quote.changePct,
      equity_eur: Number(state.settings.equityEur),
      risk_pct: Number(state.settings.riskPct),
      fx_usd_to_eur: Number(state.settings.fxUsdToEur),
      spread_warn_bps: Number(state.settings.spreadWarnBps),
    };
    state.analyzed = true;
    resetStreamView("分析中…");
    state.streaming = true;
    try {
      await streamViaBackground(payload, onEvent);
    } catch (_err) {
      try {
        await streamViaFetch(payload, onEvent);
      } catch (err) {
        if (generation !== state.generation) return;
        $("#analysis").textContent = "后端未连接。请先启动 http://127.0.0.1:8765\n" + String(err);
        $("#latency").textContent = "离线";
      }
    }
    if (generation === state.generation) state.streaming = false;
  }

  // A tab switch updates name and price in separate steps, so wait this long before trusting the pair.
  const SETTLE_MS = 600;
  // Menus and dialogs can cover the panel for a moment; keep the card until it has been gone this long.
  const MISSING_MS = 3000;

  function switchSymbol(symbol) {
    stopStream();
    state.generation += 1;
    state.symbol = symbol;
    state.symbolSince = performance.now();
    state.analyzed = false;
    // Until the price moves on from the previous symbol, it may still be the previous symbol's price.
    state.carriedPair = state.lastPair;
    renderPrewarm(null, null, null);
    resetStreamView("等待报价…");
    renderKline(symbol ? null : { status: "unavailable", reason: "等待标的…" });
    if (symbol) {
      loadSnapshot();
      loadKline();
      setTimeout(function () {
        tick(false);
      }, SETTLE_MS + 20);
    }
  }

  function tick(force) {
    ensureHost();
    if (state.backendStopped) {
      if (!force) return;
      // Manual refresh: check whether the backend is back.
      checkBackendBack();
      return;
    }
    const t0 = performance.now();
    const quote = readQuote();
    state.quote = quote;
    const tier0 = buildTier0(quote);
    renderTier0(quote, tier0, performance.now() - t0);
    renderPrewarmAge();

    if (quote.symbol) {
      state.missingSince = 0;
      if (quote.symbol !== state.symbol) switchSymbol(quote.symbol);
    } else if (state.symbol) {
      if (!state.missingSince) state.missingSince = t0;
      if (t0 - state.missingSince >= MISSING_MS) switchSymbol(null);
      return;
    }
    if (!quote.symbol || !hasQuote(quote)) return;

    const pair = quote.sell + "/" + quote.buy;
    if (pair !== state.carriedPair) state.carriedPair = "";
    state.lastPair = pair;

    if (!state.quoteDiagSent) {
      state.quoteDiagSent = true;
      sendDomDiag(true);
    }
    if (force || (!state.analyzed && !state.carriedPair && performance.now() - state.symbolSince >= SETTLE_MS)) startAnalysis(quote);
  }

  let debounceTimer = null;
  function scheduleTick() {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(function () {
      tick(false);
    }, 120);
  }

  function observe() {
    const observer = new MutationObserver(function (mutations) {
      for (let i = 0; i < mutations.length; i += 1) {
        const target = mutations[i].target;
        if (host && (target === host || (target && host.contains(target)))) continue;
        scheduleTick();
        return;
      }
    });
    observer.observe(document.documentElement, {
      subtree: true,
      childList: true,
      characterData: true,
    });
  }

  let diagCount = 0;
  let lastDiagAt = 0;
  function sendDomDiag(force) {
    if (!location || location.hostname !== "app.trading212.com") return;
    if (!T212Extractor || !T212Extractor.collectDomDiagnostic) return;
    const now = Date.now();
    if (!force && (diagCount >= 2 || now - lastDiagAt < 1800)) return;
    diagCount += 1;
    lastDiagAt = now;
    try {
      const payload = T212Extractor.collectDomDiagnostic(document);
      if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
        chrome.runtime.sendMessage({ type: "dom-diag", payload: payload }, function () {
          void chrome.runtime.lastError;
        });
        return;
      }
      const base = String(state.settings.backendUrl || DEFAULTS.backendUrl).replace(/\/$/, "");
      fetch(base + "/api/debug/dom", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }).catch(function () {});
    } catch (_err) {}
  }

  async function boot() {
    state.settings = await storageGet();
    ensureHost();
    tick(true);
    setTimeout(function () { sendDomDiag(false); }, 800);
    setTimeout(function () { if (!state.symbol) sendDomDiag(false); }, 2800);
    observe();
    setInterval(function () {
      tick(false);
    }, 1500);
    if (chrome && chrome.storage && chrome.storage.onChanged) {
      chrome.storage.onChanged.addListener(function () {
        storageGet().then(function (items) {
          state.settings = items;
          tick(false);
        });
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
