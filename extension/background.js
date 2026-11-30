// 背景服務：呼叫後端 API、截圖存證、右鍵選單、替彈出視窗注入並觸發檢查。

// enabled：外掛總開關（關閉時完全不動作）；aiEnabled：是否使用 AI 判斷（關閉時只用規則比對）
const DEFAULTS = { apiBase: "http://127.0.0.1:8000", autoRun: true, largeText: false, enabled: true, aiEnabled: true };

async function getSettings() {
  return { ...DEFAULTS, ...(await chrome.storage.sync.get(Object.keys(DEFAULTS))) };
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: "check-selection",
    title: "用廣告照妖鏡檢查選取的文字",
    contexts: ["selection"],
  });
});

async function ensureInjected(tabId) {
  try {
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId },
      func: () => Boolean(window.__claimCheckerLoaded),
    });
    if (result) return true;
    await chrome.scripting.insertCSS({ target: { tabId }, files: ["content.css"] });
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
    return true;
  } catch (e) {
    return false; // chrome:// 等頁面無法注入
  }
}

// 彈出視窗的「檢查這個頁面」：在任何網站手動檢查目前分頁
async function checkActiveTab() {
  const settings = await getSettings();
  if (!settings.enabled) return { ok: false, error: "外掛目前是關閉的，請先開啟。" };
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) return { ok: false, error: "找不到目前的分頁。" };
  if (!(await ensureInjected(tab.id))) return { ok: false, error: "這個頁面（例如瀏覽器內建頁面）無法檢查。" };
  chrome.tabs.sendMessage(tab.id, { type: "run", manual: true });
  return { ok: true };
}

// 右鍵選單：檢查選取的文字（例如社群或 LINE 網頁版看到的廣告）
chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "check-selection" || !tab) return;
  if (!(await getSettings()).enabled) return;   // 外掛關閉時右鍵選單不動作
  if (!(await ensureInjected(tab.id))) return;
  chrome.tabs.sendMessage(tab.id, { type: "runSelection", text: info.selectionText || "" });
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    const settings = await getSettings();
    try {
      if (msg.type === "settings") {
        sendResponse({ ok: true, settings });
      } else if (msg.type === "analyze") {
        const res = await fetch(`${settings.apiBase}/analyze`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(msg.payload),
        });
        if (!res.ok) throw new Error(`後端回應 ${res.status}`);
        sendResponse({ ok: true, data: await res.json() });
      } else if (msg.type === "feedback") {
        await fetch(`${settings.apiBase}/feedback`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(msg.payload),
        });
        sendResponse({ ok: true });
      } else if (msg.type === "screenshot") {
        const dataUrl = await chrome.tabs.captureVisibleTab(sender.tab.windowId, { format: "png" });
        const d = new Date();
        const pad = (n) => String(n).padStart(2, "0");
        const stamp = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}_${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
        const filename = `違規廣告存證/存證_${stamp}.png`;
        await chrome.downloads.download({ url: dataUrl, filename, saveAs: false });
        sendResponse({ ok: true, filename });
      } else if (msg.type === "health") {
        // 讓內容腳本知道後端是否啟用 AI，決定要不要送圖片；3 秒逾時避免拖慢頁面
        const res = await fetch(`${settings.apiBase}/health`, { signal: AbortSignal.timeout(3000) });
        sendResponse({ ok: true, data: await res.json() });
      } else if (msg.type === "checkActiveTab") {
        sendResponse(await checkActiveTab());
      } else if (msg.type === "openOptions") {
        chrome.runtime.openOptionsPage();
        sendResponse({ ok: true });
      }
    } catch (e) {
      sendResponse({ ok: false, error: String(e.message || e) });
    }
  })();
  return true; // 非同步回應
});
