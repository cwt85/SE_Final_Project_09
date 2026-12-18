# conftest.py：所有測試共用的設定與小工具（pytest 會自動載入這個檔案）
# 測試對象：本地模式（Docker，port 5433）的網站，預設 http://127.0.0.1:8765
# 測試資料一律用「E2E測試」/「E2E-」開頭，全部測試結束時自動清掉
# 執行方式見同資料夾的 README.md
import itertools
import os
import sys
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

# 專案根目錄 = 這個資料夾的上一層
PROJECT = str(Path(__file__).resolve().parent.parent)
os.environ.setdefault("PROJECT_DIR", PROJECT)
sys.path.insert(0, PROJECT)  # 讓測試可以 import 專案裡的函式（單元測試用）

from common.config import DATABASE_URLS  # noqa: E402

# 網站網址；要測別的 port 可以設環境變數 TEST_BASE_URL
BASE = os.environ.get("TEST_BASE_URL", "http://127.0.0.1:8765")
DB_URL = DATABASE_URLS["local"]
# 安全檢查：只准對本地 Docker 資料庫測試，絕不碰雲端
assert "5433" in DB_URL and "neon" not in DB_URL, "只能用本地資料庫測試"

TAG = "E2E測試"  # 借用事由、課名的前綴


# ---------- 資料庫 ----------
@pytest.fixture(scope="session")
def db():
	"""直接連資料庫（autocommit），用來準備資料與驗證結果。"""
	with psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row) as conn:
		yield conn
		# 全部測試結束：清掉測試資料（順序：子表 → 母表）
		conn.execute("DELETE FROM bookings WHERE purpose LIKE %s", (TAG + "%",))
		conn.execute("DELETE FROM courses WHERE name LIKE %s", (TAG + "%",))  # sessions 會 CASCADE
		conn.execute("DELETE FROM rooms WHERE room_code LIKE 'E2E-%'")


def q1(db, sql, params=()):
	"""查一列。"""
	return db.execute(sql, params).fetchone()


@pytest.fixture(scope="session")
def rooms(db):
	"""room_code → id，例如 rooms['M112']。"""
	return {r["room_code"]: r["id"] for r in db.execute("SELECT id, room_code FROM rooms")}


@pytest.fixture(scope="session")
def items(db):
	"""物品名稱 → dict（id、數量、所屬教室）。"""
	return {r["name"]: r for r in db.execute("SELECT id, name, total_quantity, room_id FROM items")}


@pytest.fixture(scope="session")
def users(db):
	return {r["username"]: r["id"] for r in db.execute("SELECT id, username FROM users")}


# ---------- 日期：每個測試拿一個「沒人用過的未來週一」，彼此不互相干擾 ----------
_week_counter = itertools.count(0)


@pytest.fixture(scope="session")
def base_monday(db):
	today = q1(db, "SELECT (now() AT TIME ZONE 'Asia/Taipei')::date AS d")["d"]
	far = today + timedelta(days=200)          # 遠離種子資料的日期
	return far - timedelta(days=far.weekday())  # 對齊到週一


@pytest.fixture
def monday(base_monday) -> date:
	return base_monday + timedelta(weeks=next(_week_counter))


# ---------- HTTP ----------
def new_client() -> httpx.Client:
	"""
	建立 HTTP client。Connection: close = 每個請求都開新連線：
	伺服器回 500 後會關掉那條連線，如果沿用舊連線，下一個測試會收到「連線被重設」而不是真正的結果。
	"""
	return httpx.Client(base_url=BASE, timeout=30, headers={"Connection": "close"})


def login(username: str) -> httpx.Client:
	"""用測試帳號登入（密碼 = 帳號 + 123），回傳帶著 session cookie 的 client。"""
	c = new_client()
	r = c.post("/login", data={"username": username, "password": username + "123", "next": "/"})
	assert r.status_code == 303, f"{username} 登入失敗：{r.status_code}"
	return c


@pytest.fixture(scope="session")
def guest():
	return new_client()


@pytest.fixture(scope="session")
def admin():
	return login("admin")


@pytest.fixture(scope="session")
def teacher1():
	return login("teacher1")


@pytest.fixture(scope="session")
def teacher2():
	return login("teacher2")


@pytest.fixture(scope="session")
def student1():
	return login("student1")


@pytest.fixture(scope="session")
def student2():
	return login("student2")


def location(r: httpx.Response) -> str:
	"""302/303 導向的目的地（把 %XX 解碼成中文方便比對）。"""
	return unquote(r.headers.get("location", ""))


# ---------- 借用 / 課程的小工具 ----------
def post_booking(client, room_id, day, start, end, qty=None, purpose=TAG):
	"""送出預約；qty = {item_id: 數量}。"""
	data = {"room_id": str(room_id), "booking_date": str(day),
	        "start_time": start, "end_time": end, "purpose": purpose}
	for item_id, n in (qty or {}).items():
		data[f"qty_{item_id}"] = str(n)
	return client.post("/booking/new", data=data)


def last_booking(db, room_id, day, start):
	"""找剛建立的那張借用單。"""
	return q1(db, """SELECT * FROM bookings WHERE purpose LIKE %s AND room_id = %s
	                 AND booking_date = %s AND start_time = %s ORDER BY id DESC LIMIT 1""",
	          (TAG + "%", room_id, day, start))


def review(admin_client, booking_id, action, comment=""):
	return admin_client.post(f"/booking/admin/{booking_id}/review",
	                         data={"action": action, "comment": comment, "tab": "pending"})


def post_course(client, name, room_id, start_date, weeks=1, t1="09:00", t2="11:00",
                code="E2E", teacher_id=None):
	"""
	新增課程。表單是「星期幾＋開始日期＋結束日期」，每週重複；
	為了讓測試好寫，這裡仍用 weeks（堂數）換算：星期 = 開始日期那天，結束日期 = 開始 + (weeks-1) 週。
	weeks=0 會讓結束日期早於開始日期，用來測試驗證。
	"""
	data = {"course_code": code, "name": name, "room_id": str(room_id),
	        "weekday": str(start_date.weekday()), "start_date": str(start_date),
	        "end_date": str(start_date + timedelta(weeks=weeks - 1)),
	        "start_time": t1, "end_time": t2}
	if teacher_id:
		data["teacher_id"] = str(teacher_id)
	return client.post("/schedule/new", data=data)


class _FormReader(HTMLParser):
	"""讀出頁面上第一個 method=post 表單的欄位值，模擬瀏覽器送出時會帶的資料。"""

	def __init__(self):
		super().__init__()
		self.data: dict[str, str] = {}
		self._in_form = self._done = False
		self._select: str | None = None
		self._first_option: str | None = None

	def handle_starttag(self, tag, attrs):
		a = dict(attrs)
		if self._done:
			return
		if tag == "form" and (a.get("method") or "").lower() == "post":
			self._in_form = True
		elif not self._in_form:
			return
		elif tag == "input" and a.get("name"):
			if a.get("type") in ("checkbox", "radio") and "checked" not in a:
				return
			self.data[a["name"]] = a.get("value") or ""
		elif tag == "select":
			self._select, self._first_option = a.get("name"), None
		elif tag == "option" and self._select:
			value = a.get("value") or ""
			if self._first_option is None:
				self._first_option = value
				self.data.setdefault(self._select, value)   # 沒有 selected 時瀏覽器送第一個
			if "selected" in a:
				self.data[self._select] = value

	def handle_endtag(self, tag):
		if tag == "select":
			self._select = None
		elif tag == "form" and self._in_form:
			self._in_form, self._done = False, True


def edit_course(client, course_id, **changes):
	"""像瀏覽器一樣編輯課程：打開編輯頁、讀出已填好的所有欄位，只改 changes 指定的，再送出。"""
	page = client.get(f"/schedule/{course_id}/edit")
	assert page.status_code == 200, page.status_code
	reader = _FormReader()
	reader.feed(page.text)
	data = {**reader.data, **{k: str(v) for k, v in changes.items()}}
	return client.post(f"/schedule/{course_id}/edit", data=data)


def course_by_name(db, name):
	return q1(db, "SELECT * FROM courses WHERE name = %s ORDER BY id DESC LIMIT 1", (name,))
