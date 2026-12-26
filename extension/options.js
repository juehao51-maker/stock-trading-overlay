const DEFAULTS = {
  equityEur: 1000,
  riskPct: 1,
  stopAtrMult: 1,
  fxUsdToEur: 0.935,
  spreadWarnBps: 10,
  timeframeSelector: "",
  changeSelector: "",
  symbolSelector: "",
  sellSelector: "",
  buySelector: "",
};

const ids = Object.keys(DEFAULTS);

chrome.storage.sync.get(DEFAULTS, (items) => {
  ids.forEach((id) => {
    document.getElementById(id).value = items[id];
  });
});

document.getElementById("save").addEventListener("click", () => {
  const patch = {};
  ids.forEach((id) => {
    const raw = document.getElementById(id).value;
    patch[id] = DEFAULTS[id] === "" || typeof DEFAULTS[id] === "string" ? raw.trim() : Number(raw);
  });
  chrome.storage.sync.set(patch, () => {
    document.getElementById("msg").textContent = "已保存。";
  });
});
