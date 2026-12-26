const DEFAULTS = {
  backendUrl: "http://127.0.0.1:8765",
  symbolSelector: "",
  sellSelector: "",
  buySelector: "",
};

function $(id) {
  return document.getElementById(id);
}

chrome.storage.sync.get(DEFAULTS, (items) => {
  $("backendUrl").value = items.backendUrl || DEFAULTS.backendUrl;
  $("symbolSelector").value = items.symbolSelector || "";
  $("sellSelector").value = items.sellSelector || "";
  $("buySelector").value = items.buySelector || "";
});

chrome.runtime.sendMessage({ type: "health" }, (resp) => {
  const el = $("status");
  if (!resp || !resp.ok) {
    el.textContent = "后端离线。请先运行 start_backend.bat / .ps1";
    return;
  }
  const data = resp.data || {};
  el.textContent =
    "模式 " +
    (data.mode || "?") +
    " · 模型 " +
    (data.model || "?") +
    " · 缓存 " +
    Object.keys(data.cache_ages || {}).length +
    " 只";
});

$("save").addEventListener("click", () => {
  chrome.storage.sync.set({
    backendUrl: $("backendUrl").value.trim() || DEFAULTS.backendUrl,
    symbolSelector: $("symbolSelector").value.trim(),
    sellSelector: $("sellSelector").value.trim(),
    buySelector: $("buySelector").value.trim(),
  });
  $("status").textContent = "已保存选择器覆盖。刷新交易页后生效。";
});

$("demo").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "open-demo" });
});

$("options").addEventListener("click", () => {
  chrome.runtime.openOptionsPage();
});
