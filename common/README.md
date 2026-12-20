# common/ — 共用模組

三個模組**都會用到**的東西放這裡：資料庫連線、登入與權限、帳號註冊與審核、共用版面、教室占用查詢。

> ⚠ 這個資料夾的修改會影響所有人。改之前請先在群組說一聲，改完請通知大家 `git pull`。

## 檔案說明

| 檔案 | 用途 |
|---|---|
| `config.py` | 讀取 `.env` 的設定（`DATABASE_URL`、`CLOUD_DATABASE_URL`、`SESSION_SECRET`）；偵測到 `VERCEL=1` 時只提供雲端模式 |
| `db.py` | 本地／雲端兩個連線池；各模組用 `db: DB` 取得目前模式的連線 |
| `auth.py` | 密碼雜湊、登入狀態、權限檢查（`LoginUser`、`TeacherUser`、`AdminUser`） |
| `templating.py` | 共用的 Jinja2 設定；`render()` 會自動把登入者放進模板 |
| `occupancy.py` | **整合用**：教室占用與時段衝突查詢，借用和排課模組都要用；`event_card()` 決定時段浮框裡每種身分看得到哪些資料 |
| `dashboard.py` | 首頁「今日總覽」的查詢：教室使用看板、管理員待辦數量、我的行程 |
| `routes.py` | 共用網址：首頁、登入、登出、註冊、帳號審核 |
| `templates/common/` | `base.html`（左側選單和版面，新增頁面要放進選單時改裡面的 `NAV`）、登入、註冊、帳號管理、錯誤頁 |
| `static/style.css` | 全站共用樣式，配色取自樓層導覽圖，要改顏色只改最上面的變數 |
| `static/app.js` | 共用互動：手機選單、送出前確認、表格篩選、通知、時段浮框（`data-card`／`eventCard`，用法見檔案內註解） |

## 共用網址

| 網址 | 說明 | 權限 |
|---|---|---|
| `GET /` | 今日總覽（`?day=2026-12-15` 看別天；滑過看板的時段會顯示詳細資訊與教室縮圖；沒登入看不到課名、老師與借用事由，借用人只有管理員和本人看得到） | 公開 |
| `GET/POST /login` | 登入（`?next=` 登入後跳回原頁） | 公開 |
| `GET /logout` | 登出（保留本地／雲端模式設定） | 公開 |
| `POST /db-mode` | 切換本地／雲端模式（會自動登出） | 公開 |
| `GET/POST /register` | 註冊（新帳號是「待審核」狀態） | 公開 |
| `GET /admin/users` | 帳號列表與審核 | 管理員 |
| `POST /admin/users/{id}/status` | 核准／退回／停用 | 管理員 |
| `POST /admin/users/{id}/role` | 修改角色 | 管理員 |

## 在你的模組裡怎麼用

### 1. 權限檢查與資料庫連線

```python
from fastapi import APIRouter, Form, Request
from common.auth import LoginUser, TeacherUser, AdminUser
from common.db import DB
from common.templating import render

router = APIRouter(prefix="/xxx")

@router.get("/page")
async def page(request: Request, user: LoginUser, db: DB):
    # 能執行到這裡，代表一定已經登入
    # user = {"id": 4, "username": "student1", "full_name": "陳同學", "role": "user"}
    cur = await db.execute("SELECT * FROM rooms WHERE id = %s", (1,))
    room = await cur.fetchone()
    return render(request, "xxx/page.html", room=room)

@router.post("/save")
async def save(request: Request, user: AdminUser, db: DB, name: str = Form(...)):
    # 表單欄位（有預設值的參數）要放在最後面，這是 Python 的規定
    ...
```

| 寫法 | 誰可以進來 | 不符合時 |
|---|---|---|
| `user: LoginUser` | 任何已登入的人 | 導向登入頁，登入後跳回來 |
| `user: TeacherUser` | 老師、管理員 | 403 錯誤頁 |
| `user: AdminUser` | 管理員 | 403 錯誤頁 |
| `current_user(request)` | 不檢查，回傳使用者或 `None` | — |

**參數順序：`request` → `user` → `db` → 表單欄位。** FastAPI 依照參數順序執行檢查，`user` 放在 `db` 前面，沒權限的請求就會先被擋下，不會白白去連資料庫。

> **畫面上把按鈕藏起來不等於安全**，有人可以直接輸入網址。每個需要權限的網址都一定要加 `user: ...`。

> **為什麼是 `db: DB`，而不是 `db=Depends(getDB)`？** FastAPI 預設會在「回應已經送給瀏覽器之後」才 commit。萬一 commit 失敗，使用者已經看到「成功」，資料其實沒存進去。`DB` 已經設定成在送出回應**之前** commit，所以請一律用 `db: DB`。

> **不用管現在是本地還是雲端模式**：`db: DB` 會自動連到使用者在登入頁選的那個資料庫。

### 2. 模板

所有頁面都繼承 `common/base.html`，這樣左側選單就會自動出現：

```jinja
{% extends "common/base.html" %}
{% block title %}頁面標題{% endblock %}
{% block head %}<link rel="stylesheet" href="/static/你的模組/xxx.css">{% endblock %}
{% block content %}
  <h1>內容</h1>
  {% if user %}哈囉 {{ user.full_name }}{% endif %}
{% endblock %}
{% block scripts %}<script src="/static/你的模組/xxx.js"></script>{% endblock %}
```

可以直接用的 CSS class：

| 用途 | class |
|---|---|
| 頁首（標題在左、按鈕在右） | `page-head`、`actions` |
| 白底區塊 | `panel`、`panel-head`、`panel-body` |
| 按鈕 | `button`、`secondary`（次要）、`danger`（刪除類）、`small-button` |
| 表格 | 外層 `table-wrap`；沒資料的那一格 `empty` |
| 長表單 | `form-sections`、`form-section`、`form-row`、`form-foot` |
| 頁面內的說明與狀態 | `alert alert-ok`／`alert-error`／`alert-warn`（只用在固定顯示的說明，操作結果請用下方的 toast）、`badge badge-<狀態>`、`muted` |
| 時段方塊 | `ev ev-course`（上課）、`ev-booking`（借用）、`ev-pending`（審核中）、`ev-conflict`（衝突） |

共用互動只要加屬性，不用寫 JS：

```html
<!-- 送出前跳出確認視窗（不要用瀏覽器的 confirm()） -->
<form method="post" action="..." data-confirm="確定要刪除嗎？" data-confirm-ok="刪除">
<!-- 即時篩選表格 -->
<input type="search" class="filter-input" data-filter="#表格的id">
```

**提示訊息一律用 toast 顯示：**

- 後端：`render(..., msg="已儲存")`（綠）或 `render(..., error="原因")`（紅）就會自動顯示，模板不用寫任何東西；細項可以再給 `problems=[...]`。表單送出後導回頁面時，用 `?msg=`／`?error=` 帶回來，再傳給 `render()`。
- 模板：其他提醒放一個 `<div hidden data-toast="warn">文字</div>`（黃）。
- JS：`toast("已儲存")`、`toast("有衝突", "warn")`、`toast("儲存失敗", "error")`。
- 表單欄位沒填好（`required`、`min`…）也會自動用 toast 提示，並把游標移到那一格。

### 3. 教室占用與衝突檢查（借用、排課必用）

```python
from common.occupancy import find_conflicts, get_week_occupancy, week_range

# 新增借用前檢查衝突；回傳空 list = 沒衝突
conflicts = await find_conflicts(db, room_id, day, start, end)

# 修改既有資料時要排除自己，否則會跟自己衝突
conflicts = await find_conflicts(db, room_id, day, start, end,
                                 exclude_source="course", exclude_id=session_id)

# 某教室某一週的所有占用（借用＋排課），畫週曆用
rows = await get_week_occupancy(db, room_id, some_date)
```

## 常見陷阱

- **SQL 欄位不要取名叫 `items`、`keys`、`values`、`get`、`update`。** 查詢結果是 Python 的 dict，這些名字剛好是 dict 內建的方法，模板裡寫 `row.items` 會拿到方法而不是資料。要用的話請用 `AS` 改名，例如 `AS item_list`。
- **SQL 一律用參數**（`%s`），不要用 f-string 把變數拼進 SQL，否則會有 SQL injection 漏洞。
- **表單送出後用 `RedirectResponse(..., status_code=303)` 導回列表頁**，避免使用者按 F5 時重複送出。
- **Session 裡的使用者資料是登入當下的快照。** 管理員改了某人的角色，那個人要重新登入才會生效。
