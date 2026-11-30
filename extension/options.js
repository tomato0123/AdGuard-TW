const DEFAULTS = { apiBase: "http://127.0.0.1:8000", autoRun: true, largeText: false, enabled: true, aiEnabled: true };
const $ = (id) => document.getElementById(id);

chrome.storage.sync.get(Object.keys(DEFAULTS), (saved) => {
  const s = { ...DEFAULTS, ...saved };
  $("apiBase").value = s.apiBase;
  $("autoRun").checked = s.autoRun;
  $("largeText").checked = s.largeText;
  $("enabled").checked = s.enabled;
  $("aiEnabled").checked = s.aiEnabled;
});

$("save").addEventListener("click", async () => {
  const apiBase = $("apiBase").value.trim().replace(/\/$/, "") || DEFAULTS.apiBase;
  await chrome.storage.sync.set({
    apiBase, autoRun: $("autoRun").checked, largeText: $("largeText").checked,
    enabled: $("enabled").checked, aiEnabled: $("aiEnabled").checked,
  });
  try {
    const r = await (await fetch(`${apiBase}/health`)).json();
    $("status").textContent = `已儲存。服務正常${r.ai_enabled ? "（AI 判斷已啟用）" : "（僅規則比對）"}`;
  } catch {
    $("status").textContent = "已儲存，但目前連不上分析服務。";
  }
});
