/* Read-only service worker: proxy local backend calls. No tab scripting beyond messaging. */

const DEFAULT_BACKEND = "http://127.0.0.1:8765";

async function backendBase() {
  const stored = await chrome.storage.sync.get({ backendUrl: DEFAULT_BACKEND });
  return String(stored.backendUrl || DEFAULT_BACKEND).replace(/\/$/, "");
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || !message.type) return undefined;

  if (message.type === "health") {
    backendBase()
      .then((base) => fetch(base + "/health"))
      .then((res) => res.json())
      .then((data) => sendResponse({ ok: true, data }))
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }

  if (message.type === "snapshot") {
    const symbol = encodeURIComponent(message.symbol || "");
    backendBase()
      .then((base) => fetch(base + "/api/snapshot/" + symbol))
      .then((res) => res.json())
      .then((data) => sendResponse({ ok: true, data }))
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }

  if (message.type === "kline") {
    const query = message.companyName ? "?company_name=" + encodeURIComponent(message.companyName) : "";
    backendBase()
      .then((base) => fetch(base + "/api/kline/" + encodeURIComponent(message.symbol || "") + query))
      .then((res) => res.json())
      .then((data) => sendResponse({ ok: true, data }))
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }

  if (message.type === "shutdown") {
    backendBase()
      .then((base) =>
        fetch(base + "/api/shutdown", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-T212-Overlay-Action": "shutdown" },
          body: "{}",
        })
      )
      .then((res) => sendResponse({ ok: res.ok, status: res.status }))
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }

  if (message.type === "dom-diag") {
    backendBase()
      .then((base) =>
        fetch(base + "/api/debug/dom", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(message.payload || {}),
        })
      )
      .then((res) => res.json())
      .then((data) => sendResponse({ ok: true, data }))
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }

  if (message.type === "open-demo") {
    backendBase()
      .then(async (base) => {
        try {
          const ping = await fetch(base + "/health");
          if (ping.ok) {
            await chrome.tabs.create({ url: base + "/demo" });
            sendResponse({ ok: true, url: base + "/demo" });
            return;
          }
        } catch (_err) {
          /* fall through to packaged fixture */
        }
        const url = chrome.runtime.getURL("demo_fixture.html");
        await chrome.tabs.create({ url });
        sendResponse({ ok: true, url });
      })
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }

  return undefined;
});

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "analyze-stream") return;

  let abort = null;

  port.onDisconnect.addListener(() => {
    if (abort) abort.abort();
  });

  port.onMessage.addListener(async (message) => {
    if (!message || message.type !== "start") return;
    abort = new AbortController();
    try {
      const base = await backendBase();
      const response = await fetch(base + "/api/analyze/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(message.payload || {}),
        signal: abort.signal,
      });
      if (!response.ok || !response.body) {
        port.postMessage({ type: "error", error: "HTTP " + response.status });
        port.postMessage({ type: "end" });
        return;
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        port.postMessage({ type: "chunk", text: decoder.decode(value, { stream: true }) });
      }
      port.postMessage({ type: "end" });
    } catch (err) {
      if (err && err.name === "AbortError") return;
      port.postMessage({ type: "error", error: String(err) });
      port.postMessage({ type: "end" });
    }
  });
});
