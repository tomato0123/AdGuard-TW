// 內容腳本：擷取商品頁 → 送後端分析 → 原文標示 + 右側燈號面板。
(() => {
  if (window.__claimCheckerLoaded) return;
  window.__claimCheckerLoaded = true;

  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "SVG", "IFRAME", "CANVAS", "TEXTAREA", "INPUT", "SELECT", "CODE"]);
  const SKIP_AREAS = "nav, footer, header, [role=navigation], [role=banner], [role=contentinfo], [aria-hidden=true]";
  const SELLER_SELECTORS = [
    "[data-seller]", ".seller-name", ".shop-name", ".store-name", "[class*='shop-name']",
    "[class*='seller'] [class*='name']", "[class*='store'] [class*='name']", "a[href*='/shop/']",
  ];
  const LEVEL_TEXT = { red: "疑似醫療效能", yellow: "疑似誇大", info: "需核對許可功效", ok: "可使用詞句" };
  const isFlag = (f) => f.level === "red" || f.level === "yellow";   // 計入燈號的可疑詞句

  const state = {
    settings: { autoRun: true, largeText: false, enabled: true, aiEnabled: true },
    result: null,
    ranges: [],        // 與 result.findings 同索引的 Range[]
    open: false,
    expanded: new Set(),
    status: "idle",    // idle / loading / done / error
    error: "",
    mode: "page",      // page / selection
    lastSignature: "",
    runs: 0,
  };

  // ---------- 擷取 ----------
  function isVisible(el) {
    if (!el) return false;
    if (el.closest("#cc-root")) return false;
    if (el.closest(SKIP_AREAS)) return false;
    return el.checkVisibility ? el.checkVisibility({ visibilityProperty: true }) : el.offsetParent !== null;
  }

  // 「不是賣家對這個商品的說明」的區塊：推薦商品、瀏覽紀錄、輪播、廣告、評論、選單。
  // 這些區塊的文字（例如其他商品的標題）混進來，會讓完全無關的頁面被誤判。
  const SKIP_CLASS_RE = /recommend|related|similar|browseitem|recentview|recently|viewed|carousel|swiper|slick|sponsor|advert|breadcrumb|(^|[\s_-])(ads?|nav|menu|footer|comments?|reviews?|rating|sidebar|aside|coupon|promo)([\s_-]|$)/i;
  const blockedCache = new WeakMap();
  const listCache = new WeakMap();

  // 一排都是「連結＋圖片／價格」的清單（推薦商品、分類選單、搜尋結果）
  function isLinkList(list) {
    if (listCache.has(list)) return listCache.get(list);
    const items = [...list.children].filter((c) => c.tagName === "LI");
    let cards = 0, anchorOnly = 0;
    for (const li of items) {
      const a = li.querySelector("a");
      if (!a) continue;
      if (li.querySelector("img") || /(\$|NT|元)\s?\d/.test(li.textContent)) cards++;
      if (a.textContent.trim().length >= li.textContent.trim().length * 0.8) anchorOnly++;
    }
    const v = items.length >= 4 && (cards >= items.length * 0.6 || anchorOnly >= items.length * 0.7);
    listCache.set(list, v);
    return v;
  }

  function isBlocked(el) {
    if (!el || el === document.body) return false;
    if (blockedCache.has(el)) return blockedCache.get(el);
    let v;
    if (el.tagName === "A") v = true;                                   // 連結文字多半是其他商品或分類的標題
    else if (SKIP_CLASS_RE.test(`${el.id} ${typeof el.className === "string" ? el.className : ""}`)) v = true;
    else if ((el.tagName === "UL" || el.tagName === "OL") && isLinkList(el)) v = true;
    else v = isBlocked(el.parentElement);
    blockedCache.set(el, v);
    return v;
  }

  function collectTextNodes() {
    const nodes = [];
    const visCache = new Map();
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        const p = node.parentElement;
        if (!p || SKIP_TAGS.has(p.tagName) || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
        if (isBlocked(p)) return NodeFilter.FILTER_REJECT;
        if (!visCache.has(p)) visCache.set(p, isVisible(p));
        return visCache.get(p) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
      },
    });
    let n;
    while ((n = walker.nextNode())) nodes.push(n);
    return nodes;
  }

  // ---------- 頁面類型：只自動分析「單一商品頁」 ----------
  function structuredSignals() {
    const types = new Set();
    for (const el of document.querySelectorAll('script[type="application/ld+json"]')) {
      try {
        const j = JSON.parse(el.textContent);
        const arr = Array.isArray(j) ? j : j["@graph"] || [j];
        for (const o of arr) [].concat(o?.["@type"] || []).forEach((t) => types.add(String(t)));
      } catch { /* 格式不對的 JSON-LD 直接略過 */ }
    }
    return {
      ld_types: [...types].slice(0, 8),
      og_type: document.querySelector("meta[property='og:type']")?.content || "",
      breadcrumb: getBreadcrumb(),
    };
  }

  // 商品分類路徑（麵包屑）：優先用 JSON-LD 的 BreadcrumbList，沒有就讀頁面上的麵包屑
  function getBreadcrumb() {
    for (const el of document.querySelectorAll('script[type="application/ld+json"]')) {
      try {
        const j = JSON.parse(el.textContent);
        const arr = Array.isArray(j) ? j : j["@graph"] || [j];
        for (const o of arr) {
          if (o?.["@type"] === "BreadcrumbList") {
            const names = (o.itemListElement || []).map((i) => i?.name || i?.item?.name).filter(Boolean);
            if (names.length) return names.map((n) => String(n).slice(0, 40)).slice(0, 8);
          }
        }
      } catch { /* 忽略 */ }
    }
    const items = [...document.querySelectorAll("[aria-label*='breadcrumb' i] a, [class*='breadcrumb' i] a, [class*='breadcrumb' i] li")];
    return [...new Set(items.map((e) => e.textContent.trim()).filter((t) => t && t.length <= 30))].slice(0, 8);
  }

  const LISTING_URL = /(\/search|[?&](q|k|key|keyword|keywords|query|searchtext)=|\/cat(egory)?\/|\/category|\/list(\/|$|\?)|searchshop|\/brands?\/)/i;
  const PRODUCT_URL = /(\/(prod|products|product|item|goods|gdsale|detail|p)\/[^/?#]+|goodsdetail|-i\.\d+\.\d+|\/item\/show)/i;
  const BUY_BTN = /(加入購物車|立即購買|直接購買|立即下單|加入購物袋|add to (cart|bag))/i;

  function pageKind() {
    const sig = structuredSignals();
    const url = location.pathname + location.search;
    const productLD = sig.ld_types.some((t) => /^(Product|Book|IndividualProduct|ProductGroup)$/.test(t));
    // 網址最可靠：搜尋頁的結構化資料也可能標成 Product（例如 PChome），所以先看網址，再看結構化資料
    if (PRODUCT_URL.test(url) && !/[?&](q|keyword|key)=/i.test(location.search)) return { kind: "product", sig };
    if (LISTING_URL.test(url)) return { kind: "listing", sig };
    if (productLD) return { kind: "product", sig };
    const cards = [...document.querySelectorAll("li, article")].slice(0, 600).filter((el) =>
      el.querySelector("a") && el.querySelector("img") && /(\$|NT\$?|元)\s?[\d,]{2,}/.test(el.textContent)).length;
    if (cards >= 12) return { kind: "listing", sig };
    const hasBuy = [...document.querySelectorAll("button, a, [role=button]")].some((b) => BUY_BTN.test(b.textContent || ""));
    if ((hasBuy && document.querySelector("h1")) || /product/i.test(sig.og_type)) return { kind: "product", sig };
    return { kind: "unknown", sig };
  }

  // 商品名稱：頁面常有多個 h1（店名、分類名、商品名），所以用 og:title／網頁標題對照，挑出真正的商品名。
  function getPageTitle() {
    return (document.querySelector("meta[property='og:title']")?.content || document.title || "").trim().slice(0, 200);
  }

  function getTitle() {
    const ref = getPageTitle();
    const head = ref.split(/\s[|｜\-–—]\s/)[0].trim();       // 去掉「｜網站名稱」等尾巴
    const h1s = [...document.querySelectorAll("h1")].map((h) => h.innerText.trim()).filter(Boolean);
    const match = h1s.find((h) => ref.includes(h) || h.includes(head));
    return (match || head || h1s[0] || document.title || "").trim().slice(0, 200);
  }

  function getSeller() {
    for (const sel of SELLER_SELECTORS) {
      const el = document.querySelector(sel);
      const t = (el?.dataset?.seller || el?.innerText || "").trim();
      if (t && t.length <= 60) return t;
    }
    return "";
  }

  const BLOCK = /^(P|DIV|LI|H[1-6]|TR|TD|SECTION|ARTICLE|BR|DT|DD)$/;
  function getPageText(nodes) {
    let out = "";
    let lastBlock = null;
    for (const node of nodes) {
      const block = node.parentElement.closest("p,div,li,h1,h2,h3,h4,h5,h6,td,dt,dd,section,article");
      if (block !== lastBlock && out) out += "\n";
      lastBlock = block;
      out += node.nodeValue.replace(/\s+/g, " ");
      if (out.length > 60000) break;
    }
    return out;
  }

  async function toBase64(img) {
    const src = img.currentSrc || img.src;
    const sameOrigin = new URL(src, location.href).origin === location.origin;
    if (!sameOrigin) return null;
    try {
      const blob = await (await fetch(src)).blob();
      if (blob.size > 3_000_000 || !/^image\/(png|jpeg|gif|webp)$/.test(blob.type)) return null;
      const data = await new Promise((resolve) => {
        const r = new FileReader();
        r.onload = () => resolve(String(r.result).split(",")[1]);
        r.readAsDataURL(blob);
      });
      return { data, media_type: blob.type };
    } catch {
      return null;
    }
  }

  // 同一張圖只轉一次；快取上限 30 張，避免長時間瀏覽時記憶體持續增加
  const imageCache = new Map();
  async function cachedBase64(img) {
    const key = img.currentSrc || img.src;
    if (imageCache.has(key)) return imageCache.get(key);
    const value = await toBase64(img);
    if (imageCache.size >= 30) imageCache.delete(imageCache.keys().next().value);
    imageCache.set(key, value);
    return value;
  }

  async function getImages() {
    const imgs = [...document.images]
      .filter((img) => img.naturalWidth >= 250 && img.naturalHeight >= 250 && isVisible(img))
      .filter((img) => /^(https?:)/.test(img.currentSrc || img.src))
      .sort((a, b) => b.naturalWidth * b.naturalHeight - a.naturalWidth * a.naturalHeight)
      .slice(0, 6);
    const out = [];
    for (const img of imgs) {
      const url = img.currentSrc || img.src;
      const b64 = await cachedBase64(img);
      if (b64) out.push({ url, ...b64 });
      else if (url.startsWith("https://")) out.push({ url });
    }
    return out;
  }

  // ---------- 標示 ----------
  function buildIndex(nodes) {
    let text = "";
    const starts = [];
    for (const n of nodes) {
      starts.push(text.length);
      text += n.nodeValue;
    }
    return { text, starts, nodes };
  }

  function locate(index, pos) {
    let lo = 0, hi = index.starts.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (index.starts[mid] <= pos) lo = mid; else hi = mid - 1;
    }
    return { node: index.nodes[lo], offset: pos - index.starts[lo] };
  }

  function rangesFor(index, phrase) {
    const out = [];
    if (!phrase) return out;
    let i = index.text.indexOf(phrase);
    while (i !== -1 && out.length < 20) {
      const a = locate(index, i);
      const b = locate(index, i + phrase.length - 1);
      const r = document.createRange();
      r.setStart(a.node, a.offset);
      r.setEnd(b.node, b.offset + 1);
      out.push(r);
      i = index.text.indexOf(phrase, i + phrase.length);
    }
    return out;
  }

  function clearHighlights() {
    if (window.CSS?.highlights) ["cc-red", "cc-yellow", "cc-info", "cc-focus"].forEach((k) => CSS.highlights.delete(k));
    document.querySelectorAll(".cc-flag-image, .cc-flag-image-yellow").forEach((el) =>
      el.classList.remove("cc-flag-image", "cc-flag-image-yellow"));
    state.ranges = [];
  }

  function applyHighlights() {
    clearHighlights();
    if (!state.result || state.mode !== "page") return;
    const index = buildIndex(collectTextNodes());
    const red = [], yellow = [], info = [];
    state.result.findings.forEach((f, i) => {
      let rs = [];
      if (f.level !== "ok" && f.source === "text") rs = rangesFor(index, f.phrase);
      state.ranges[i] = rs;
      (f.level === "red" ? red : f.level === "yellow" ? yellow : f.level === "info" ? info : []).push(...rs);
      if (f.source === "image" && f.image && f.level !== "ok") {
        document.querySelectorAll("img").forEach((img) => {
          if ((img.currentSrc || img.src) === f.image)
            img.classList.add(f.level === "red" ? "cc-flag-image" : "cc-flag-image-yellow");
        });
      }
    });
    if (window.CSS?.highlights) {
      CSS.highlights.set("cc-red", new Highlight(...red));
      CSS.highlights.set("cc-yellow", new Highlight(...yellow));
      CSS.highlights.set("cc-info", new Highlight(...info));
    }
  }

  // 同一詞句出現多處時，每點一次就跳到下一處；以陣列物件為 key，重新分析後自動歸零
  const focusCursor = new WeakMap();
  let focusTimer;

  // 面板擋住目標文字時，讓面板移到另一側，使用者才看得到
  function dodgePanel(target) {
    const panel = panelEl?.querySelector(".panel");
    if (!panel || panelEl.hidden) return;
    const rect = target.getBoundingClientRect();
    const onRight = rect.left + rect.width / 2 > window.innerWidth / 2;
    panel.style.left = onRight ? "12px" : "auto";
    panel.style.right = onRight ? "auto" : "12px";
  }

  function focusFinding(i) {
    const rs = state.ranges[i] || [];
    const f = state.result.findings[i];
    if (!rs.length) {
      if (f.source === "image") {
        const img = [...document.images].find((im) => (im.currentSrc || im.src) === f.image);
        if (img) {
          img.scrollIntoView({ block: "center" });
          dodgePanel(img);
          return;
        }
      }
      toast("在頁面可見文字中找不到這個詞句（可能在標題、隱藏區塊，或網站已更新內容）");
      return;
    }
    const next = ((focusCursor.get(rs) ?? -1) + 1) % rs.length;
    focusCursor.set(rs, next);
    const range = rs[next];
    const el = range.startContainer.parentElement;
    // 直接跳轉（不用平滑捲動）：長頁面不會捲很久，也不受瀏覽器動畫限制影響
    el?.scrollIntoView({ block: "center" });
    if (window.CSS?.highlights) {
      CSS.highlights.set("cc-focus", new Highlight(range));
      clearTimeout(focusTimer);
      focusTimer = setTimeout(() => CSS.highlights.delete("cc-focus"), 2200);
    }
    dodgePanel(range);
    if (rs.length > 1) toast(`第 ${next + 1} / ${rs.length} 處（再點一次看下一處）`);
  }

  // 點擊原文中的標示 → 打開對應說明
  document.addEventListener("click", (e) => {
    if (!state.ranges.length || e.composedPath().some((el) => el.id === "cc-root")) return;
    let node, offset;
    if (document.caretPositionFromPoint) {
      const p = document.caretPositionFromPoint(e.clientX, e.clientY);
      node = p?.offsetNode; offset = p?.offset;
    } else if (document.caretRangeFromPoint) {
      const r = document.caretRangeFromPoint(e.clientX, e.clientY);
      node = r?.startContainer; offset = r?.startOffset;
    }
    if (!node) return;
    const hit = state.ranges.findIndex((rs) => rs?.some((r) => {
      try { return r.isPointInRange(node, offset); } catch { return false; }
    }));
    if (hit >= 0) {
      state.open = true;
      state.expanded.add(hit);
      render();
      requestAnimationFrame(() => shadow.getElementById(`f-${hit}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
    }
  }, true);

  // ---------- 分析 ----------
  function send(msg) {
    return new Promise((resolve) => chrome.runtime.sendMessage(msg, (res) => resolve(res || { ok: false, error: chrome.runtime.lastError?.message })));
  }

  function hideForNonProduct() {
    clearHighlights();
    state.result = null;
    state.open = false;
    state.status = "idle";
    state.lastSignature = "";
    host.style.display = "none";
  }

  async function run({ manual = false, quiet = false } = {}) {
    if (state.settings.enabled === false) return;   // 外掛關閉時完全不動作
    const { kind, sig } = pageKind();
    state.kind = kind;
    if (!manual && kind !== "product") {            // 搜尋頁、分類頁、首頁：不自動分析，也不顯示小圓點
      hideForNonProduct();
      return;
    }
    host.style.display = "";
    state.mode = "page";
    const nodes = collectTextNodes();
    const text = getPageText(nodes);
    const title = getTitle();
    const signature = `${location.pathname}|${title}|${Math.round(text.length / 200)}`;
    if (!manual && signature === state.lastSignature) return;
    state.lastSignature = signature;
    if (text.length < 20) return;

    state.lastRunAt = Date.now();
    if (!quiet) { state.status = "loading"; render(); }
    // 後端沒有 AI、或使用者關閉了 AI，就不會讀圖，不用花時間把圖片轉成 base64
    const useAI = state.settings.aiEnabled !== false;
    const images = state.aiEnabled && useAI ? await getImages() : [];
    // 隱私：只送出頁面文案與商品圖，不送網址、cookie 或帳號資訊
    const isBook = sig.ld_types.includes("Book") || /books?\.book/i.test(sig.og_type);
    const payload = {
      title, page_title: getPageTitle(), seller: getSeller(), text, images,
      category: state.categoryOverride || undefined, use_ai: useAI,
      page_type: isBook ? "book" : kind === "product" ? "product" : undefined,
      signals: { ld_types: sig.ld_types, og_type: sig.og_type, breadcrumb: sig.breadcrumb },
      // 只有示範頁（本機）才顯示虛構的示範處分資料
      demo: /^(localhost|127\.0\.0\.1)$/.test(location.hostname) || location.protocol === "file:",
    };
    let res = await send({ type: "analyze", payload });
    if (!res.ok) { // 服務剛啟動或網路不穩時自動重試一次
      await new Promise((r) => setTimeout(r, 2000));
      res = await send({ type: "analyze", payload });
    }
    if (!res.ok) {
      state.status = "error";
      state.error = res.error || "未知錯誤";
      render();
      return;
    }
    state.result = res.data;
    state.aiEnabled = !!res.data.ai_enabled;
    state.status = "done";
    state.runs += 1;
    applyHighlights();
    render();
  }

  async function runSelection(text) {
    if (state.settings.enabled === false) return;
    state.mode = "selection";
    state.open = true;
    state.status = "loading";
    clearHighlights();
    render();
    const res = await send({ type: "analyze", payload: { title: "", seller: "", text, images: [], use_ai: state.settings.aiEnabled !== false } });
    if (!res.ok) { state.status = "error"; state.error = res.error; render(); return; }
    state.result = res.data;
    state.status = "done";
    render();
  }

  // 商品頁多為動態載入：監聽 DOM 變化，靜止 1.5 秒後重新檢查（只在內容明顯改變時）
  let timer;
  const observer = new MutationObserver(() => {
    if (state.settings.enabled === false || !state.settings.autoRun || state.mode !== "page") return;
    clearTimeout(timer);
    // 最短間隔 8 秒：頁面持續變動時（例如輪播、無限捲動）不會一直重新分析
    const sinceLast = Date.now() - (state.lastRunAt || 0);
    const wait = Math.max(2000, 8000 - sinceLast);
    timer = setTimeout(() => run({ quiet: state.status === "done" }), wait);
  });

  // ---------- 面板 UI（Shadow DOM 隔離網站樣式） ----------
  const host = document.createElement("div");
  host.id = "cc-root";
  host.style.cssText = "all: initial; position: fixed; z-index: 2147483646; top: 0; right: 0;";
  const shadow = host.attachShadow({ mode: "open" });
  document.documentElement.appendChild(host);

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const STYLE = `
  :host { --red:#d93025; --red-bg:#fce8e6; --yellow:#b06000; --yellow-bg:#fef7e0; --green:#188038; --green-bg:#e6f4ea;
          --fg:#202124; --muted:#5f6368; --line:#dadce0; --bg:#fff; --soft:#f8f9fa; --blue:#1a73e8; --fs:14px; }
  @media (prefers-color-scheme: dark) {
    :host { --fg:#e8eaed; --muted:#9aa0a6; --line:#3c4043; --bg:#202124; --soft:#292a2d;
            --red-bg:#3c1f1d; --yellow-bg:#3a2e12; --green-bg:#1e3326; --red:#f28b82; --yellow:#fdd663; --green:#81c995; --blue:#8ab4f8; }
  }
  :host(.large) { --fs:18px; }
  [hidden] { display: none !important; }
  * { box-sizing: border-box; font-family: "Noto Sans TC","Microsoft JhengHei","PingFang TC",system-ui,sans-serif; }
  button { font: inherit; cursor: pointer; }
  .fab { position: fixed; display:flex; align-items:center; justify-content:center; gap:8px; width: 40px; height: 40px; padding: 0;
         background: var(--bg); color: var(--fg); border:1px solid var(--line); border-radius: 50%; touch-action: none; cursor: grab;
         box-shadow: 0 2px 10px rgba(0,0,0,.18); font-size: var(--fs); user-select: none; }
  .fab:active { cursor: grabbing; }
  .fab .dot { width: 12px; height: 12px; }
  .fab-text { position: absolute; right: 48px; top: 50%; transform: translateY(-50%); white-space: nowrap; background: #202124; color: #fff;
              padding: 4px 10px; border-radius: 8px; font-size: 13px; display: none; pointer-events: none; }
  .fab:hover .fab-text, .fab:focus-visible .fab-text { display: inline-block; }
  .fab.count { width: auto; border-radius: 999px; padding: 0 12px 0 10px; }
  .fab.count .fab-text { position: static; transform: none; display: inline; background: none; color: var(--fg); padding: 0; }
  .fab.count:hover .fab-text { display: inline; }
  .dot { width: 14px; height: 14px; border-radius: 50%; background: var(--muted); flex: none; }
  .dot.red { background: #d93025; box-shadow: 0 0 0 4px rgba(217,48,37,.2); animation: pulse 1.6s infinite; }
  .dot.yellow { background: #f9ab00; box-shadow: 0 0 0 4px rgba(249,171,0,.25); }
  .dot.green { background: #188038; }
  .dot.loading { background: conic-gradient(var(--blue) 0 25%, var(--line) 0); animation: spin 1s linear infinite; }
  @keyframes pulse { 50% { box-shadow: 0 0 0 8px rgba(217,48,37,0); } }
  @keyframes spin { to { transform: rotate(360deg); } }
  @media (prefers-reduced-motion: reduce) { .dot.red, .dot.loading { animation: none; } }
  .panel { position: fixed; top: 12px; right: 12px; bottom: 12px; width: min(400px, calc(100vw - 24px)); background: var(--bg); color: var(--fg);
           border: 1px solid var(--line); border-radius: 14px; box-shadow: 0 8px 30px rgba(0,0,0,.22); display:flex; flex-direction:column;
           font-size: var(--fs); line-height: 1.6; overflow: hidden; }
  .head { padding: 14px 16px 12px; border-bottom: 1px solid var(--line); }
  .brand { display:flex; align-items:center; justify-content:space-between; font-size: .86em; color: var(--muted); }
  .icon-btn { background:none; border:none; color: var(--muted); padding: 4px 6px; border-radius: 6px; font-size: 1.1em; }
  .icon-btn:hover { background: var(--soft); }
  .verdict { display:flex; gap:12px; align-items:center; margin-top: 8px; }
  .light { display:flex; flex-direction:column; gap:4px; padding:6px; background:#202124; border-radius: 10px; }
  .light i { width: 14px; height: 14px; border-radius:50%; background:#3c4043; display:block; }
  .light .on.red { background:#ea4335; box-shadow: 0 0 8px #ea4335; }
  .light .on.yellow { background:#fbbc04; box-shadow: 0 0 8px #fbbc04; }
  .light .on.green { background:#34a853; box-shadow: 0 0 8px #34a853; }
  .verdict h2 { margin:0; font-size: 1.2em; }
  .verdict p { margin: 2px 0 0; color: var(--muted); font-size: .9em; }
  .body { overflow-y: auto; padding: 12px 16px 16px; flex: 1; }
  .section-title { font-size: .8em; font-weight: 700; color: var(--muted); margin: 14px 0 6px; letter-spacing: .04em; }
  .card { border: 1px solid var(--line); border-radius: 10px; margin-bottom: 8px; overflow: hidden; background: var(--bg); }
  .card.red { border-left: 4px solid #d93025; }
  .card.yellow { border-left: 4px solid #f9ab00; }
  .card.ok { border-left: 4px solid #188038; }
  .card.info { border-left: 4px solid var(--blue); }
  .badge.info, .tag.info { background: var(--soft); color: var(--blue); }
  .dot.na { background: var(--muted); }
  .card-top { display:flex; gap:8px; align-items:flex-start; width:100%; text-align:left; background:none; border:none; color: inherit; padding: 10px 12px; }
  .card-top:hover { background: var(--soft); }
  .card-head { display:flex; flex-wrap:wrap; gap:6px; align-items:center; padding: 10px 12px 0; }
  .locate { display:inline-flex; align-items:center; gap:4px; background: var(--soft); border:1px solid var(--line); border-radius: 8px;
            padding: 3px 9px; color: var(--blue); text-align:left; }
  .locate:hover { background: var(--bg); border-color: var(--blue); }
  .locate.missing { color: var(--muted); border-style: dashed; }
  .locate .phrase { color: inherit; }
  .loc-count { font-size: .78em; color: var(--muted); font-weight: 400; margin-left: 4px; }
  .toggle { margin-left: auto; background: none; border: none; color: var(--muted); font-size: .85em; padding: 2px 6px; border-radius: 6px; }
  .toggle:hover { background: var(--soft); }
  .toggle:focus-visible, .locate:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
  .card > .reason { padding: 4px 12px 10px; margin: 0; }
  .phrase { font-weight: 700; }
  .badge { font-size: .75em; padding: 1px 8px; border-radius: 999px; white-space: nowrap; margin-left:auto; flex:none; }
  .badge.red { background: var(--red-bg); color: var(--red); }
  .badge.yellow { background: var(--yellow-bg); color: var(--yellow); }
  .badge.ok { background: var(--green-bg); color: var(--green); }
  .badge.src { background: var(--soft); color: var(--muted); margin-left: 6px; }
  .reason { color: var(--fg); font-size: .92em; margin: 2px 0 0; }
  .detail { padding: 0 12px 12px; font-size: .9em; }
  .law { background: var(--soft); border-radius: 8px; padding: 8px 10px; margin: 6px 0; }
  .law b { display:block; }
  .law small { color: var(--muted); display:block; margin-top: 6px; }
  .tag-line { font-size: .74em; font-weight: 700; color: var(--muted); letter-spacing: .04em; margin-top: 8px; }
  .legal-quote { border-left: 3px solid var(--blue); padding: 2px 0 2px 8px; margin: 3px 0; font-family: "Noto Serif TC","PMingLiU",serif; }
  .legal-quote .cite { display:block; font-family: inherit; font-size: .8em; color: var(--muted); }
  .law .plain { margin: 2px 0; }
  .foot-right { display:inline-flex; align-items:center; gap:6px; }
  .mini-switch { display:inline-flex; align-items:center; gap:4px; font-size: 1em; cursor: pointer; color: var(--fg); }
  .mini-switch input { margin: 0; }
  .mini-switch input:disabled { cursor: not-allowed; }
  .catbar { display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin-top: 10px; font-size: .86em; color: var(--muted); }
  .catbar select { font: inherit; padding: 2px 6px; border: 1px solid var(--line); border-radius: 6px; background: var(--bg); color: var(--fg); }
  .catbar .cat-note { flex: 1 1 100%; }
  .quote { color: var(--muted); font-size: .88em; border-left: 3px solid var(--line); padding-left: 8px; margin: 6px 0; }
  .case { font-size: .86em; color: var(--muted); margin: 3px 0; }
  .actions { display:flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .btn { border:1px solid var(--line); background: var(--bg); color: var(--fg); border-radius: 8px; padding: 5px 10px; font-size: .88em; }
  .btn:hover { background: var(--soft); }
  .btn.primary { background: var(--blue); border-color: var(--blue); color: #fff; }
  @media (prefers-color-scheme: dark) { .btn.primary { color: #202124; } }
  .btn:focus-visible, .card-top:focus-visible, .icon-btn:focus-visible, .fab:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
  a { color: var(--blue); }
  .notice { background: var(--soft); border-radius: 8px; padding: 8px 10px; font-size: .86em; color: var(--muted); margin-top: 8px; }
  .record { border:1px solid var(--line); border-radius:10px; padding:10px 12px; margin-bottom:8px; font-size: .9em; }
  .record .tag { color: var(--red); font-weight: 700; }
  .foot { border-top: 1px solid var(--line); padding: 8px 16px; font-size: .78em; color: var(--muted); display:flex; justify-content:space-between; gap:8px; align-items:center; }
  details summary { cursor: pointer; color: var(--muted); font-size: .86em; margin: 10px 0 6px; }
  .toast { position: fixed; bottom: 24px; right: 24px; background: #202124; color: #fff; padding: 8px 14px; border-radius: 8px; font-size: var(--fs); }
  .empty { text-align:center; color: var(--muted); padding: 24px 8px; }
  `;

  function toast(msg) {
    const t = document.createElement("div");
    t.className = "toast";
    t.setAttribute("role", "status");
    t.textContent = msg;
    shadow.appendChild(t);
    setTimeout(() => t.remove(), 2600);
  }

  function lightHtml(risk) {
    return `<div class="light" aria-hidden="true">${["red", "yellow", "green"].map((c) => `<i class="${c} ${risk === c ? "on" : ""}"></i>`).join("")}</div>`;
  }

  // 法條區塊：法條與罰則都是官方原文（後端載入時已逐字核對），白話說明另外標示「非法條原文」
  function lawHtml(law) {
    const lead = law.lead ? `${esc(law.lead)}<br>` : "";
    const pen = (law.penalty || []).map((p) =>
      `<div class="legal-quote">${esc(p.text)}<span class="cite">— ${esc(p.cite)}</span></div>`).join("");
    return `<div class="law">
      <b>${esc(law.title)}</b>
      <div class="tag-line">法條原文</div>
      <div class="legal-quote">${lead}${esc(law.quote)}</div>
      ${pen ? `<div class="tag-line">罰則原文${law.penalty_via ? `（${esc(law.penalty_via)}）` : ""}</div>${pen}` : ""}
      ${law.plain ? `<div class="tag-line">白話整理（非法條原文）</div><div class="plain">${esc(law.plain)}</div>` : ""}
      <small>來源：${esc(law.source || "全國法規資料庫")}${law.updated ? `（官方資料 ${esc(law.updated)}）` : ""}
        ${law.url ? `<a href="${esc(law.url)}" target="_blank" rel="noopener">查看官方條文 ↗</a>` : ""}</small></div>`;
  }

  // 商品類別：自動判斷，判斷錯時可手動更正，會用新類別重新分析
  function categoryBar(cat) {
    if (!cat) return "";
    const opts = (cat.overridden ? `<option value="">自動判斷</option>` : "") +
      cat.options.map((o) => `<option value="${esc(o.id)}" ${o.id === cat.primary ? "selected" : ""}>${esc(o.label)}</option>`).join("");
    const note = cat.overridden ? "已手動指定" :
      cat.evidence?.length ? `依據：${esc(cat.evidence.slice(0, 2).join("、"))}` : "";
    const also = cat.secondary?.length ? `；同時適用：${esc(cat.secondary.map((s) => s.label).join("、"))}` : "";
    return `<div class="catbar"><label for="cc-cat">商品類別</label>
      <select id="cc-cat" aria-label="商品類別，判斷錯誤時可手動更正">${opts}</select>
      <span class="cat-note">${note}${also}</span></div>`;
  }

  function findingCard(f, i) {
    const open = state.expanded.has(i);
    const src = f.source === "image" ? `<span class="badge src">圖片文字</span>` : f.stage === "ai" ? `<span class="badge src">AI 判斷</span>` : "";
    const law = f.law ? lawHtml(f.law) : "";
    const cases = (f.cases || []).length ? `<div><b style="font-size:.9em">類似處分案例</b>${f.cases.map((c) =>
      `<div class="case">「${esc(c.claim)}」— ${esc(c.agency)}，${esc(c.result)}（${esc(c.date)}${c.source === "示範資料" ? "，示範資料" : ""}）</div>`).join("")}</div>` : "";
    // 關鍵字本身就是「跳到頁面上這個位置」的按鈕；不用先展開卡片
    const found = (state.ranges[i] || []).length;
    const isImage = f.source === "image";
    let phraseHtml;
    if (state.mode !== "page" || f.level === "ok") {
      phraseHtml = `<span class="phrase">「${esc(f.phrase)}」</span>`;
    } else if (found || isImage) {
      const where = isImage ? "圖片" : found > 1 ? `${found} 處` : "";
      phraseHtml = `<button class="locate" data-focus="${i}" title="跳到頁面上這個詞句的位置">📍 <span class="phrase">「${esc(f.phrase)}」</span>${where ? `<span class="loc-count">${where}</span>` : ""}</button>`;
    } else {
      phraseHtml = `<button class="locate missing" data-focus="${i}" title="在頁面可見文字中找不到">「${esc(f.phrase)}」<span class="loc-count">未在頁面找到</span></button>`;
    }
    return `<div class="card ${f.level}" id="f-${i}">
      <div class="card-head">
        ${phraseHtml}${src}
        <span class="badge ${f.level}">${esc(f.category || LEVEL_TEXT[f.level])}</span>
        <button class="toggle" data-toggle="${i}" aria-expanded="${open}">${open ? "收合 ▴" : "詳情 ▾"}</button>
      </div>
      <p class="reason">${esc(f.reason)}</p>
      ${open ? `<div class="detail">
        <div class="quote">原句：${esc(f.sentence)}</div>
        ${law}${cases}
        <div class="actions">
          ${state.mode === "page" && f.level !== "ok" ? `<button class="btn" data-link="${i}">複製定位連結</button>` : ""}
          ${f.level !== "ok" ? `<button class="btn" data-fp="${i}">這不像違規？回報誤判</button>` : ""}
        </div></div>` : ""}
    </div>`;
  }

  function resultHtml(r) {
    const listingNote = state.kind === "listing"
      ? `<div class="notice">這看起來是搜尋或分類頁，結果可能混合多個商品；建議進入單一商品頁再檢查。</div>` : "";
    const bad = r.findings.map((f, i) => [f, i]).filter(([f]) => isFlag(f));
    const check = r.findings.map((f, i) => [f, i]).filter(([f]) => f.level === "info");
    const ok = r.findings.map((f, i) => [f, i]).filter(([f]) => f.level === "ok");
    let html = listingNote;
    if (r.risk === "na") {
      // 不適用（書籍、寵物）：不給「沒問題」的印象
      html += `<div class="empty">ⓘ 不適用廣告療效檢查<br><small>${esc(r.summary)}</small></div>`;
    } else if (bad.length) {
      html += `<div class="section-title">可疑詞句（${bad.length}）${state.mode === "page" ? "・點原文標示也能查看" : ""}</div>`;
      html += bad.map(([f, i]) => findingCard(f, i)).join("");
    } else {
      html += `<div class="empty">✓ 沒有發現明顯可疑的功效宣稱</div>`;
    }
    if (check.length) {
      html += `<div class="section-title">需要核對的說法（${check.length}）</div>
        <div class="notice">健康食品可以宣稱許可證核准的保健功效，系統無法確認核准內容，請用許可字號到食藥署查詢後對照。</div>`;
      html += check.map(([f, i]) => findingCard(f, i)).join("");
    }
    if (r.health_food) {
      const hf = r.health_food;
      html += `<div class="section-title">健康食品許可</div><div class="record">
        ${{ permitted: "✅ ", has_number: "<span class='tag info'>🔎 請核對字號</span> ", no_number: "<span class='tag'>⚠ 未見許可字號</span> " }[hf.status] || ""}${esc(hf.message)}
        ${hf.lookup_url ? `<div><a href="${esc(hf.lookup_url)}" target="_blank" rel="noopener">到食藥署查詢 ↗</a></div>` : ""}</div>`;
    }
    if (r.checks?.length) {
      html += `<div class="section-title">法規查核提醒</div>`;
      html += r.checks.map((c) => `<div class="record"><b>${esc(c.title)}</b><div>${esc(c.message)}</div>${c.law ? lawHtml(c.law) : ""}</div>`).join("");
    }
    if (r.records?.length) {
      html += `<div class="section-title">賣家／產品處分紀錄</div>`;
      html += r.records.map((rec) => `<div class="record"><span class="tag">${esc(rec.label)}</span>（相似度 ${Math.round(rec.similarity * 100)}%）
        <div>產品：${esc(rec.product)}｜廠商：${esc(rec.company)}</div>
        <div>${esc(rec.date)} ${esc(rec.agency)}：「${esc(rec.claim)}」違反 ${esc(rec.law_title)}</div>
        <div style="color:var(--muted);font-size:.85em">比對依產品名稱推測，請點原始資料自行確認${rec.source === "示範資料" ? "（示範資料）" : ""}。
        <a href="${esc(rec.url)}" target="_blank" rel="noopener">原始資料 ↗</a></div></div>`).join("");
    }
    if (ok.length) {
      html += `<details><summary>可使用詞句（${ok.length}）— 這些說法主管機關允許使用</summary>${ok.map(([f, i]) => findingCard(f, i)).join("")}</details>`;
    }
    if (r.risk === "red" || r.risk === "yellow") {   // 不適用（na）與綠燈都不需要檢舉區
      html += `<div class="section-title">覺得這是違規廣告？</div>
        <div class="actions">
          ${state.mode === "page" ? `<button class="btn primary" data-act="shot">📷 截圖存證</button>` : ""}
          <button class="btn" data-act="copy">📋 複製檢舉內容</button>
        </div>
        <div class="notice">檢舉管道：${r.report_channels.map((c) => `<a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.name)}</a>（${esc(c.contact)}）`).join("、")}。
        撥打 <b>1919</b> 時，可依「複製檢舉內容」的文字口述。</div>`;
    }
    if (r.risk === "na") {
      // 不適用的商品不需要 AI 提醒
    } else if (!r.ai_enabled) {
      html += `<div class="notice">後端還沒有設定 AI 金鑰，目前只使用規則比對，變形說法與圖片中的文字可能漏判。</div>`;
    } else if (!r.ai_used) {
      html += `<div class="notice">AI 判斷已關閉，目前只使用規則比對，變形說法與圖片中的文字可能漏判。
        <button class="btn" data-act="enable-ai">開啟 AI 判斷</button></div>`;
    }
    return html;
  }

  // 樣式只寫入一次；圓點與面板各自是固定容器，更新時只替換該容器的內容
  let styleEl, dockEl, panelEl;
  function ensureShell() {
    if (dockEl) return;
    styleEl = document.createElement("style");
    styleEl.textContent = STYLE;
    dockEl = document.createElement("div");
    panelEl = document.createElement("div");
    shadow.append(styleEl, dockEl, panelEl);
  }

  function mountDock(html) {
    ensureShell();
    panelEl.hidden = true;
    panelEl.innerHTML = "";
    dockEl.hidden = false;
    dockEl.innerHTML = html;
  }

  function mountPanel(html) {
    ensureShell();
    dockEl.hidden = true;
    dockEl.innerHTML = "";
    panelEl.hidden = false;
    // 重畫時保留捲動位置，避免使用者看到內容跳回頂部
    const oldBody = panelEl.querySelector(".body");
    const scrollTop = oldBody ? oldBody.scrollTop : 0;
    panelEl.innerHTML = html;
    const newBody = panelEl.querySelector(".body");
    if (newBody) newBody.scrollTop = scrollTop;
  }

  function render() {
    host.classList.toggle("large", !!state.settings.largeText);
    const r = state.result;
    const risk = state.status === "loading" ? "loading" : r?.risk || "idle";
    const count = r && r.risk !== "na" ? r.counts.red + r.counts.yellow : 0;
    let html = "";

    if (!state.open) {
      const label = state.status === "loading" ? "分析中…" : state.status === "error" ? "無法分析" :
        risk === "green" ? "未發現可疑宣稱" : risk === "na" ? "不適用檢查" : r ? `${count} 處可疑` : "檢查本頁";
      // 有可疑詞句才顯示文字數量，其餘只留圓點，避免擋住網頁內容
      const showCount = r && count > 0;
      const pos = state.pos || defaultDock();
      html += `<button class="fab ${showCount ? "count" : ""}" data-act="open" aria-label="廣告照妖鏡：${label}（可拖曳移動）"
        style="left:${pos.left}px;top:${pos.top}px">
        <span class="dot ${risk}"></span><span class="fab-text">${showCount ? `${count} 處可疑` : label}</span></button>`;
      mountDock(html);
      // 膠囊寬度依文字而定，渲染後再把位置拉回視窗內
      const fab = shadow.querySelector(".fab");
      if (fab) {
        const fixed = clampDock(pos, fab.offsetWidth, fab.offsetHeight);
        fab.style.left = `${fixed.left}px`;
        fab.style.top = `${fixed.top}px`;
      }
      return;
    }

    let body = "";
    if (state.status === "loading") body = `<div class="empty"><span class="dot loading" style="display:inline-block"></span><br>正在比對準則、處分案例與許可資料…</div>`;
    else if (state.status === "error") body = `<div class="empty">連不上分析服務<br><small>${esc(state.error)}</small></div>
      <div class="notice">請確認後端已啟動（<code>uvicorn app.main:app --port 8000</code>），或到設定頁修改服務位址。</div>
      <div class="actions"><button class="btn" data-act="retry">重試</button><button class="btn" data-act="options">設定</button></div>`;
    else if (r) body = resultHtml(r);
    else body = `<div class="empty">點「重新檢查」分析這個頁面</div>`;

    const title = state.mode === "selection" ? "選取文字檢查結果" :
      { red: "高風險：請謹慎購買", yellow: "有疑似誇大的說法", green: "未發現明顯可疑宣稱", na: "不適用廣告療效檢查" }[r?.risk] || "廣告檢查";
    html += `<section class="panel" role="dialog" aria-label="廣告照妖鏡檢查結果">
      <div class="head">
        <div class="brand"><span>🔍 廣告照妖鏡</span>
          <span><button class="icon-btn" data-act="speak" title="朗讀結果" aria-label="朗讀結果">🔊</button>
          <button class="icon-btn" data-act="large" title="切換大字" aria-label="切換大字">A⁺</button>
          <button class="icon-btn" data-act="retry" title="重新檢查" aria-label="重新檢查">↻</button>
          <button class="icon-btn" data-act="close" title="收合" aria-label="收合">✕</button>
          <button class="icon-btn" data-act="disable" title="關閉外掛" aria-label="關閉外掛">⏻</button></span></div>
        ${r && state.status === "done" ? `<div class="verdict">${lightHtml(r.risk)}<div><h2>${esc(title)}</h2><p>${esc(r.summary)}</p></div></div>${state.mode === "page" ? categoryBar(r.category) : ""}` : ""}
      </div>
      <div class="body" aria-live="polite">${body}</div>
      <div class="foot"><span>${esc(r?.disclaimer || "本提示僅供參考，是否違法以主管機關認定為準。")}</span>
        <span class="foot-right">
          <label class="mini-switch" title="${state.aiEnabled ? "開啟或關閉 AI 判斷" : "後端還沒有設定 AI 金鑰"}">
            <input type="checkbox" data-setting="aiEnabled" ${state.aiEnabled && state.settings.aiEnabled !== false ? "checked" : ""} ${state.aiEnabled ? "" : "disabled"}> AI</label>
          <button class="icon-btn" data-act="options" aria-label="設定">⚙</button></span></div>
    </section>`;
    mountPanel(html);
  }

  // Text Fragment 連結：打開後瀏覽器會自動捲動並高亮該詞句（只對同一網址有效）
  function textFragmentUrl(phrase) {
    const base = location.href.split("#")[0];
    return `${base}#:~:text=${encodeURIComponent(phrase)}`;
  }

  function reportText() {
    const r = state.result;
    const lines = [
      "【疑似違規廣告檢舉】",
      `網址：${location.href}`,
      `商品：${getTitle()}`,
      r.category ? `商品類別：${r.category.label}` : "",
      getSeller() ? `賣家：${getSeller()}` : "",
      `發現時間：${new Date().toLocaleString("zh-TW")}`,
      "疑似違規內容：",
      ...r.findings.filter(isFlag).map((f, k) =>
        `${k + 1}. 「${f.phrase}」（${f.category}）— 原句：${f.sentence}${f.law ? `；可能涉及 ${f.law.title}` : ""}` +
        (state.mode === "page" ? `\n   定位：${textFragmentUrl(f.phrase)}` : "")),
      r.health_food?.status === "no_number" ? `另：${r.health_food.message}` : "",
      "（以上由廣告照妖鏡自動整理，僅供參考）",
    ];
    return lines.filter(Boolean).join("\n");
  }

  function speak() {
    const r = state.result;
    if (!r || !window.speechSynthesis) return;
    speechSynthesis.cancel();
    const bad = r.findings.filter(isFlag).slice(0, 5);
    const text = [r.summary, ...bad.map((f) => `${f.phrase}。${f.reason}`), r.disclaimer].join("。");
    const u = new SpeechSynthesisUtterance(text);
    u.lang = "zh-TW";
    u.rate = 0.95;
    speechSynthesis.speak(u);
  }

  // ---------- 小圓點可拖曳（位置存在 chrome.storage.local） ----------
  const DOCK_MARGIN = 8;
  const DOCK_SIZE = 40;
  let drag = null;

  function clampDock(pos, width = DOCK_SIZE, height = DOCK_SIZE) {
    const maxX = Math.max(DOCK_MARGIN, window.innerWidth - width - DOCK_MARGIN);
    const maxY = Math.max(DOCK_MARGIN, window.innerHeight - height - DOCK_MARGIN);
    return {
      left: Math.min(Math.max(pos.left, DOCK_MARGIN), maxX),
      top: Math.min(Math.max(pos.top, DOCK_MARGIN), maxY),
    };
  }

  function defaultDock() {
    return { left: window.innerWidth - DOCK_SIZE - 16, top: Math.round(window.innerHeight / 2 - DOCK_SIZE / 2) };
  }

  function savePos() {
    try { chrome.storage?.local?.set({ dockPos: state.pos }); } catch { /* 預覽模式沒有 storage */ }
  }

  shadow.addEventListener("pointerdown", (e) => {
    const f = e.target.closest?.(".fab");
    if (!f || e.button !== 0) return;
    const r = f.getBoundingClientRect();
    drag = { dx: e.clientX - r.left, dy: e.clientY - r.top, sx: e.clientX, sy: e.clientY, moved: false, el: f };
    f.setPointerCapture?.(e.pointerId);
  });

  shadow.addEventListener("pointermove", (e) => {
    if (!drag) return;
    if (!drag.moved && Math.hypot(e.clientX - drag.sx, e.clientY - drag.sy) < 5) return;
    drag.moved = true;
    const pos = clampDock({ left: e.clientX - drag.dx, top: e.clientY - drag.dy }, drag.el.offsetWidth, drag.el.offsetHeight);
    state.pos = pos;
    drag.el.style.left = `${pos.left}px`;
    drag.el.style.top = `${pos.top}px`;
  });

  shadow.addEventListener("pointerup", () => {
    if (!drag) return;
    if (drag.moved) {
      state.justDragged = true;
      setTimeout(() => { state.justDragged = false; }, 0);
      savePos();
    }
    drag = null;
  });

  window.addEventListener("resize", () => {
    if (!state.pos) return;
    state.pos = clampDock(state.pos);
    savePos();
    render();
  });

  shadow.addEventListener("click", async (e) => {
    const t = e.target.closest("button");
    if (!t) return;
    if (state.justDragged) return; // 拖曳放開時不算點擊
    const { act, toggle, focus, fp, link } = t.dataset;
    if (link !== undefined) {
      const f = state.result.findings[Number(link)];
      try { await navigator.clipboard.writeText(textFragmentUrl(f.phrase)); toast("已複製定位連結，貼到瀏覽器打開即可跳到該詞句"); }
      catch { toast("複製失敗，請手動複製網址列"); }
      return;
    }
    if (toggle !== undefined) {
      const i = Number(toggle);
      state.expanded.has(i) ? state.expanded.delete(i) : state.expanded.add(i);
      render();
    } else if (focus !== undefined) {
      focusFinding(Number(focus));
    } else if (fp !== undefined) {
      const f = state.result.findings[Number(fp)];
      await send({ type: "feedback", payload: { phrase: f.phrase, sentence: f.sentence, level: f.level, verdict: "false_positive" } });
      toast("謝謝回報！會用來改善判斷");
    } else if (act === "open") { state.open = true; if (!state.result && state.status !== "loading") run({ manual: true }); render(); }
    else if (act === "close") { state.open = false; speechSynthesis?.cancel(); render(); }
    else if (act === "retry") { state.mode === "page" ? run({ manual: true }) : null; }
    else if (act === "large") {
      state.settings.largeText = !state.settings.largeText;
      chrome.storage.sync.set({ largeText: state.settings.largeText });
      render();
    } else if (act === "speak") speak();
    else if (act === "enable-ai") setAI(true, { save: true });
    else if (act === "disable") {
      toast("已關閉外掛。要重新開啟，請點瀏覽器工具列的「廣告照妖鏡」圖示。");
      setTimeout(() => setEnabled(false, { save: true }), 2200);
    }
    else if (act === "options") send({ type: "openOptions" });
    else if (act === "copy") {
      try { await navigator.clipboard.writeText(reportText()); toast("已複製檢舉內容，可貼到檢舉表單"); }
      catch { toast("複製失敗，請改用截圖"); }
    } else if (act === "shot") {
      host.style.visibility = "hidden";
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      const res = await send({ type: "screenshot" });
      host.style.visibility = "";
      toast(res.ok ? `已存到下載資料夾：${res.filename}` : `截圖失敗：${res.error}`);
    }
  });

  shadow.addEventListener("change", (e) => {
    if (e.target.dataset?.setting === "aiEnabled") { setAI(e.target.checked, { save: true }); return; }
    if (e.target.id !== "cc-cat") return;
    state.categoryOverride = e.target.value;   // 空字串 = 回到自動判斷
    run({ manual: true });
  });

  shadow.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.open) { state.open = false; render(); }
  });

  // ---------- 使用者開關：彈出視窗、設定頁、面板內都能切換，彼此即時同步 ----------
  function saveSetting(key, value) {
    try { chrome.storage?.sync?.set({ [key]: value }); } catch { /* 沒有 storage 時略過 */ }
  }

  function observePage() {
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
  }

  function setEnabled(on, { save = false } = {}) {
    if (state.settings.enabled === on) return;
    state.settings.enabled = on;
    if (save) saveSetting("enabled", on);
    if (!on) {                       // 完全停止：清掉標示、不再觀察頁面、不再送任何請求
      clearTimeout(timer);
      observer.disconnect();
      clearHighlights();
      speechSynthesis?.cancel();
      state.open = false;
      host.style.display = "none";
      return;
    }
    host.style.display = "";
    render();
    if (state.settings.autoRun) { run({ manual: true }); observePage(); }
  }

  function setAI(on, { save = false } = {}) {
    if (state.settings.aiEnabled === on) return;
    state.settings.aiEnabled = on;
    if (save) saveSetting("aiEnabled", on);
    // 已經有結果時，用新的設定重新分析，畫面才會和開關一致
    if (state.settings.enabled && state.mode === "page" && state.result) run({ manual: true });
    else render();
  }

  try {
    chrome.storage?.onChanged?.addListener((changes, area) => {
      if (area !== "sync") return;
      if (changes.enabled) setEnabled(changes.enabled.newValue !== false);
      if (changes.aiEnabled) setAI(changes.aiEnabled.newValue !== false);
      if (changes.largeText) { state.settings.largeText = !!changes.largeText.newValue; render(); }
    });
  } catch { /* 沒有 storage 時略過 */ }

  chrome.runtime.onMessage.addListener((msg) => {
    if (state.settings.enabled === false) return;
    if (msg.type === "run") { state.open = true; run({ manual: true }); }
    if (msg.type === "runSelection") runSelection(msg.text);
  });

  // ---------- 啟動 ----------
  (async () => {
    const res = await send({ type: "settings" });
    if (res?.ok) state.settings = res.settings;
    const health = await send({ type: "health" });
    state.aiEnabled = !!health?.data?.ai_enabled;
    try {
      const saved = await chrome.storage?.local?.get("dockPos");
      if (saved?.dockPos) state.pos = clampDock(saved.dockPos);
    } catch { /* 忽略 */ }
    render();
    if (state.settings.enabled === false) { host.style.display = "none"; return; }   // 外掛關閉：保持安靜
    if (state.settings.autoRun) {
      await run();
      observePage();
    }
  })();
})();
