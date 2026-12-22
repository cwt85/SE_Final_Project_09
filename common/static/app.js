// common/static/app.js：全站共用的小互動，base.html 會自動載入
(() => {
  // ---------- 手機版：展開／收合選單 ----------
  const menuButton = document.getElementById("menu-button");
  const sidebar = document.getElementById("sidebar");
  menuButton.addEventListener("click", () => {
    const open = sidebar.classList.toggle("open");
    menuButton.setAttribute("aria-expanded", open);
  });

  // ---------- 電腦版：拖曳交界處調整選單寬度 ----------
  const root = document.documentElement;
  const resizer = document.getElementById("sidebar-resizer");
  const MINI = 64, MIN = 160, MAX = 360, DEFAULT = 224;   // 單位 px；MINI 是只剩圖示的寬度
  let width = Number(localStorage.getItem("sidebar-width")) || DEFAULT;
  let lastWide = Number(localStorage.getItem("sidebar-wide")) || DEFAULT;  // 收合前的寬度，展開時還原

  const setWidth = (w) => {
    // 拖到不足 120 就收成圖示；120～160 之間停在最小寬度，文字才不會被切掉
    width = w < 120 ? MINI : Math.round(Math.min(Math.max(w, MIN), MAX));
    if (width >= MIN) lastWide = width;
    root.style.setProperty("--sidebar-w", width + "px");
    root.classList.toggle("sidebar-mini", width === MINI);
    resizer.setAttribute("aria-valuenow", width);
  };
  const saveWidth = () => {
    localStorage.setItem("sidebar-width", width);
    localStorage.setItem("sidebar-wide", lastWide);
    window.dispatchEvent(new Event("resize"));            // 通知週曆、全景照片重新計算大小
  };
  resizer.setAttribute("aria-valuemin", MINI);
  resizer.setAttribute("aria-valuemax", MAX);
  resizer.setAttribute("aria-valuenow", width);

  resizer.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;                           // 只接受滑鼠左鍵或觸控
    const startX = e.clientX, startWidth = width;
    resizer.setPointerCapture(e.pointerId);               // 滑鼠移出把手也能繼續拖
    const move = (ev) => {
      if (Math.abs(ev.clientX - startX) < 3 && !root.classList.contains("resizing")) return;  // 只是點一下，不算拖曳
      root.classList.add("resizing");
      setWidth(startWidth + ev.clientX - startX);
    };
    resizer.addEventListener("pointermove", move);
    // 放開或被系統中斷時都會觸發 lostpointercapture
    resizer.addEventListener("lostpointercapture", () => {
      resizer.removeEventListener("pointermove", move);
      if (!root.classList.contains("resizing")) return;
      root.classList.remove("resizing");
      saveWidth();
    }, { once: true });
  });
  resizer.addEventListener("dblclick", () => { setWidth(width === MINI ? lastWide : MINI); saveWidth(); });
  // 鍵盤：左右鍵調整，Enter 收合或展開
  resizer.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") setWidth(width <= MIN ? MINI : width - 16);
    else if (e.key === "ArrowRight") setWidth(width === MINI ? MIN : width + 16);
    else if (e.key === "Enter") setWidth(width === MINI ? lastWide : MINI);
    else return;
    e.preventDefault();
    saveWidth();
  });

  // ---------- 送出前確認 ----------
  // 用法：<form data-confirm="確定要刪除嗎？" data-confirm-ok="刪除">
  // 取代瀏覽器內建的 confirm()：樣式一致，按鈕也能寫清楚要做什麼
  const dialog = document.getElementById("confirm-dialog");
  const okButton = document.getElementById("confirm-ok");
  let waiting = null;               // 正在等使用者確認的表單
  let confirmed = false;            // true = 使用者已經按下確認，這次送出直接放行
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (!form.dataset.confirm || confirmed) return;
    e.preventDefault();             // 先擋下來，按了確認才真的送出
    waiting = form;
    document.getElementById("confirm-text").textContent = form.dataset.confirm;
    okButton.textContent = form.dataset.confirmOk || "確定";
    dialog.showModal();
  });
  okButton.addEventListener("click", () => {
    dialog.close();
    confirmed = true;
    waiting.requestSubmit();
    confirmed = false;
  });
  // 有 data-close 的按鈕：關掉所在的對話框
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-close]")) e.target.closest("dialog").close();
  });

  // ---------- 載入中提示（activityLoading） ----------
  // 原理：這個網站大多是「送出表單 → 伺服器查資料庫 → 回傳新頁面」，等待期間舊頁面完全不會變，看起來像當掉。
  // 所以在「開始等待」的那一刻就給回饋：
  //   1. 畫面最上方出現跑動的進度條
  //   2. 換頁（送出表單、點連結）時蓋上一層透明遮罩，擋住重複點擊；超過 0.4 秒才淡入「處理中…」，快的操作不會閃一下
  //   3. 被按下的送出按鈕變成轉圈圈並停用，避免重複送出
  // 頁面內的 fetch（例如排課週曆）只顯示進度條，不擋畫面。
  // 其他程式也可以用：const done = activityLoading.start(); ... done();  或  activityLoading.navigate("處理中…")
  window.activityLoading = (() => {
    const bar = document.createElement("div");
    bar.className = "activity-bar";
    bar.hidden = true;
    const overlay = document.createElement("div");
    overlay.className = "activity-overlay";
    overlay.hidden = true;
    overlay.setAttribute("role", "status");
    overlay.setAttribute("aria-live", "polite");
    overlay.innerHTML = '<div class="activity-box"><span class="activity-spinner" aria-hidden="true"></span><span class="activity-text">處理中…</span></div>';
    document.body.append(bar, overlay);

    let pending = 0;          // 進行中的 fetch 數量（同時好幾個時，全部結束才收起進度條）
    let navigating = false;   // 正在換頁：新頁面載入前會一直顯示
    const busyButtons = new Set();

    const render = () => { bar.hidden = !(navigating || pending > 0); };

    // 換頁用：顯示遮罩，直到新頁面出現（舊頁面整個被換掉，不用自己收）
    const navigate = (text = "處理中…", button = null) => {
      navigating = true;
      overlay.querySelector(".activity-text").textContent = text;
      overlay.hidden = false;
      requestAnimationFrame(() => overlay.classList.add("is-on"));   // 下一個畫格才加 class，CSS 淡入才會生效
      if (button && !button.disabled) {
        button.classList.add("is-loading");
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
        busyButtons.add(button);
      }
      render();
    };

    // 頁面內的非同步工作用：回傳 done()，工作結束時呼叫
    const start = () => {
      pending++;
      render();
      let finished = false;
      return () => {
        if (finished) return;   // 重複呼叫不會讓計數變成負的
        finished = true;
        pending = Math.max(0, pending - 1);
        render();
      };
    };

    // 全部收起來：按「上一頁」回來時，瀏覽器可能直接拿出快取的舊頁面（bfcache），那時遮罩還蓋著，要清掉
    const reset = () => {
      navigating = false;
      pending = 0;
      overlay.classList.remove("is-on");
      overlay.hidden = true;
      busyButtons.forEach((b) => { b.disabled = false; b.classList.remove("is-loading"); b.removeAttribute("aria-busy"); });
      busyButtons.clear();
      render();
    };
    window.addEventListener("pageshow", (e) => { if (e.persisted) reset(); });

    return { start, navigate, reset };
  })();

  // 1. 一般的表單送出（按送出按鈕、在輸入框按 Enter）
  //    用 setTimeout 等這次 submit 事件全部處理完，再看有沒有被其他程式擋下來（例如上面的確認對話框、排課頁改用 fetch 送出）
  //    也剛好晚於瀏覽器收集表單資料，停用按鈕不會讓按鈕的 name/value 漏送
  document.addEventListener("submit", (e) => {
    const form = e.target;
    setTimeout(() => {
      if (e.defaultPrevented) return;
      if (form.target && form.target !== "_self") return;   // 開在新分頁的表單，這頁不用等
      const button = e.submitter && e.submitter.tagName === "BUTTON" ? e.submitter : null;
      activityLoading.navigate(form.dataset.loading || "處理中…", button);
    }, 0);
  });

  // 2. 用程式送出的表單：form.submit() 不會觸發 submit 事件（例如 onchange="this.form.submit()" 的下拉選單），
  //    所以把瀏覽器內建的 submit() 包一層，先顯示載入中再送出
  const nativeSubmit = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () {
    if (!this.target || this.target === "_self") activityLoading.navigate(this.dataset.loading || "載入中…");
    return nativeSubmit.call(this);
  };

  // 3. 點連結換頁：每一頁都要等伺服器查完資料庫才會出現
  document.addEventListener("click", (e) => {
    const link = e.target.closest("a[href]");
    if (!link || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // 中鍵、Ctrl+點 是開新分頁
    if ((link.target && link.target !== "_self") || link.hasAttribute("download")) return;
    const href = link.getAttribute("href");
    if (!href || href.startsWith("#") || /^(javascript|mailto|tel):/i.test(href)) return;
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin) return;                                      // 外部網站不管
    if (url.pathname === location.pathname && url.search === location.search && url.hash) return;  // 同一頁的錨點
    setTimeout(() => { if (!e.defaultPrevented) activityLoading.navigate("載入中…"); }, 0);
  });

  // 4. 頁面內的 fetch（例如排課週曆載入、拖曳課程）：顯示進度條，結束後自動收起
  //    背景工作（例如通知每 15 秒輪詢）呼叫時加上 { activity: false }，就不會一直閃進度條
  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    if (init && init.activity === false) {
      const { activity, ...rest } = init;   // 這個欄位是我們自己加的，不要傳給瀏覽器
      return nativeFetch(input, rest);
    }
    const done = activityLoading.start();
    return nativeFetch(input, init).finally(done);
  };

  // ---------- 表格即時篩選（文字＋下拉選單並用） ----------
  // 用法：指向同一個表格的控制項會一起運作，「全部條件都符合」的列才顯示
  //   文字：<input type="search" data-filter="#表格id">              → 比對整列的文字
  //   選單：<select data-filter="#表格id" data-filter-key="role">     → 比對每一列的 data-role
  //         <option value="">全部角色</option> 代表不篩選；一列可以有好幾個值，用空白分開（例如 data-state="out overdue"）
  //         加上 data-filter-auto 時，選項由表格裡出現過的值自動產生（例如老師姓名、教室），不用在模板裡列出來
  const filterGroups = new Map();   // 表格選擇器 → 指向它的所有控制項
  document.querySelectorAll("[data-filter]").forEach((el) => {
    const key = el.dataset.filter;
    if (!filterGroups.has(key)) filterGroups.set(key, []);
    filterGroups.get(key).push(el);
  });
  // 一列的「可搜尋文字」：跳過 <select> 裡的選項文字（例如帳號管理每一列都有角色選單，否則搜「老師」每列都符合）
  const rowText = (row) => {
    let text = "";
    const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT, {
      acceptNode: (n) => (n.parentElement.closest("select, option, script") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    while (walker.nextNode()) text += walker.currentNode.nodeValue + " ";
    return text.toLowerCase();
  };
  filterGroups.forEach((controls, selector) => {
    const body = document.querySelector(selector + " tbody");
    if (!body) return;
    const rows = [...body.rows].filter((r) => !r.querySelector("td.empty"));
    const texts = new Map(rows.map((r) => [r, rowText(r)]));   // 文字先算好，打字時不用每次重新走一遍 DOM
    const none = body.insertRow();  // 找不到時顯示的那一列
    const cell = none.insertCell();
    cell.colSpan = 99;
    cell.className = "empty";
    cell.textContent = "沒有符合的資料，換個關鍵字或條件試試";

    const selects = controls.filter((c) => c.tagName === "SELECT");
    const inputs = controls.filter((c) => c.tagName !== "SELECT");
    // 自動產生選項：收集每一列這個欄位出現過的值，依中文筆畫／英數排序
    selects.filter((s) => "filterAuto" in s.dataset).forEach((s) => {
      const k = s.dataset.filterKey;
      const values = [...new Set(rows.flatMap((r) => (r.dataset[k] || "").split(" ").filter(Boolean)))];
      values.sort((a, b) => a.localeCompare(b, "zh-Hant", { numeric: true }));
      const keep = s.dataset.filterValue || "";   // 按上一頁回來時保留原本的選擇
      values.forEach((v) => s.add(new Option(v.replaceAll("\u00a0", " "), v, false, v === keep)));
    });

    const apply = () => {
      const words = inputs.map((i) => i.value.trim().toLowerCase()).filter(Boolean);
      rows.forEach((r) => {
        const textOk = words.every((w) => texts.get(r).includes(w));
        const selectOk = selects.every((s) => !s.value || (r.dataset[s.dataset.filterKey] || "").split(" ").includes(s.value));
        r.hidden = !(textOk && selectOk);
      });
      none.hidden = rows.length === 0 || rows.some((r) => !r.hidden);
    };
    inputs.forEach((i) => i.addEventListener("input", apply));
    selects.forEach((s) => s.addEventListener("change", apply));
    apply();                        // 按上一頁回來時，瀏覽器可能保留了關鍵字或選擇
  });

  // ---------- 通知（toast）：全站的提示訊息都用這個顯示 ----------
  // 用法：toast("已儲存")、toast("有 2 堂衝突", "warn")、toast("儲存失敗", "error")（第二個參數寫 true 也是 error）
  // 帶一個按鈕：toast("已更新", "ok", { label: "復原", onClick: () => {...} })，會顯示久一點
  const toasts = document.getElementById("toasts");
  const MAX_TOASTS = 4;                       // 同時最多幾則，超過就拿掉最舊的
  window.toast = (text, kind = "ok", action = null) => {
    if (typeof kind === "boolean") kind = kind ? "error" : "ok";
    const el = document.createElement("div");
    el.className = `toast toast-${kind}`;
    if (kind === "error") el.setAttribute("role", "alert");   // 螢幕報讀軟體會立刻念出來
    const body = document.createElement("div");
    body.className = "toast-text";
    body.textContent = text;                  // 用 textContent：訊息裡有 <script> 也只會當成文字
    el.append(body);

    const addButton = (label, onClick, className = "") => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = className;
      button.textContent = label;
      button.addEventListener("click", () => { el.remove(); onClick(); });
      el.append(button);
      return button;
    };
    if (action) {
      // 只留最新的按鈕：連續拖曳兩次時，舊的「復原」會還原到更早的時段，不能再按
      toasts.querySelectorAll(".has-action").forEach((old) => old.remove());
      el.classList.add("has-action");
      addButton(action.label, action.onClick);
    }
    addButton("×", () => {}, "toast-close").setAttribute("aria-label", "關閉通知");

    toasts.append(el);
    while (toasts.children.length > MAX_TOASTS) toasts.firstElementChild.remove();

    // 幾秒後自動消失；字多、行數多就久一點。滑鼠停在上面時先不要消失
    const base = action ? 12000 : kind === "ok" ? 4000 : 8000;
    const time = base + (text.split("\n").length - 1) * 2000;
    let timer;
    const start = () => { clearTimeout(timer); timer = setTimeout(() => el.remove(), time); };
    el.addEventListener("mouseenter", () => clearTimeout(timer));
    el.addEventListener("mouseleave", start);
    start();
  };

  // 顯示後端放在頁面裡的訊息（見 base.html 的 data-toast）
  const messages = document.querySelectorAll("[data-toast]");
  messages.forEach((m) => {
    const { toast: kind, href, label } = m.dataset;
    window.toast(m.textContent.trim(), kind, href ? { label, onClick: () => { activityLoading.navigate("載入中…"); location.href = href; } } : null);
  });
  // 顯示過就把網址上的訊息拿掉，重新整理或按上一頁時才不會再跳一次
  if (messages.length) {
    const url = new URL(location.href);
    for (const key of ["msg", "error", "warn"]) url.searchParams.delete(key);
    history.replaceState(history.state, "", url);
  }

  // ---------- 時段浮框：滑過課程、借用的時段時，顯示詳細資訊與教室縮圖 ----------
  // 用法一（模板）：在時段上加 data-card='{{ card|tojson }}'，card 由 common/occupancy.py 的 event_card 產生
  //   data-card-side    放在時段的左右兩側（週曆用；沒加就放上下）
  //   data-card-newtab  點浮框時開新分頁（頁面上有填到一半的表單時用）
  // 用法二（JS 產生的時段）：eventCard.bind(元素, () => card, { side, newTab, onClick })；元素移除時呼叫 release
  const KINDS = { course: "上課", booking: "借用", pending: "審核中" };
  const card = document.createElement("a");
  card.className = "event-card";
  card.hidden = true;
  card.tabIndex = -1;                         // 鍵盤使用者直接操作時段本身，浮框不列入 Tab 順序
  card.setAttribute("aria-hidden", "true");
  card.innerHTML = `<span class="event-card-thumb"><img alt="" hidden><span>無照片</span></span>
    <span class="event-card-body">
      <span class="event-card-top"><span data-part="kind"></span>
        <span class="ev ev-conflict" data-part="conflict">時段衝突</span><span data-part="extra"></span></span>
      <strong data-part="title"></strong><span data-part="time"></span><span data-part="who"></span>
      <span data-part="room"></span><span data-part="place"></span>
    </span>`;
  document.body.append(card);
  const part = (name) => card.querySelector(`[data-part="${name}"]`);
  const thumb = card.querySelector("img"), noPhoto = thumb.nextElementSibling;
  thumb.addEventListener("error", () => { thumb.hidden = true; noPhoto.hidden = false; });

  let owner = null;                           // 浮框目前屬於哪個時段
  let cardClick = null;                       // 點浮框時要做的事；沒有就前往連結
  let cardTimer;
  const hideCard = () => { clearTimeout(cardTimer); card.hidden = true; owner = null; };
  // 離開時段後等一下才隱藏，讓滑鼠有時間移到浮框上；時間到時滑鼠在浮框上就不隱藏
  const hideCardSoon = () => {
    clearTimeout(cardTimer);
    cardTimer = setTimeout(() => { if (!card.matches(":hover")) hideCard(); }, 250);
  };
  card.addEventListener("mouseleave", hideCardSoon);
  card.addEventListener("click", (e) => {
    const action = cardClick;
    if (action) e.preventDefault();
    hideCard();
    if (action) action();
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideCard(); });
  document.addEventListener("wheel", hideCard, { passive: true });   // 捲動後時段位置會變，浮框就不準了

  function showCard(el, data, opts) {
    clearTimeout(cardTimer);
    owner = el;
    cardClick = opts.onClick || null;
    card.href = data.href;
    card.target = opts.newTab ? "_blank" : "";
    const label = KINDS[data.kind];
    part("kind").className = `ev ev-${data.kind}`;
    // 用 textContent：課名裡就算有 <script> 也只會當成文字。沒有內容的那一行不顯示；標題和類別相同時不重複
    const texts = { ...data, kind: label, title: data.title === label ? "" : data.title };
    for (const name of ["kind", "extra", "title", "time", "who", "room", "place"]) {
      part(name).textContent = texts[name] || "";
      part(name).hidden = !texts[name];
    }
    part("conflict").hidden = !data.conflict;
    if (data.photo) thumb.src = data.photo; else thumb.removeAttribute("src");
    thumb.hidden = !data.photo;
    noPhoto.hidden = Boolean(data.photo);

    card.hidden = false;
    const r = el.getBoundingClientRect(), w = card.offsetWidth, h = card.offsetHeight, gap = 8;
    const fit = (value, size, max) => Math.max(8, Math.min(max - size - 8, value));   // 不超出視窗
    let left = r.left + r.width / 2 - w / 2;
    let top = r.top - h - gap >= 8 ? r.top - h - gap : r.bottom + gap;   // 優先上方，放不下改下方
    if (opts.side) {                          // 優先右側，再來左側；兩側都放不下（手機）才放上下
      const x = r.right + gap + w <= innerWidth - 8 ? r.right + gap : r.left - gap - w;
      if (x >= 8) { left = x; top = r.top; }
    }
    card.style.left = `${fit(left, w, innerWidth)}px`;
    card.style.top = `${fit(top, h, innerHeight)}px`;
  }

  const bound = new WeakSet();                // 避免同一個元素重複加上事件
  window.eventCard = {
    bind(el, getData, opts = {}) {
      if (bound.has(el)) return;
      bound.add(el);
      const open = () => showCard(el, getData(), opts);
      el.addEventListener("mouseenter", (e) => { if (!e.buttons) open(); });   // 按著滑鼠（拖曳中）不顯示
      el.addEventListener("mouseleave", hideCardSoon);
      // 開始點擊或拖曳就收起來；true = 捕獲階段，時段裡的按鈕（例如「編輯」）擋住事件時也收得到
      el.addEventListener("mousedown", hideCard, true);
      el.addEventListener("focus", () => { if (el.matches(":focus-visible")) open(); });   // 只有鍵盤移過來才顯示
      el.addEventListener("blur", hideCardSoon);
    },
    release(el) { if (owner === el) hideCard(); },
  };
  document.querySelectorAll("[data-card]").forEach((el) => {
    const data = JSON.parse(el.dataset.card);
    window.eventCard.bind(el, () => data, { side: "cardSide" in el.dataset, newTab: "cardNewtab" in el.dataset });
  });

  // ---------- 表單沒填好就按送出：瀏覽器原本的小泡泡也改成 toast ----------
  let reported = false;                       // 一次送出可能有好幾格不合格，只提示第一格
  document.addEventListener("invalid", (e) => {
    e.preventDefault();                       // 不顯示瀏覽器的泡泡
    if (reported) return;
    reported = true;
    setTimeout(() => { reported = false; });
    const field = e.target;
    // 欄位名稱：取 <label> 裡的第一段文字
    const first = [...(field.labels?.[0]?.childNodes || [])].find((n) => n.textContent.trim());
    const name = field.getAttribute("aria-label") || (first ? (first.firstChild || first).textContent.trim() : "");
    window.toast(name ? `${name}：${field.validationMessage}` : field.validationMessage, "error");
    field.focus();                            // 游標移到那一格，使用者才知道要改哪裡
  }, true);                                   // invalid 不會往上冒泡，要用捕獲階段才收得到

  // ---------- 站內通知：左上角鈴鐺列表 + 右下角 5 秒彈出卡片 ----------
  const notifPanel = document.getElementById("notif-panel");
  const notifList = document.getElementById("notif-list");
  const notifPopups = document.getElementById("notif-popups");
  const readAllBtn = document.getElementById("notif-read-all");
  const bellButtons = document.querySelectorAll("[data-notif-bell]");
  const badges = document.querySelectorAll("[data-notif-badge]");

  if (notifPanel && notifList && notifPopups && bellButtons.length) {
    const uid = notifPanel.dataset.userId || "0";
    const seenKey = `notif-last-id:${uid}`;
    let activeBell = null;
    // 記住哪些通知被使用者展開了；列表每隔幾秒會重新畫一次，沒記住的話會自己收起來
    const expandedIds = new Set();

    const markRead = (id) => fetch(`/api/notifications/${id}/read`, { method: "POST", keepalive: true, activity: false }).catch(() => {});

    const openNotification = (item) => {
      if (!item.is_read) markRead(item.id);
      if (item.link) {
        activityLoading.navigate("載入中…");   // 跳到通知連結的頁面，要等伺服器回應
        location.href = item.link;
      }
      else refreshNotifications();
    };

    const showPopupCard = (item) => {
      const card = document.createElement("div");
      card.className = "notif-popup-card";
      card.setAttribute("role", "status");

      const title = document.createElement("div");
      title.className = "notif-popup-title";
      title.textContent = item.title;

      const msg = document.createElement("div");
      msg.className = "notif-popup-msg";
      msg.textContent = item.message;

      const close = document.createElement("button");
      close.type = "button";
      close.className = "notif-popup-close";
      close.setAttribute("aria-label", "關閉通知");
      close.textContent = "×";
      close.addEventListener("click", (e) => {
        e.stopPropagation();
        card.remove();
      });

      card.addEventListener("click", () => {
        card.remove();
        openNotification(item);
      });

      card.append(title, msg, close);
      notifPopups.append(card);
      while (notifPopups.children.length > 3) notifPopups.firstElementChild.remove();

      let timer;
      const start = () => { clearTimeout(timer); timer = setTimeout(() => card.remove(), 5000); };
      card.addEventListener("mouseenter", () => clearTimeout(timer));
      card.addEventListener("mouseleave", start);
      start();
    };

    const renderList = (items) => {
      notifList.innerHTML = "";
      if (!items.length) {
        const empty = document.createElement("div");
        empty.className = "notif-empty";
        empty.textContent = "目前沒有通知";
        notifList.append(empty);
        return;
      }
      items.forEach((item) => {
        // 用 div 而不是 button：裡面還要放「展開」箭頭按鈕，HTML 不允許按鈕裡再放按鈕
        const btn = document.createElement("div");
        btn.className = "notif-item" + (item.is_read ? "" : " is-unread");
        btn.setAttribute("role", "button");
        btn.tabIndex = 0;   // 讓鍵盤可以用 Tab 移到這一則

        const head = document.createElement("div");
        head.className = "notif-item-head";
        const title = document.createElement("span");
        title.className = "notif-item-title";
        title.textContent = item.title;
        head.append(title);
        if (!item.is_read) {
          const tag = document.createElement("span");
          tag.className = "notif-new-tag";
          tag.textContent = "未讀";
          head.append(tag);
        }

        const msg = document.createElement("div");
        msg.className = "notif-item-msg";
        msg.textContent = item.message;
        // 預設最多顯示 2 行（CSS 的 line-clamp），之前展開過的維持展開
        if (expandedIds.has(item.id)) msg.classList.add("is-expanded");

        // 底部一列：左邊時間、右邊展開箭頭（文字沒有被截斷時箭頭會隱藏）
        const foot = document.createElement("div");
        foot.className = "notif-item-foot";
        const time = document.createElement("div");
        time.className = "notif-item-time";
        time.textContent = item.time_text || "";
        const toggle = document.createElement("button");
        toggle.type = "button";
        toggle.className = "notif-expand";
        toggle.hidden = true;
        toggle.textContent = "▾";
        const syncToggle = () => {
          const open = msg.classList.contains("is-expanded");
          toggle.classList.toggle("is-open", open);   // 展開時箭頭轉向上
          toggle.setAttribute("aria-expanded", String(open));
          toggle.setAttribute("aria-label", open ? "收合內容" : "展開完整內容");
          toggle.title = open ? "收合" : "展開";
        };
        syncToggle();
        toggle.addEventListener("click", (e) => {
          e.stopPropagation();   // 只展開，不要觸發「開啟通知」
          msg.classList.toggle("is-expanded");
          if (msg.classList.contains("is-expanded")) expandedIds.add(item.id);
          else expandedIds.delete(item.id);
          syncToggle();
        });
        foot.append(time, toggle);

        btn.append(head, msg, foot);
        btn.addEventListener("click", () => openNotification(item));
        // 原本是 button 時鍵盤 Enter/空白鍵會自動觸發，改成 div 後要自己補上
        btn.addEventListener("keydown", (e) => {
          if (e.target === btn && (e.key === "Enter" || e.key === " ")) {
            e.preventDefault();
            openNotification(item);
          }
        });
        notifList.append(btn);
      });
      updateExpandToggles();
    };

    // 判斷每則訊息有沒有被截斷：內容實際高度（scrollHeight）比顯示高度（clientHeight）高，就代表有被藏起來的字。
    // 面板隱藏時量不到高度，所以打開面板時要再量一次。
    const updateExpandToggles = () => {
      if (notifPanel.hidden) return;
      notifList.querySelectorAll(".notif-item").forEach((row) => {
        const msg = row.querySelector(".notif-item-msg");
        const toggle = row.querySelector(".notif-expand");
        const expanded = msg.classList.contains("is-expanded");
        // 已展開的一定要留著箭頭（才能收合）；沒展開的則看有沒有被截斷
        toggle.hidden = !expanded && msg.scrollHeight <= msg.clientHeight + 1;
      });
    };

    const positionPanel = (bell) => {
      const rect = bell.getBoundingClientRect();
      const panelW = notifPanel.offsetWidth || 320;
      let left = rect.right + 10;
      let top = rect.top;
      if (left + panelW > window.innerWidth - 12) {
        left = Math.max(12, Math.min(window.innerWidth - panelW - 12, rect.right - panelW));
        top = rect.bottom + 8;
      }
      notifPanel.style.left = `${left}px`;
      notifPanel.style.top = `${Math.max(8, Math.min(window.innerHeight - 120, top))}px`;
    };

    async function refreshNotifications() {
      try {
        // activity: false：每 15 秒的背景輪詢，不顯示載入中
        const res = await fetch("/api/notifications", { headers: { Accept: "application/json" }, activity: false });
        if (!res.ok) return;
        const data = await res.json();
        const count = data.unread_count || 0;
        const items = data.items || [];

        badges.forEach((b) => {
          b.hidden = count === 0;
          b.textContent = count > 99 ? "99+" : String(count);
        });
        renderList(items);

        const lastSeen = Number(localStorage.getItem(seenKey) || 0);
        const maxId = items.reduce((m, it) => Math.max(m, it.id), lastSeen);
        const fresh = items.filter((it) => !it.is_read && it.id > lastSeen);
        if (fresh.length) {
          fresh.slice(0, 2).reverse().forEach(showPopupCard);
        }
        if (maxId > lastSeen) localStorage.setItem(seenKey, String(maxId));
      } catch {
        // 網路暫斷時安靜略過，等下次輪詢
      }
    }

    const closePanel = () => {
      notifPanel.hidden = true;
      bellButtons.forEach((b) => b.setAttribute("aria-expanded", "false"));
      activeBell = null;
    };

    bellButtons.forEach((bell) => {
      bell.addEventListener("click", (e) => {
        e.stopPropagation();
        if (!notifPanel.hidden && activeBell === bell) {
          closePanel();
          return;
        }
        activeBell = bell;
        notifPanel.hidden = false;
        bellButtons.forEach((b) => b.setAttribute("aria-expanded", b === bell ? "true" : "false"));
        positionPanel(bell);
        updateExpandToggles();   // 面板剛顯示，現在才量得到文字有沒有被截斷
        refreshNotifications();
      });
    });

    readAllBtn?.addEventListener("click", async () => {
      await fetch("/api/notifications/read-all", { method: "POST" }).catch(() => {});
      refreshNotifications();
    });

    document.addEventListener("click", (e) => {
      if (!notifPanel.hidden && !notifPanel.contains(e.target) && !e.target.closest("[data-notif-bell]")) {
        closePanel();
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !notifPanel.hidden) closePanel();
    });

    refreshNotifications();
    setInterval(() => {
      if (!document.hidden) refreshNotifications();
    }, 15000);
  }
})();
