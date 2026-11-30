// 預覽模式：沒安裝外掛時（例如比賽現場用評審的電腦），在網址加上 ?preview=1，
// 直接把外掛的 content.js 載入頁面，並以這個替身取代 chrome.* API。
(function () {
  if (!new URLSearchParams(location.search).has("preview")) return;
  setTimeout(() => {
    if (document.getElementById("cc-root")) return; // 已安裝外掛
    const API = (localStorage.getItem("cc-api") || "http://127.0.0.1:8000");
    const listeners = [];
    // 預覽模式的設定：存在 localStorage，並模擬 chrome.storage.onChanged，讓開關即時生效
    const KEY = "cc-sync";
    const readSync = () => { try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch { return {}; } };
    const changeListeners = [];
    window.chrome = window.chrome || {};
    window.chrome.runtime = {
      lastError: undefined,
      onMessage: { addListener: (fn) => listeners.push(fn) },
      sendMessage(msg, cb) {
        (async () => {
          try {
            if (msg.type === "settings") return cb({ ok: true, settings: { apiBase: API, autoRun: true, largeText: false, enabled: true, aiEnabled: true, ...readSync() } });
            if (msg.type === "analyze" || msg.type === "feedback") {
              const r = await fetch(`${API}/${msg.type}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(msg.payload) });
              if (!r.ok) throw new Error(`後端回應 ${r.status}`);
              return cb({ ok: true, data: await r.json() });
            }
            if (msg.type === "health") {
              const r = await fetch(`${API}/health`);
              return cb({ ok: true, data: await r.json() });
            }
            if (msg.type === "screenshot") return cb({ ok: false, error: "預覽模式不支援截圖，請安裝外掛" });
            return cb({ ok: true });
          } catch (e) { cb({ ok: false, error: String(e.message || e) }); }
        })();
      },
    };
    window.chrome.storage = {
      sync: {
        get(_keys, cb) { const v = readSync(); if (cb) cb(v); return Promise.resolve(v); },
        set(obj) {
          const old = readSync();
          localStorage.setItem(KEY, JSON.stringify({ ...old, ...obj }));
          const changes = {};
          for (const k in obj) if (old[k] !== obj[k]) changes[k] = { oldValue: old[k], newValue: obj[k] };
          if (Object.keys(changes).length) changeListeners.forEach((fn) => fn(changes, "sync"));
          return Promise.resolve();
        },
      },
      onChanged: { addListener: (fn) => changeListeners.push(fn) },
    };
    // 預覽模式沒有工具列圖示：外掛關閉時，在頁面角落放一個重新開啟的小按鈕
    const reopen = document.createElement("button");
    reopen.textContent = "預覽模式：重新開啟外掛";
    reopen.style.cssText = "position:fixed;left:12px;bottom:12px;z-index:2147483645;display:none;padding:6px 12px;border-radius:8px;border:1px solid #888;background:#fff;color:#222;cursor:pointer;font:14px sans-serif";
    reopen.addEventListener("click", () => window.chrome.storage.sync.set({ enabled: true }));
    document.body.appendChild(reopen);
    changeListeners.push((c) => { if (c.enabled) reopen.style.display = c.enabled.newValue === false ? "block" : "none"; });
    if (readSync().enabled === false) reopen.style.display = "block";
    const css = document.createElement("link");
    css.rel = "stylesheet"; css.href = "../extension/content.css";
    document.head.appendChild(css);
    const s = document.createElement("script");
    s.src = "../extension/content.js?v=" + Date.now(); // 避免瀏覽器快取舊版外掛
    document.body.appendChild(s);
  }, 800);
})();
