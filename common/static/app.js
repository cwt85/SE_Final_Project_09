// common/static/app.js：全站共用的小互動，base.html 會自動載入
(() => {
  // ---------- 手機版：展開／收合選單 ----------
  const menuButton = document.getElementById("menu-button");
  const sidebar = document.getElementById("sidebar");
  menuButton.addEventListener("click", () => {
    const open = sidebar.classList.toggle("open");
    menuButton.setAttribute("aria-expanded", open);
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
  let timer;
  window.toast = (text, isError = false) => {
    const el = document.getElementById("toast");
    el.textContent = text;
    el.classList.toggle("is-error", isError);
    el.hidden = false;
    clearTimeout(timer);
    timer = setTimeout(() => { el.hidden = true; }, isError ? 8000 : 4000);
  };
})();
