// space_query/static/floorplan-zoom.js：平面圖的滾輪縮放＋拖曳移動 → /static/space_query/floorplan-zoom.js
// 空間查詢（index.html）、教室詳細頁（detail.html）、空間編輯表單（form.html）共用
//
// 原理：外框（viewport）固定大小、overflow: hidden；裡面的內容（stage：平面圖＋圖釘）
// 用 CSS transform「先平移、再放大」。縮放時讓滑鼠底下那一點保持不動，
// 拖曳時只改平移量，最後把內容限制在外框內，不會拖到露出空白。
// 圖釘會反向縮放（--pin-scale = 1 / 放大倍率），放大地圖時圖釘大小維持不變。

window.FloorplanZoom = (() => {
  const DRAG_THRESHOLD = 5;   // 滑鼠移動超過 5px 才算拖曳，避免點圖釘時手抖被當成拖曳

  // 建立一個縮放控制器；opts.onChange(ctl) 會在倍率或位置改變後呼叫
  function create(viewport, stage, opts = {}) {
    const min = opts.min ?? 1;
    const max = opts.max ?? 5;
    let s = 1, tx = 0, ty = 0;            // 放大倍率、水平／垂直平移量（px）
    let lastW = viewport.clientWidth;      // 上次的外框寬度，視窗縮放時用來等比例換算平移量

    // 把平移量限制在「內容剛好蓋滿外框」的範圍
    function clamp() {
      const w = stage.offsetWidth, h = stage.offsetHeight;   // offset* 是 transform 之前的原始大小
      tx = Math.min(0, Math.max(w - w * s, tx));
      ty = Math.min(0, Math.max(h - h * s, ty));
    }

    function apply() {
      clamp();
      stage.style.transform = `translate(${tx}px, ${ty}px) scale(${s})`;
      stage.style.setProperty('--pin-scale', 1 / s);
      viewport.classList.toggle('is-zoomed', s > 1);
      if (opts.onChange) opts.onChange(api);
    }

    // 以外框內的 (cx, cy) 為中心縮放到 next 倍
    function zoomAt(next, cx, cy) {
      next = Math.min(max, Math.max(min, next));
      if (Math.abs(next - 1) < 0.01) next = 1;   // 接近 100% 就吸附到 100%
      // 縮放前，滑鼠底下的內容座標是 (cx - tx) / s；縮放後要讓它還在 cx
      tx = cx - (cx - tx) * next / s;
      ty = cy - (cy - ty) * next / s;
      s = next;
      apply();
    }

    // 滑鼠事件座標 → 外框內座標（扣掉框線）
    function localPoint(clientX, clientY) {
      const r = viewport.getBoundingClientRect();
      return { x: clientX - r.left - viewport.clientLeft, y: clientY - r.top - viewport.clientTop };
    }

    // ---------- 滾輪縮放 ----------
    viewport.addEventListener('wheel', e => {
      e.preventDefault();                                     // 不讓頁面跟著捲動
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY; // deltaMode 1 = 以「行」為單位（Firefox）
      const p = localPoint(e.clientX, e.clientY);
      zoomAt(s * Math.exp(-dy * 0.0015), p.x, p.y);            // 指數換算：每一格滾輪放大／縮小的比例固定
    }, { passive: false });

    // ---------- 拖曳移動（滑鼠）＋ 雙指縮放（觸控） ----------
    const pointers = new Map();   // 目前按著的指標：pointerId → {x, y}
    let start = null;             // 單指拖曳起點
    let pinch = null;             // 雙指縮放起點
    let dragged = false;          // 這次按下後有沒有真的拖曳（有的話要吞掉接著的 click）

    const midAndDist = () => {
      const [a, b] = [...pointers.values()];
      return { mid: localPoint((a.x + b.x) / 2, (a.y + b.y) / 2), dist: Math.hypot(a.x - b.x, a.y - b.y) };
    };
    const beginPan = (p) => { start = { x: p.x, y: p.y, tx, ty }; };

    viewport.addEventListener('pointerdown', e => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;   // 只處理左鍵
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 1) {
        dragged = false;
        beginPan({ x: e.clientX, y: e.clientY });
      } else if (pointers.size === 2) {
        const { mid, dist } = midAndDist();
        pinch = { mid, dist, s, tx, ty };
        dragged = true;
      }
    });

    viewport.addEventListener('pointermove', e => {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

      if (pointers.size >= 2 && pinch) {
        // 雙指：倍率 = 起始倍率 × 兩指距離變化；起始中點下的內容跟著目前中點走
        const { mid, dist } = midAndDist();
        const next = Math.min(max, Math.max(min, pinch.s * dist / pinch.dist));
        tx = mid.x - (pinch.mid.x - pinch.tx) * next / pinch.s;
        ty = mid.y - (pinch.mid.y - pinch.ty) * next / pinch.s;
        s = next;
        apply();
        return;
      }

      if (!start || s <= 1) return;        // 沒放大時沒有東西可以拖
      const dx = e.clientX - start.x, dy = e.clientY - start.y;
      if (!dragged) {
        if (Math.hypot(dx, dy) < DRAG_THRESHOLD) return;
        dragged = true;
        // 確定是拖曳才鎖定指標；太早鎖定會讓 click 的目標變成外框，點不到圖釘
        try { viewport.setPointerCapture(e.pointerId); } catch { /* 少數情況（例如指標已失效）不能鎖定，照樣拖曳 */ }
        viewport.classList.add('is-panning');
      }
      tx = start.tx + dx;
      ty = start.ty + dy;
      apply();
    });

    const endPointer = e => {
      if (!pointers.delete(e.pointerId)) return;
      if (pointers.size < 2) pinch = null;
      if (pointers.size === 1) beginPan([...pointers.values()][0]);   // 雙指放開一指，改成單指拖曳
      if (pointers.size === 0) { start = null; viewport.classList.remove('is-panning'); }
    };
    viewport.addEventListener('pointerup', endPointer);
    viewport.addEventListener('pointercancel', endPointer);

    // 拖曳結束時瀏覽器仍會送出 click：在捕獲階段攔下，避免誤點圖釘或誤設座標
    viewport.addEventListener('click', e => {
      if (dragged) { e.preventDefault(); e.stopPropagation(); dragged = false; }
    }, true);
    // 不要讓瀏覽器把圖片當成檔案拖走
    viewport.addEventListener('dragstart', e => e.preventDefault());

    // 視窗大小改變：平移量依寬度等比例換算
    new ResizeObserver(() => {
      const w = viewport.clientWidth;
      if (w > 0 && lastW > 0) { tx *= w / lastW; ty *= w / lastW; }
      lastW = w;
      if (w > 0) apply();
    }).observe(viewport);

    const api = {
      min, max,
      scale: () => s,
      zoomBy: f => zoomAt(s * f, viewport.clientWidth / 2, viewport.clientHeight / 2),   // 按鈕：以中心縮放
      reset: () => { s = 1; tx = 0; ty = 0; apply(); },
    };
    apply();
    return api;
  }

  // 把縮放列（－／百分比／＋／重設）綁到 getCtl() 回傳的控制器；回傳 refresh()，倍率變了就呼叫它更新顯示
  function bindBar(bar, getCtl) {
    const btn = name => bar.querySelector(`[data-zoom="${name}"]`);
    const inBtn = btn('in'), outBtn = btn('out'), resetBtn = btn('reset');
    const level = bar.querySelector('.zoom-level');
    inBtn.addEventListener('click', () => getCtl()?.zoomBy(1.5));
    outBtn.addEventListener('click', () => getCtl()?.zoomBy(1 / 1.5));
    resetBtn.addEventListener('click', () => getCtl()?.reset());

    const refresh = () => {
      const c = getCtl();
      if (!c) return;
      const s = c.scale();
      level.textContent = `${Math.round(s * 100)}%`;
      outBtn.disabled = resetBtn.disabled = s <= c.min;
      inBtn.disabled = s >= c.max;
    };
    refresh();
    return refresh;
  }

  // 最常見的用法：一個外框配一個縮放列
  function setup(viewport, stage, bar) {
    let refresh = () => {};
    const ctl = create(viewport, stage, { onChange: () => refresh() });
    if (bar) refresh = bindBar(bar, () => ctl);
    return ctl;
  }

  return { create, bindBar, setup };
})();
