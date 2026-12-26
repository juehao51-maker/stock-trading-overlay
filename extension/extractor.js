(function (root) {
  "use strict";

  const NAME_TO_TICKER = {
    ORACLE: "ORCL",
    STRATEGY: "MSTR",
    NVIDIA: "NVDA",
    ANTHROPIC: "ANT",
    SANDISK: "SNDK",
    TESLA: "TSLA",
    IREN: "IREN",
    "MICRON TECHNOLOGY": "MU",
    MICRON: "MU",
    "BLOOM ENERGY": "BE",
    SPACEX: "SPCX",
    "MARVELL TECHNOLOGY": "MRVL",
    MARVELL: "MRVL",
    COREWEAVE: "CRWV",
    "CRITICAL METALS": "CRML",
    ROBLOX: "RBLX",
    INTEL: "INTC",
    LUMENTUM: "LITE",
    COHERENT: "COHR",
    NEBIUS: "NBIS",
    "LAM RESEARCH": "LRCX",
    AMD: "AMD",
    MODERNA: "MRNA",
    APPLE: "AAPL",
    MICROSOFT: "MSFT",
    AMAZON: "AMZN",
    GOOGLE: "GOOGL",
    ALPHABET: "GOOGL",
    META: "META",
    PALANTIR: "PLTR",
    COINBASE: "COIN",
  };

  const KNOWN_TICKERS = {};
  Object.keys(NAME_TO_TICKER).forEach(function (k) {
    KNOWN_TICKERS[NAME_TO_TICKER[k]] = true;
  });

  const TIMEFRAME_RE = /^(1m|3m|5m|15m|30m|1h|2h|4h|1D|1W|1M|MAX)$/i;
  const TICKER_RE = /^[A-Z]{1,6}(?:\.[A-Z]{1,2})?$/;
  const UI_WORDS = new Set(
    ("SELL BUY CFD MAX USD EUR GBP AI FEED FOLLOW CLOSE AT LOG AUTO ALL SEE NEWS NEW OUT OK LIVE OPEN " +
      "HIGH LOW VOL QTY SL TP MIN STOP LIMIT UP DOWN USA SEC FED CEO IPO ETF RSI MACD EMA SMA PRO HOT TOP")
      .split(" ")
  );

  // data-testid values seen in the live Trading 212 page.
  const SEL = {
    ticker: '[data-testid="instrument-title-ticker"]',
    title: '[data-testid="instrument-header-title"]',
    tile: '[data-testid^="watchlist-instrument-tile-"]',
    tileName: '[data-testid="tile-instrument-name"]',
    tileTicker: '[data-testid="tile-instrument-ticker"]',
    overlay: "#t212-grok-overlay-host",
  };
  // Account header and portfolio widgets hold balances and must never be read.
  const PRIVATE_SEL =
    '[data-testid="app-header"],[data-testid*="portfolio"],[data-testid*="account"],[data-testid*="balance"]';
  const EXCLUDED_SEL = SEL.tile + "," + SEL.overlay + "," + PRIVATE_SEL;

  const DEAL_RE =
    /^SELL\s*[$€£¥]?\s*(\d[\d,]*(?:\.\d+)?)[^\d$€£¥]{0,16}BUY\s*[$€£¥]?\s*(\d[\d,]*(?:\.\d+)?)$/i;
  const CHANGE_RE = /([↗↑▲↘↓▼+\-−])?\s*[$€£¥]?\s*(\d[\d,]*(?:\.\d+)?)\s*\(\s*([+\-−])?\s*(\d+(?:\.\d+)?)\s*%\s*\)/;

  function textOf(node) {
    if (!node) return "";
    const raw = node.textContent != null ? node.textContent : node.innerText || "";
    return String(raw)
      .replace(/\u00a0/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function cleanSymbolCandidate(value) {
    if (!value) return "";
    return String(value)
      .replace(/\u00a0/g, " ")
      .replace(/^[\s•●·▪▸▾▼▲►×\-–—|]+(?=\s|$)/g, "")
      .replace(/^[\s•●·▪▸▾▼▲►]+/g, "")
      .replace(/[\s•●·▪▸▾▼▲►×✕✖]+$/g, "")
      .replace(/\s+v$/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function parsePrice(text) {
    if (root.T212Tier0 && root.T212Tier0.parsePrice) {
      return root.T212Tier0.parsePrice(text);
    }
    if (text == null) return null;
    const raw = String(text).replace(/\u00a0/g, " ").trim();
    const match = raw.match(
      /[-+]?(?:[$€£¥]\s*)?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?(?:[$€£¥]\s*)?\d+(?:\.\d+)?/
    );
    if (!match) return null;
    const value = Number(match[0].replace(/[$€£¥,\s]/g, ""));
    return Number.isFinite(value) ? value : null;
  }

  function normalizeTicker(value, strict) {
    if (!value) return null;
    const raw = cleanSymbolCandidate(value);
    if (!raw) return null;
    const upper = raw.toUpperCase();
    if (UI_WORDS.has(upper) || TIMEFRAME_RE.test(upper)) return null;
    if (NAME_TO_TICKER[upper]) return NAME_TO_TICKER[upper];
    if (strict) {
      if (KNOWN_TICKERS[upper]) return upper;
      return null;
    }
    if (TICKER_RE.test(upper)) return upper;
    return null;
  }

  function closest(el, selector) {
    return el && el.closest ? el.closest(selector) : null;
  }

  function queryOverride(doc, selector) {
    if (!selector) return null;
    try {
      return doc.querySelector(selector);
    } catch (_err) {
      return null;
    }
  }

  function computed(doc, el) {
    const win = doc.defaultView;
    return win && win.getComputedStyle ? win.getComputedStyle(el) : null;
  }

  function onScreen(doc, el) {
    const rect = el.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4) return false;
    const win = doc.defaultView;
    if (rect.right <= 0 || rect.bottom <= 0 || rect.left >= win.innerWidth || rect.top >= win.innerHeight) {
      return false;
    }
    const cs = computed(doc, el);
    return !cs || (cs.display !== "none" && cs.visibility !== "hidden" && Number(cs.opacity) !== 0);
  }

  // Topmost page element at a point, looking through this extension's own overlay.
  function topElementAt(doc, x, y) {
    const stack = doc.elementsFromPoint(x, y);
    for (let i = 0; i < stack.length; i += 1) {
      if (!closest(stack[i], SEL.overlay)) return stack[i];
    }
    return null;
  }

  // The full-screen chart sits on top of the home layout, whose panels keep valid sizes and styles.
  // Only a hit test tells the panel in front from the one still mounted behind it.
  function isFront(doc, el) {
    if (!el || !onScreen(doc, el)) return false;
    const rect = el.getBoundingClientRect();
    const win = doc.defaultView;
    const y = rect.top + rect.height / 2;
    if (y < 0 || y >= win.innerHeight) return false;
    const hits = [0.15, 0.5, 0.85].filter(function (fraction) {
      const x = rect.left + rect.width * fraction;
      if (x < 0 || x >= win.innerWidth) return false;
      const hit = topElementAt(doc, x, y);
      return !!hit && (el.contains(hit) || hit.contains(el));
    });
    return hits.length >= 2;
  }

  function usable(doc, el) {
    return !!el && !closest(el, EXCLUDED_SEL) && isFront(doc, el);
  }

  function firstUsable(doc, rootNode, selector) {
    return (
      Array.from(rootNode.querySelectorAll(selector)).find(function (el) {
        return usable(doc, el);
      }) || null
    );
  }

  function textNodes(doc, rootNode, test) {
    const out = [];
    const walker = doc.createTreeWalker(rootNode, 4);
    let node = walker.nextNode();
    while (node) {
      const value = String(node.nodeValue || "").trim();
      const parent = node.parentElement;
      if (value && parent && !/^(SCRIPT|STYLE|NOSCRIPT)$/.test(parent.tagName) && test(value)) out.push(parent);
      node = walker.nextNode();
    }
    return out;
  }

  // Smallest front element whose whole text is "Sell $x Buy $y", so both prices come from one panel.
  function findDeal(doc) {
    const labels = textNodes(doc, doc.body, function (value) {
      return /^SELL\b/i.test(value);
    });
    for (let i = 0; i < labels.length; i += 1) {
      if (closest(labels[i], EXCLUDED_SEL)) continue;
      let node = labels[i];
      for (let depth = 0; depth < 8 && node && node !== doc.body; depth += 1) {
        const text = textOf(node);
        if (text.length > 64) break;
        const match = text.match(DEAL_RE);
        if (match) {
          const sell = parsePrice(match[1]);
          const buy = parsePrice(match[2]);
          if (sell > 0 && buy >= sell && isFront(doc, node)) return { node: node, sell: sell, buy: buy };
          break;
        }
        node = node.parentElement;
      }
    }
    return null;
  }

  function tickerFromExactNode(el) {
    const token = cleanSymbolCandidate(textOf(el)).toUpperCase();
    return /^[A-Z][A-Z0-9.]{0,9}$/.test(token) ? token : normalizeTicker(token, true);
  }

  function cleanCompanyName(text) {
    const name = String(text || "").replace(/\s+/g, " ").trim();
    return name && name.length <= 60 ? name : null;
  }

  // Name -> ticker labels of the user's own watchlist. Watchlist prices are never read.
  function watchlistNames(doc) {
    const names = {};
    doc.querySelectorAll(SEL.tile).forEach(function (tile) {
      const name = tile.querySelector(SEL.tileName);
      const ticker = tile.querySelector(SEL.tileTicker);
      if (name && ticker) names[textOf(name).toUpperCase()] = tickerFromExactNode(ticker);
    });
    return names;
  }

  function resolveName(names, text) {
    return normalizeTicker(text, true) || names[cleanSymbolCandidate(text).toUpperCase()] || null;
  }

  // Identity of the panel that owns the quote: exact ids first, then a known name just above the quote.
  function identityNearDeal(doc, deal, names) {
    const top = deal.node.getBoundingClientRect().top;
    let node = deal.node.parentElement;
    for (let depth = 0; depth < 14 && node && node !== doc.body; depth += 1) {
      const ticker = firstUsable(doc, node, SEL.ticker);
      const title = firstUsable(doc, node, SEL.title);
      const symbol = ticker ? tickerFromExactNode(ticker) : title ? resolveName(names, textOf(title)) : null;
      if (symbol) return { symbol: symbol, companyName: title ? cleanCompanyName(textOf(title)) : null };
      node = node.parentElement;
    }

    node = deal.node.parentElement;
    for (let depth = 0; depth < 6 && node && node !== doc.body; depth += 1) {
      const labels = textNodes(doc, node, function (value) {
        return value.length <= 40;
      }).filter(function (el) {
        const rect = el.getBoundingClientRect();
        return rect.top < top && top - rect.top < 160 && usable(doc, el);
      });
      let symbol = null;
      let companyName = null;
      labels.forEach(function (el) {
        const text = cleanSymbolCandidate(textOf(el));
        const found = resolveName(names, text);
        if (!found || (symbol && found !== symbol)) return;
        symbol = found;
        if (text.toUpperCase() !== found) companyName = cleanCompanyName(text);
      });
      if (symbol) return { symbol: symbol, companyName: companyName };
      node = node.parentElement;
    }
    return null;
  }

  function rgbOf(color) {
    const parts = String(color || "").match(/\d+(?:\.\d+)?/g);
    return parts && parts.length >= 3 ? parts.slice(0, 3).map(Number) : null;
  }

  // Chart tabs: use the selected flag when present, otherwise the topmost coloured name
  // (inactive tabs are white or grey).
  function activeTab(doc, names) {
    const tabs = textNodes(doc, doc.body, function (value) {
      return value.length <= 40 && !!resolveName(names, value);
    }).filter(function (el) {
      return usable(doc, el);
    });
    const selected = tabs.find(function (el) {
      return closest(el, '[aria-selected="true"],[aria-current="page"],[data-active="true"],[data-selected="true"]');
    });
    const coloured = tabs
      .filter(function (el) {
        const rgb = rgbOf((computed(doc, el) || {}).color);
        return !!rgb && Math.max.apply(null, rgb) - Math.min.apply(null, rgb) > 60;
      })
      .sort(function (a, b) {
        return a.getBoundingClientRect().top - b.getBoundingClientRect().top;
      });
    const tab = selected || coloured[0];
    if (!tab) return null;
    const text = cleanSymbolCandidate(textOf(tab));
    const symbol = resolveName(names, text);
    return { symbol: symbol, companyName: text.toUpperCase() === symbol ? null : cleanCompanyName(text) };
  }

  // The range bar (5y 3y 1y 3m 1m 5d 1d) is not the candle interval, and the real interval lives inside
  // the chart iframe. Without a labelled, selected interval control the answer is "unknown".
  function extractTimeframe(doc, overrideSelector) {
    const override = queryOverride(doc, overrideSelector);
    if (override) return textOf(override) || null;
    const nodes = Array.from(
      doc.querySelectorAll('#timeframe,[data-testid*="timeframe"],[data-testid*="chart-interval"]')
    );
    const node = nodes.find(function (el) {
      return TIMEFRAME_RE.test(textOf(el)) && usable(doc, el);
    });
    return node ? textOf(node) : null;
  }

  function signFromColor(color) {
    const rgb = rgbOf(color);
    if (!rgb) return null;
    const red = rgb[0];
    const green = rgb[1];
    if (red > green * 1.3 && red > 100) return -1;
    if (green > red * 1.3 && green > 100) return 1;
    return null;
  }

  // Trading 212 may draw the arrow as an icon, so the text can lack a sign; then the text colour decides.
  // An unknown direction gives null instead of a guess.
  function parseChange(text, color) {
    const match = String(text || "").match(CHANGE_RE);
    if (!match) return { changeAbs: null, changePct: null };
    const mark = match[1] || match[3];
    const abs = Number(match[2].replace(/,/g, ""));
    const pct = Number(match[4]);
    const sign = pct === 0 ? 1 : mark ? (/[↘↓▼\-−]/.test(mark) ? -1 : 1) : signFromColor(color);
    if (!sign) return { changeAbs: null, changePct: null };
    return { changeAbs: sign * abs, changePct: sign * pct };
  }

  function extractChange(doc, overrideSelector, deal) {
    const override = queryOverride(doc, overrideSelector);
    if (override) return parseChange(textOf(override), (computed(doc, override) || {}).color);
    const none = { changeAbs: null, changePct: null };
    if (!deal) return none;
    const dealRect = deal.node.getBoundingClientRect();
    let node = deal.node.parentElement;
    for (let depth = 0; depth < 5 && node && node !== doc.body; depth += 1) {
      const labels = textNodes(doc, node, function (value) {
        return value.indexOf("%") >= 0;
      });
      for (let i = 0; i < labels.length; i += 1) {
        const rect = labels[i].getBoundingClientRect();
        if (rect.top < dealRect.top || rect.top - dealRect.bottom > 90 || !usable(doc, labels[i])) continue;
        let el = labels[i];
        for (let up = 0; up < 4 && el && el !== node.parentElement; up += 1) {
          const text = textOf(el);
          if (text.length > 60) break;
          if (CHANGE_RE.test(text)) return parseChange(text, (computed(doc, labels[i]) || {}).color);
          el = el.parentElement;
        }
      }
      node = node.parentElement;
    }
    return none;
  }

  function extractFromDocument(doc, overrides) {
    const cfg = overrides || {};
    const result = {
      symbol: null,
      companyName: null,
      sell: null,
      buy: null,
      timeframe: null,
      changePct: null,
      changeAbs: null,
      source: "front-panel",
    };
    if (!doc || !doc.body) return result;

    const names = watchlistNames(doc);
    const deal = findDeal(doc);
    let identity = deal ? identityNearDeal(doc, deal, names) : null;
    if (!identity) {
      const ticker = firstUsable(doc, doc.body, SEL.ticker);
      const title = firstUsable(doc, doc.body, SEL.title);
      if (ticker && tickerFromExactNode(ticker)) {
        identity = {
          symbol: tickerFromExactNode(ticker),
          companyName: title ? cleanCompanyName(textOf(title)) : null,
        };
      }
    }
    if (!identity) identity = activeTab(doc, names);
    if (identity) {
      result.symbol = identity.symbol;
      result.companyName = identity.companyName;
    }
    if (deal) {
      result.sell = deal.sell;
      result.buy = deal.buy;
    }

    const symbolNode = queryOverride(doc, cfg.symbolSelector);
    const sellNode = queryOverride(doc, cfg.sellSelector);
    const buyNode = queryOverride(doc, cfg.buySelector);
    if (symbolNode) {
      result.symbol = normalizeTicker(textOf(symbolNode), false) || textOf(symbolNode);
      result.companyName = null;
    }
    if (sellNode) result.sell = parsePrice(textOf(sellNode));
    if (buyNode) result.buy = parsePrice(textOf(buyNode));
    if (symbolNode || sellNode || buyNode) result.source = "override";

    result.timeframe = extractTimeframe(doc, cfg.timeframeSelector);
    const change = extractChange(doc, cfg.changeSelector, deal);
    result.changeAbs = change.changeAbs;
    result.changePct = change.changePct;
    return result;
  }

  // Structure sample for selector tuning. Front elements first; account and portfolio nodes are skipped.
  function collectDomDiagnostic(doc) {
    const keepId = /(sell|buy|tab|symbol|ticker|instrument|deviation|interval|timeframe|chart|deal|quote)/i;
    const front = [];
    const behind = [];
    const elements = doc.querySelectorAll("body *");
    for (let i = 0; i < elements.length; i += 1) {
      const el = elements[i];
      const text = textOf(el);
      const testid = el.getAttribute("data-testid");
      if (!text || text.length > 48) continue;
      if (!(testid && keepId.test(testid)) && !/^(SELL|BUY)\b/i.test(text) && !CHANGE_RE.test(text) &&
          !NAME_TO_TICKER[cleanSymbolCandidate(text).toUpperCase()]) continue;
      if (closest(el, PRIVATE_SEL) || closest(el, SEL.overlay) || el.querySelector(PRIVATE_SEL)) continue;
      const rect = el.getBoundingClientRect();
      if (!rect.width || !rect.height) continue;
      const isTop = isFront(doc, el);
      const list = isTop ? front : behind;
      if (list.length >= (isTop ? 140 : 40)) continue;
      const cs = computed(doc, el);
      const chain = [];
      let parent = el.parentElement;
      for (let d = 0; d < 10 && parent; d += 1) {
        const id = parent.getAttribute("data-testid");
        if (id) chain.push(id);
        parent = parent.parentElement;
      }
      list.push({
        t: text,
        dt: testid,
        aria: el.getAttribute("aria-label"),
        sel: el.getAttribute("aria-selected"),
        front: isTop,
        x: Math.round(rect.left),
        y: Math.round(rect.top),
        w: Math.round(rect.width),
        h: Math.round(rect.height),
        color: cs ? cs.color : null,
        chain: chain,
      });
    }
    return {
      host: doc.location ? doc.location.hostname : "",
      title: doc.title,
      elementCount: elements.length,
      iframeCount: doc.querySelectorAll("iframe").length,
      extracted: extractFromDocument(doc, {}),
      matches: front.concat(behind),
    };
  }

  const api = {
    NAME_TO_TICKER: NAME_TO_TICKER,
    parsePrice: parsePrice,
    parseChange: parseChange,
    normalizeTicker: normalizeTicker,
    cleanSymbolCandidate: cleanSymbolCandidate,
    extractFromDocument: extractFromDocument,
    collectDomDiagnostic: collectDomDiagnostic,
    textOf: textOf,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  root.T212Extractor = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
