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

  // ---------- 通知 ----------
  // 用法：toast("已儲存") 或 toast("儲存失敗", true)
  // 帶一個按鈕：toast("已更新", false, { label: "復原", onClick: () => {...} })，會顯示久一點
  let timer;
  window.toast = (text, isError = false, action = null) => {
    const el = document.getElementById("toast");
    el.textContent = text;
    if (action) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = action.label;
      button.addEventListener("click", () => { el.hidden = true; action.onClick(); });
      el.append(button);
    }
    el.classList.toggle("is-error", isError);
    el.hidden = false;
    clearTimeout(timer);
    timer = setTimeout(() => { el.hidden = true; }, action ? 12000 : isError ? 8000 : 4000);
  };
})();
