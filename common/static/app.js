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

  // ---------- 表格即時篩選 ----------
  // 用法：<input data-filter="#表格id">，依整列文字比對
  document.querySelectorAll("[data-filter]").forEach((input) => {
    const body = document.querySelector(input.dataset.filter + " tbody");
    const rows = [...body.rows].filter((r) => !r.querySelector("td.empty"));
    const none = body.insertRow();  // 找不到時顯示的那一列
    const cell = none.insertCell();
    cell.colSpan = 99;
    cell.className = "empty";
    cell.textContent = "沒有符合的資料，換個關鍵字試試";
    const apply = () => {
      const q = input.value.trim().toLowerCase();
      rows.forEach((r) => { r.hidden = !r.textContent.toLowerCase().includes(q); });
      none.hidden = rows.length === 0 || rows.some((r) => !r.hidden);
    };
    input.addEventListener("input", apply);
    apply();                        // 按上一頁回來時，瀏覽器可能保留了關鍵字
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
    window.toast(m.textContent.trim(), kind, href ? { label, onClick: () => { location.href = href; } } : null);
  });
  // 顯示過就把網址上的訊息拿掉，重新整理或按上一頁時才不會再跳一次
  if (messages.length) {
    const url = new URL(location.href);
    for (const key of ["msg", "error", "warn"]) url.searchParams.delete(key);
    history.replaceState(history.state, "", url);
  }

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

    const markRead = (id) => fetch(`/api/notifications/${id}/read`, { method: "POST", keepalive: true }).catch(() => {});

    const openNotification = (item) => {
      if (!item.is_read) markRead(item.id);
      if (item.link) location.href = item.link;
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
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "notif-item" + (item.is_read ? "" : " is-unread");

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

        const time = document.createElement("div");
        time.className = "notif-item-time";
        time.textContent = item.time_text || "";

        btn.append(head, msg, time);
        btn.addEventListener("click", () => openNotification(item));
        notifList.append(btn);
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
        const res = await fetch("/api/notifications", { headers: { Accept: "application/json" } });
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
