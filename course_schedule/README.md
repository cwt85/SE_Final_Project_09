# course_schedule/ — 模組③ 課程排課

負責人：＿＿＿wenyufennn＿＿＿

讓老師登記想排課的時段（課程、日期、時段、希望的教室），以週曆檢視所有排課；管理員可以調整所有課程、查看衝突、用拖拉的方式改時間。

## 需求清單

- [x] 登入才能使用（整個 router 都已加上 `require_login`）
- [x] 老師可以登記想要排課的時段（課程、日期、區間、希望的教室）
  - [x] 新增課程、修改課程、刪除課程
  - [x] 以清單方式列出自己的課程
  - [x] **只能調整自己的課程** 
  - [x] 管理員可以增刪調整所有課程，並將課程**指派給老師**
(備註：指派功能：管理員編輯頁面多一個 授課老師 欄位，老師的頁面後沒有這個欄位)
- [x] 可以用**週曆**形式檢視所有目前排課的狀態
(備註：course_schedule/routes.py中的_ensure_enroll_table函式，是學生端的額外功能，用來儲存學生自己選課的資料，學生只能看到自己選的課。
      這張表不在 sql/01_schema.sql，第一次使用時自動建立；目前的雲端資料庫（Neon，帳號 neondb_owner）有建表權限，不需要手動建立)
- [x] 管理員可以列出所有老師課程中**時間衝突**的課程清單
- [x] 管理員可以透過滑鼠 **drag & drop** 修改課程的日期時間
- [x] **整合**：週曆上同時顯示該教室的借用占用（`common.occupancy.get_week_occupancy`）

## 檔案說明

| 檔案 | 用途 |
|---|---|
| `routes.py` | 這個模組的所有網址（`/schedule` 開頭） |
| `templates/course_schedule/` | 這個模組的頁面 |
| `static/calendar.js` | 週曆（FullCalendar 6，從 CDN 載入）：取事件、管理員拖曳後 POST 新時間，網址是 `/static/course_schedule/calendar.js` |

## 網址

| 網址 | 說明 | 權限 | 狀態 |
|---|---|---|---|
| `GET /schedule` | 課程清單（學生：自己選的；老師：自己的；管理員：全部） | 登入 | ✅ |
| `GET /schedule/new` | 新增課程表單（可設定每週重複 N 週） | 老師、管理員 | ✅ |
| `POST /schedule/new` | 送出新增（有衝突只警告、不阻擋） | 老師、管理員 | ✅ |
| `GET /schedule/{id}/edit` | 編輯課程表單（管理員多一個「授課老師」欄位） | 本人、管理員 | ✅ |
| `POST /schedule/{id}/edit` | 送出修改（時段有改就重排整學期；只改課名或老師時不動時段） | 本人、管理員 | ✅ |
| `POST /schedule/{id}/delete` | 刪除課程（連同所有時段） | 本人、管理員 | ✅ |
| `GET /schedule/calendar` | 排課週曆（可選教室疊加借用占用） | 登入 | ✅ |
| `GET /schedule/events?room_id=&start=` | 週曆事件 JSON（給 `calendar.js` 用） | 登入 | ✅ |
| `POST /schedule/sessions/{id}/move` | 拖曳一堂，整學期都改成新的星期與時間（JSON） | 本人、管理員 | ✅ |
| `POST /schedule/sessions/save` | 拖曳後按「復原」，把每一堂改回原本的時段（JSON） | 本人、管理員 | ✅ |
| `GET /schedule/conflicts` | 衝突清單（課程互撞，以及課程和已核准借用重疊） | 管理員 | ✅ |
| `GET /schedule/enroll?q=` | 學生選課頁（可搜尋課號、課名、老師） | 學生 | ✅ |
| `POST /schedule/enroll` | 加選勾選的課程 | 學生 | ✅ |
| `POST /schedule/{id}/unenroll` | 退選 | 學生 | ✅ |

## 使用的資料表

本模組**負責** `courses`、`course_sessions`、`course_enrollments`（自動建立）；**只讀** `rooms`、`users`。
欄位說明見 [`docs/database.md`](../docs/database.md) 第 4.7～4.9 節。

- **課程**（`courses`）：課名、授課老師。「指派給老師」就是修改 `teacher_id`。
- **上課時段**（`course_sessions`）：每一次上課一列。drag & drop 改時間，就是更新這門課每一列的 `session_date`、`start_time`、`end_time`（各堂留在原本那一週）。

## 實作提示

- **「只能調整自己的課程」一定要在後端檢查**：修改或刪除前先查出那門課，確認 `course.teacher_id == user["id"]` 或 `user["role"] == "admin"`，否則回 403。不能只靠畫面上把按鈕藏起來。
- **衝突清單的 SQL** 已經寫好並測試過，在 [`docs/database.md`](../docs/database.md) 第 5.3 節。測試資料裡刻意放了兩組衝突（教室衝突、老師衝堂）。
- **週曆和 drag & drop** 建議用 [FullCalendar](https://fullcalendar.io/)（`timeGridWeek` 檢視、`editable: true`）。拖拉結束時會觸發 `eventDrop`，在裡面用 `fetch()` 把新的日期時間 POST 到後端（例如 `POST /schedule/sessions/{id}/move`），後端回傳 JSON 即可。
- **每週重複的課**：新增課程時提供「每週重複 N 週」，後端用迴圈一次新增 N 列 `course_sessions`。
- **上課時間限 07:00～21:00**：畫面上可以選任何時間，送出時由後端檢查（`CLASS_START`、`CLASS_END`），超出就不儲存並顯示原因。
- 排課**允許**時段衝突（老師填的是「希望」），由管理員事後看衝突清單再調整，所以新增時不要擋，但可以顯示警告。
