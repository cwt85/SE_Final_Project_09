// space_query/static/rooms.js：空間列表的樓層＋關鍵字篩選 → /static/space_query/rooms.js
// 空間查詢（index.html）、教室資料管理（admin.html）、首頁的使用看板（common/home.html）共用，HTML 見 _macros.html 的 room_filters

// 一組按鈕只有一個是選取狀態；點選後執行 onPick(被點的按鈕)
function pickOne(buttons, onPick) {
  buttons.forEach(btn => btn.addEventListener('click', () => {
    buttons.forEach(b => {
      b.classList.toggle('active', b === btn);
      b.setAttribute('aria-pressed', b === btn);
    });
    onPick(btn);
  }));
}

// 大括號讓裡面的變數只在這個檔案有效，不會和頁面上其他程式撞名
{
  const rows = [...document.querySelectorAll('#room-table [data-floor]')];
  const search = document.getElementById('room-search');
  // 下拉選單（空間類型、是否開放借用）：選單的 data-room-key 對應每一列的 data-xxx，空字串代表全部
  const selects = [...document.querySelectorAll('.room-filters select[data-room-key]')];
  let floor = '';                          // 空字串代表全部樓層

  // 樓層、下拉選單和關鍵字都符合才顯示
  const applyFilter = () => {
    const q = search.value.trim().toLowerCase();
    rows.forEach(r => {
      const selectOk = selects.every(s => !s.value || r.dataset[s.dataset.roomKey] === s.value);
      r.hidden = (floor !== '' && r.dataset.floor !== floor) || !selectOk || !r.textContent.toLowerCase().includes(q);
    });
    // 有資料、但全部被篩掉時，才顯示「沒有符合的空間」
    document.getElementById('room-none').hidden = rows.length === 0 || rows.some(r => !r.hidden);
  };

  // 記住選取的樓層，編輯完回到列表時不用重選。
  // sessionStorage 只存在這個分頁，關掉就清除；用網址當名稱，兩個頁面各記各的
  const key = 'room-floor:' + location.pathname;
  const floorButtons = [...document.querySelectorAll('button[data-floor]')];
  pickOne(floorButtons, btn => {
    floor = btn.dataset.floor;
    sessionStorage.setItem(key, floor);
    applyFilter();
  });
  // 還原上次的樓層；那一層已經沒有空間（沒有按鈕）時就維持「全部」
  floorButtons.find(b => b.dataset.floor === sessionStorage.getItem(key))?.click();

  search.addEventListener('input', applyFilter);
  selects.forEach(s => s.addEventListener('change', applyFilter));
  applyFilter();                           // 按上一頁回來時，瀏覽器可能保留了關鍵字
}
