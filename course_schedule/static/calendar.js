// course_schedule/static/calendar.js：排課週曆（使用 FullCalendar 套件）
document.addEventListener("DOMContentLoaded", () => {
  const el = document.getElementById("calendar");
  const isAdmin = el.dataset.admin === "1";
  const isStudent = el.dataset.student === "1";
  const userId = Number(el.dataset.user);
  const roomSelect = document.getElementById("roomSelect");
  const isPhone = window.matchMedia("(max-width: 700px)").matches;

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
    editable: isAdmin,                   // 只有管理員能拖曳
    eventDurationEditable: isAdmin,      // 只有管理員能拉伸時間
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
          success(markConflicts(events));
          if (saved) reportSaved(events);
        })
        .catch((e) => { toast("課表載入失敗，請重新整理頁面", true); failure(e); });
    },
    eventDrop: handleChange,
    eventResize: handleChange,
    slotEventOverlap: false,             // 重疊的課程左右並排，不再互相蓋住
    eventMaxStack: 4,
    eventClassNames: (arg) => ["ev", colorClass(arg.event.extendedProps)],
    eventDidMount: (info) => {           // 滑過顯示完整資訊
      info.el.title = info.event.extendedProps.tip;
    },
    eventClick: (info) => showDetail(info.event),
    eventContent: (arg) => {
      const p = arg.event.extendedProps;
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
      return { domNodes: [box] };
    },
  });
  calendar.render();                     // 一定要有，否則不會畫出週曆

  // 切換教室時重新載入事件
  roomSelect.addEventListener("change", () => calendar.refetchEvents());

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
    if (conflict) toast(`已更新整學期 ${total} 堂，其中 ${conflict} 堂和其他課程或借用衝突`, true, undo);
    else toast(`已更新整學期 ${total} 堂`, false, undo);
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
      toast("復原失敗，請重新整理後確認時段", true);
    }
    calendar.refetchEvents();
  }

  // ---------- 管理員拖曳或拉伸後，把新時間存到後端（整學期一起改） ----------
  async function handleChange(info) {
    try {
      const res = await fetch(`/schedule/sessions/${info.event.id}/move`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ start: info.event.startStr, end: info.event.endStr }),
      });
      if (!res.ok) throw new Error();
      const data = await res.json();
      saved = { ids: data.ids, conflict: data.conflict, before: data.before };
      calendar.refetchEvents();          // 重新計算哪些時段衝突，載入完會呼叫 reportSaved
    } catch (e) {
      toast("儲存失敗，已還原到原本的時段", true);
      info.revert();                     // 失敗就彈回原位
    }
  }
});
