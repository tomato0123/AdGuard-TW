// 工具列彈出視窗：兩個總開關 + 檢查目前頁面。開關寫入 chrome.storage.sync，
// 各分頁的內容腳本會即時收到變更，不需要重新整理頁面。
const DEFAULTS = { enabled: true, aiEnabled: true };
const $ = (id) => document.getElementById(id);
let backendAI = null; // 後端是否有設定 AI 金鑰；null = 還不知道

function setStatus(msg) { $("status").textContent = msg || ""; }

function refresh(settings) {
  $("enabled").checked = settings.enabled;
  $("aiEnabled").checked = settings.aiEnabled && backendAI !== false;
  $("aiEnabled").disabled = !settings.enabled || backendAI === false;
  $("aiRow").classList.toggle("disabled", $("aiEnabled").disabled);
  $("check").disabled = !settings.enabled;
  $("aiHint").textContent = backendAI === false
    ? "後端還沒有設定 AI 金鑰，目前只能用規則比對"
    : "關閉後只用規則比對，不會呼叫 AI，也不讀圖片文字";
  if (!settings.enabled) setStatus("外掛已關閉，頁面上不會有任何動作。");
}

async function load() {
  const saved = await chrome.storage.sync.get(Object.keys(DEFAULTS));
  const settings = { ...DEFAULTS, ...saved };
  refresh(settings);

  chrome.runtime.sendMessage({ type: "health" }, (res) => {
    if (res?.ok) {
      backendAI = !!res.data.ai_enabled;
      $("backend").textContent = backendAI ? `已連線（AI：${res.data.ai_provider}）` : "已連線（未設定 AI）";
    } else {
      $("backend").textContent = "連不上分析服務";
    }
    chrome.storage.sync.get(Object.keys(DEFAULTS)).then((s) => refresh({ ...DEFAULTS, ...s }));
  });
}

for (const key of ["enabled", "aiEnabled"]) {
  $(key).addEventListener("change", async (e) => {
    await chrome.storage.sync.set({ [key]: e.target.checked });
    const s = { ...DEFAULTS, ...(await chrome.storage.sync.get(Object.keys(DEFAULTS))) };
    refresh(s);
    setStatus(key === "enabled"
      ? (e.target.checked ? "外掛已開啟" : "")
      : (e.target.checked ? "已開啟 AI 判斷" : "已關閉 AI 判斷，只用規則比對"));
  });
}

$("check").addEventListener("click", () => {
  setStatus("檢查中…");
  chrome.runtime.sendMessage({ type: "checkActiveTab" }, (res) => {
    if (res?.ok) window.close();          // 結果顯示在頁面右側的面板
    else setStatus(res?.error || "無法檢查這個頁面");
  });
});

$("options").addEventListener("click", () => chrome.runtime.openOptionsPage());

load();
