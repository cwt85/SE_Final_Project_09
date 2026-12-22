// course_schedule/static/calendar.js：排課週曆（使用 FullCalendar 套件）
document.addEventListener("DOMContentLoaded", () => {
  const el = document.getElementById("calendar");
  const isAdmin = el.dataset.admin === "1";
  const isStudent = el.dataset.student === "1";
  const isTeacher = el.dataset.teacher === "1";
  let onlyMine = false;                  // 老師按「只看我的課程」後為 true
  const userId = Number(el.dataset.user);
  const roomSelect = document.getElementById("roomSelect");
  const isPhone = window.matchMedia("(max-width: 700px)").matches;
  const panel = document.getElementById("edit-panel");   // 右邊的編輯面板，只有管理員、老師有
  const canEditCourse = (p) => p.kind === "course" && p.course_id && (isAdmin || p.teacher_id === userId);

  let saved = null;                      // 剛拖曳儲存的結果 {ids, conflict, before}，重新載入後用來顯示結果

  // 標出衝突的時段，規則和「衝突清單」一致：時間重疊，而且同教室或同老師。
  // 學生看到的是自己的課表，一個人不能同時上兩門課，所以時間重疊就算衝堂。
  function markConflicts(events) {
    const byDate = new Map();             // 先依日期分組，只比較同一天的，資料多時才不會變慢
    for (const ev of events) {
      const date = ev.start.slice(0, 10);
      if (!byDate.has(date)) byDate.set(date, []);
      byDate.get(date).push(ev);
    }
    for (const group of byDate.values()) {
      for (const a of group) {
        const pa = a.extendedProps;
        pa.conflict = group.some((b) => {
          const pb = b.extendedProps;
          return b !== a && a.start < b.end && b.start < a.end &&
            (isStudent || pa.room === pb.room || (pa.teacher_id && pa.teacher_id === pb.teacher_id));
        });
      }
    }
    return events;
  }

  // 標出哪些時段可以拖曳（管理員全部；老師只有自己的課，後端也會檢查），
  // 並在老師按了「只看我的課程」時，濾掉別人的課（借用維持由教室選單決定）
  function prepare(events) {
    for (const ev of events) {
      const p = ev.extendedProps;
      if (p.kind === "course") ev.editable = isAdmin || (isTeacher && p.teacher_id === userId);
    }
    return onlyMine
      ? events.filter((ev) => ev.extendedProps.kind !== "course" || ev.extendedProps.teacher_id === userId)
      : events;
  }

  // 每個時段用哪個顏色（對應 common/static/style.css 的 .ev-*）
  function colorClass(p) {
    if (p.conflict) return "ev-conflict";
    if (p.kind === "booking") return "ev-booking";
    return p.teacher_id === userId ? "ev-mine" : "ev-course";
  }

  const calendar = new FullCalendar.Calendar(el, {
    initialView: isPhone ? "timeGridDay" : "timeGridWeek",  // 手機放不下七天，改看單日
    headerToolbar: { left: "prev,next today", center: "title", right: "timeGridWeek,timeGridDay,listWeek" },
    locale: "zh-tw",
    buttonText: { today: "今天", week: "週", day: "日", list: "清單" },
    noEventsText: "這一週沒有課程",
    timeHint: "時間", eventHint: "課程",   // 清單檢視的欄位名稱（給螢幕報讀軟體）
    firstDay: 1,
    slotMinTime: "07:00:00",             // 和空間借用的開放時間相同，晚上的課和借用才看得到
    slotMaxTime: "22:00:00",
    slotDuration: "00:30:00",
    slotLabelFormat: { hour: "2-digit", minute: "2-digit", hour12: false },
    eventTimeFormat: { hour: "2-digit", minute: "2-digit", hour12: false },
    allDaySlot: false,
    height: "auto",
    editable: isAdmin || isTeacher,   // 管理員可拖曳全部，老師只能拖曳自己的課（見 prepare）
    eventDurationEditable: isAdmin || isTeacher,   // 同上，拉伸時間
    // 依教室下拉選單取得事件；選了教室就會附上該教室當週的借用
    events: (info, success, failure) => {
      // 後端用 start 判斷要疊哪一週的借用，並假設它是週一；單日檢視的 start 不一定是週一，先換算
      const monday = new Date(info.start);
      monday.setDate(monday.getDate() - (monday.getDay() + 6) % 7);   // getDay()：週日=0、週一=1
      const start = [monday.getFullYear(), monday.getMonth() + 1, monday.getDate()]
        .map((n) => String(n).padStart(2, "0")).join("-");
      fetch(`/schedule/events?room_id=${roomSelect.value}&start=${start}`)
        .then((r) => { if (!r.ok) throw new Error(); return r.json(); })
        .then((events) => {
          success(prepare(markConflicts(events)));   // 衝突先用全部課程算，再濾掉別人的
          if (saved) reportSaved(events);
        })
        .catch((e) => { toast("課表載入失敗，請重新整理頁面", "error"); failure(e); });
    },
    selectable: Boolean(panel),          // 點或拖過空白時段：在右邊開新增課程的表單
    selectMirror: false,                 // 拖曳時改用自己的「＋ 新增課程」區塊（見下方 slot-hover）
    select: (info) => { openNew(info.start, info.end); },
    eventDrop: handleChange,
    eventResize: handleChange,
    slotEventOverlap: false,             // 重疊的課程左右並排，不再互相蓋住
    eventMaxStack: 4,
    eventClassNames: (arg) => arg.event.extendedProps.kind === "pending"
      ? ["slot-pending"] : ["ev", colorClass(arg.event.extendedProps)],
    // 滑過時段顯示浮框（common/static/app.js 的 eventCard）；點浮框和點時段一樣會打開詳細資料
    eventDidMount: (info) => {
      if (info.isMirror || info.event.extendedProps.kind === "pending") return;   // 拖曳中的分身、正在新增的時段
      // 週曆重新載入資料時可能沿用同一個元素，所以每次都拿最新的事件
      const latest = () => calendar.getEventById(info.event.id) || info.event;
      eventCard.bind(info.el, () => {
        const p = latest().extendedProps;
        return { ...p.card, conflict: p.conflict };
      }, { side: true, onClick: () => showDetail(latest()) });
    },
    eventWillUnmount: (info) => eventCard.release(info.el),   // 時段被移除（換週、換教室）時收起浮框
    eventClick: (info) => { if (info.event.extendedProps.kind !== "pending") showDetail(info.event); },
    eventContent: (arg) => {
      const p = arg.event.extendedProps;
      if (p.kind === "pending") return { html: "＋ 新增課程" };   // 正在新增的時段（見 openNew）
      const box = document.createElement("div");
      box.className = "ev-text";
      // 用 textContent 而不是組 HTML 字串：課名裡就算有 <script> 也只會當成文字顯示
      const add = (tag, text) => {
        const line = document.createElement(tag);
        line.textContent = text;
        box.append(line);
      };
      add("b", p.kind === "booking" ? `借用：${p.name}` : p.name);
      add("span", p.room);
      if (p.teacher) add("span", p.teacher);
      if (panel && canEditCourse(p)) {   // 滑過才出現的「編輯」按鈕（樣式見 schedule.css 的 .ev-edit）
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "ev-edit";
        btn.textContent = "編輯";
        btn.setAttribute("aria-label", `編輯「${p.name}」`);
        // 擋住按下的事件，否則週曆會當成要開始拖曳或打開詳細資料
        for (const type of ["pointerdown", "mousedown", "touchstart"]) btn.addEventListener(type, (e) => e.stopPropagation());
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          openPanel(`/schedule/${p.course_id}/edit`, { sessionId: arg.event.id });
        });
        box.append(btn);
      }
      return { domNodes: [box] };
    },
  });
  calendar.render();                     // 一定要有，否則不會畫出週曆

  // ---------- 滑到空白時段：標出那一格（星期 × 30 分鐘），提示可以點下去新增課程 ----------
  if (panel) {
    const hover = document.createElement("div");
    hover.className = "slot-hover";
    hover.textContent = "＋ 新增課程";
    hover.hidden = true;
    document.body.append(hover);
    const inside = (r, x, y) => x >= r.left && x < r.right && y >= r.top && y < r.bottom;
    // 滑鼠底下是哪一天、哪個半小時；不在空白時段上就回傳 null
    function cellAt(e) {
      const col = [...el.querySelectorAll(".fc-timegrid-col[data-date]")]
        .find((c) => inside(c.getBoundingClientRect(), e.clientX, e.clientY));
      const lane = [...el.querySelectorAll(".fc-timegrid-slot-lane")]
        .find((l) => inside(l.getBoundingClientRect(), e.clientX, e.clientY));
      return col && lane ? { c: col.getBoundingClientRect(), l: lane.getBoundingClientRect() } : null;
    }
    // 畫出從 a 到 b 的區塊（同一天，上下延伸）
    function show(a, b = a) {
      const top = Math.min(a.l.top, b.l.top), bottom = Math.max(a.l.bottom, b.l.bottom);
      Object.assign(hover.style, {
        left: `${a.c.left + scrollX}px`, top: `${top + scrollY}px`,
        width: `${a.c.width}px`, height: `${bottom - top}px`,
      });
      hover.hidden = false;
    }
    let anchor = null;                   // 在空白時段按下時的那一格；拖曳時區塊從這裡延伸，不會消失
    el.addEventListener("mousedown", (e) => {
      anchor = e.button === 0 && !e.target.closest(".fc-event") ? cellAt(e) : null;
      if (anchor) show(anchor); else hover.hidden = true;
    });
    el.addEventListener("mousemove", (e) => {
      if (e.buttons) {                   // 拖曳中：只有從空白時段開始拖的才跟著延伸
        const cell = anchor && cellAt(e);
        if (cell) show(anchor, cell);
        else if (!anchor) hover.hidden = true;
        return;
      }
      anchor = null;
      const cell = !e.target.closest(".fc-event") && cellAt(e);
      if (cell) show(cell); else hover.hidden = true;
    });
    el.addEventListener("mouseleave", (e) => { if (!e.buttons) hover.hidden = true; });
    document.addEventListener("mouseup", () => {
      if (anchor) hover.hidden = true;   // 放開後會打開右邊面板、週曆變窄，舊位置就不準了
      anchor = null;
    });
  }

  // 切換教室時重新載入事件
  roomSelect.addEventListener("change", () => calendar.refetchEvents());

  // 老師：只看自己的課程
  const mineBtn = document.getElementById("mineToggle");
  if (mineBtn) {
    mineBtn.addEventListener("click", () => {
      onlyMine = !onlyMine;
      mineBtn.setAttribute("aria-pressed", String(onlyMine));
      mineBtn.textContent = onlyMine ? "顯示全部課程" : "只看我的課程";
      calendar.refetchEvents();
    });
  }

  // ---------- 右邊的編輯面板：抓現有的新增／編輯表單頁，只取表單放進來 ----------
  const editBody = document.getElementById("edit-body");
  const editTitle = document.getElementById("edit-title");
  const editClose = document.getElementById("edit-close");

  // 打開／關閉面板；關閉時週曆佔滿整個寬度，所以要請週曆重新計算大小
  function setPanelOpen(open) {
    panel.hidden = !open;
    panel.parentElement.classList.toggle("editing", open);
    calendar.updateSize();
  }

  // 拖曳選好的時段：放開後留在週曆上，直到新增完成、取消或改編輯別的課
  let pending = null;
  function clearPending() {
    if (pending) pending.remove();
    pending = null;
  }

  function closePanel() {
    clearPending();
    editBody.replaceChildren();
    setPanelOpen(false);
  }
  if (editClose) editClose.addEventListener("click", closePanel);

  // 把表單頁（新增、編輯或錯誤時重新顯示的頁面）放進面板；url 是表單要送去的地方
  function showForm(html, url, opts = {}) {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const form = doc.getElementById("course-form");
    if (!form) throw new Error("no form");
    editTitle.textContent = doc.querySelector(".page-head h1")?.textContent || "課程編輯";
    editBody.replaceChildren();
    const error = doc.querySelector('[data-toast="error"]');   // 後端的錯誤訊息（見 base.html）
    if (error) toast(error.textContent.trim(), "error");
    form.classList.remove("panel");
    editBody.append(form);
    setPanelOpen(true);
    // 「取消」不要離開週曆，改成關掉面板
    const cancel = form.querySelector('.form-foot a[href="/schedule"]');
    if (cancel) cancel.addEventListener("click", (e) => { e.preventDefault(); closePanel(); });
    // 從課程方塊打開整門課時，另外提供「只改這一堂」
    if (opts.sessionId && !url.includes("session_id")) {
      const one = document.createElement("a");
      one.className = "button secondary";
      one.href = `${url}?session_id=${opts.sessionId}`;
      one.textContent = "只改這一堂";
      one.addEventListener("click", (e) => { e.preventDefault(); openPanel(one.href); });
      form.querySelector(".form-foot").append(one);
    }
    form.addEventListener("submit", (e) => { e.preventDefault(); submitForm(form, url); });
    if (opts.prefill) {
      for (const [name, value] of Object.entries(opts.prefill)) {
        const field = form.elements[name];
        if (field && value !== undefined) field.value = value;
      }
    }
    panel.scrollIntoView({ block: "nearest", behavior: "smooth" });
    form.querySelector("input:not([type=hidden]), select")?.focus({ preventScroll: true });
  }

  async function openPanel(url, opts = {}) {
    if (!panel) { location.href = url; return; }
    if (!opts.prefill) clearPending();   // 改去編輯別的課，就不再標示剛選的時段
    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error();
      showForm(await res.text(), url, opts);   // 表單送回同一個網址（後端從表單欄位讀 session_id）
      return true;
    } catch (e) {
      toast("表單載入失敗，請重新整理頁面", "error");
      return false;
    }
  }

  // 點空白時段：新增課程，星期、時間、日期、教室先幫忙填好
  function openNew(start, end) {
    calendar.unselect();
    clearPending();
    pending = calendar.addEvent({ start, end, editable: false, extendedProps: { kind: "pending" } });
    const pad = (n) => String(n).padStart(2, "0");
    const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    openPanel("/schedule/new", { prefill: {
      weekday: String((start.getDay() + 6) % 7), start_time: hm(start), end_time: hm(end),
      start_date: ymd(start), room_id: roomSelect.value !== "0" ? roomSelect.value : undefined,
    } });
  }

  // 送出表單：成功時後端會導回 /schedule?msg=…，失敗時回傳帶錯誤訊息的表單頁
  async function submitForm(form, url) {
    const button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    try {
      const res = await fetch(url, { method: "POST", body: new FormData(form) });
      if (!res.ok) throw new Error();
      const to = new URL(res.url);
      if (res.redirected && to.pathname === "/schedule") {
        const warn = Number(to.searchParams.get("warn") || 0);
        const msg = to.searchParams.get("msg") || "已儲存";
        toast(warn ? `${msg}；有 ${warn} 堂和其他課程或借用衝突` : msg, warn ? "warn" : "ok");
        closePanel();
        calendar.refetchEvents();
      } else {
        showForm(await res.text(), url);
      }
    } catch (e) {
      toast("儲存失敗，請再試一次", "error");
      button.disabled = false;
    }
  }

  // 詳細資料對話框裡的「編輯」連結：不換頁，改在右邊打開
  for (const id of ["detail-edit", "detail-edit-one"]) {
    const link = document.getElementById(id);
    link.addEventListener("click", (e) => {
      if (!panel) return;
      e.preventDefault();
      document.getElementById("detail-dialog").close();
      openPanel(link.getAttribute("href"));
    });
  }

  // 從課程清單過來：?edit=課程編號 或 ?new=1，直接打開面板，並跳到那門課開始的那一週
  const params = new URLSearchParams(location.search);
  if (panel && params.get("edit")) {
    openPanel(`/schedule/${encodeURIComponent(params.get("edit"))}/edit`).then((ok) => {
      const first = ok && editBody.querySelector('[name="start_date"]')?.value;
      const last = ok && editBody.querySelector('[name="end_date"]')?.value;
      const today = new Date().toLocaleDateString("sv");   // YYYY-MM-DD
      if (first && !(first <= today && today <= last)) calendar.gotoDate(first);   // 這週沒上課才跳過去
    });
  } else if (panel && params.get("new")) {
    openPanel("/schedule/new");
  }

  // ---------- 點擊時段：顯示詳細資料 ----------
  function showDetail(event) {
    const p = event.extendedProps;
    const hhmm = (d) => d.toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
    const day = event.start.toLocaleDateString("zh-TW", { month: "long", day: "numeric", weekday: "long" });
    document.getElementById("detail-title").textContent = event.title;
    const list = document.getElementById("detail-list");
    list.replaceChildren();
    for (const [label, value] of [["日期", day], ["時間", `${hhmm(event.start)}–${hhmm(event.end)}`],
                                  ["教室", p.room], ["老師", p.teacher]]) {
      if (!value) continue;
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = label;
      dd.textContent = value;
      list.append(dt, dd);
    }
    document.getElementById("detail-conflict").hidden = !p.conflict;
    // 只有管理員或這門課的老師可以編輯（後端也會檢查）
    const edit = document.getElementById("detail-edit");
    edit.hidden = !(p.course_id && (isAdmin || p.teacher_id === userId));
    edit.href = `/schedule/${p.course_id}/edit`;
    const one = document.getElementById("detail-edit-one");   // 只改這一堂
    one.hidden = edit.hidden;
    one.href = `/schedule/${p.course_id}/edit?session_id=${event.id}`;
    document.getElementById("detail-dialog").showModal();
  }

  // 後端只檢查同教室的衝突，老師衝堂要看週曆重算的結果，兩個有一個就提醒
  function reportSaved(events) {
    const ids = new Set(saved.ids);
    const shown = events.filter((e) => ids.has(e.id) && e.extendedProps.conflict).length;
    const conflict = Math.max(saved.conflict, shown);
    const total = ids.size;
    const before = saved.before;
    const undo = { label: "復原", onClick: () => undoMove(before) };
    saved = null;
    if (conflict) toast(`已更新整學期 ${total} 堂，其中 ${conflict} 堂和其他課程或借用衝突`, "warn", undo);
    else toast(`已更新整學期 ${total} 堂`, "ok", undo);
  }

  // 按「復原」：把每一堂各自改回拖曳前的時段
  async function undoMove(before) {
    try {
      const res = await fetch("/schedule/sessions/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ changes: before }),
      });
      if (!res.ok) throw new Error();
      toast("已復原到拖曳前的時段");
    } catch (e) {
      toast("復原失敗，請重新整理後確認時段", "error");
    }
    calendar.refetchEvents();
  }

  // ---------- 管理員拖曳或拉伸後，把新時間存到後端（整學期一起改） ----------
  async function handleChange(info) {
    let reason = "儲存失敗";
    try {
      const res = await fetch(`/schedule/sessions/${info.event.id}/move`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ start: info.event.startStr, end: info.event.endStr }),
      });
      if (res.status === 400) {          // 時段不合規定（例如超出 07:00～21:00）：錯誤頁的標題就是原因
        const doc = new DOMParser().parseFromString(await res.text(), "text/html");
        reason = doc.querySelector(".form-box h1")?.textContent || reason;
      }
      if (!res.ok) throw new Error();
      const data = await res.json();
      saved = { ids: data.ids, conflict: data.conflict, before: data.before };
      calendar.refetchEvents();          // 重新計算哪些時段衝突，載入完會呼叫 reportSaved
    } catch (e) {
      toast(`${reason}，已還原到原本的時段`, "error");
      info.revert();                     // 失敗就彈回原位
    }
  }
});