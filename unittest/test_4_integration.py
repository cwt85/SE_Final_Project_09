# 模組整合
# 基本款：帳號管理整合、登入機制統一；DB 共用；同一個 git repo；每位組員有合理的 commit 紀錄
# 完整款：空間的查詢與借用整合；排課與空間借用整合
import os
import subprocess
from datetime import timedelta

import httpx
from conftest import BASE, TAG, course_by_name, last_booking, location, new_client, post_booking, post_course, q1, review


class TestUnifiedLogin:
	def test_one_login_for_all_modules(self, admin):
		"""同一次登入可以使用三個模組與帳號管理"""
		for url in ("/spaces/admin", "/booking/admin", "/schedule/conflicts", "/admin/users"):
			assert admin.get(url).status_code == 200, url

	def test_pending_account_cannot_login(self):
		c = new_client()
		r = c.post("/login", data={"username": "newbie", "password": "newbie123", "next": "/"})
		assert r.status_code == 401 and "審核" in r.text

	def test_wrong_password(self):
		r = httpx.post(BASE + "/login", data={"username": "admin", "password": "wrong", "next": "/"})
		assert r.status_code == 401

	def test_logout(self):
		c = new_client()
		c.post("/login", data={"username": "student2", "password": "student2123", "next": "/"})
		assert c.get("/booking").status_code == 200
		c.get("/logout")
		assert c.get("/booking").status_code == 303

	def test_account_admin_only(self, student1):
		assert student1.get("/admin/users").status_code == 403

	def test_login_next_is_safe(self):
		"""登入後的 next 不能跳到外部網站（open redirect）"""
		r = httpx.post(BASE + "/login", data={"username": "student2", "password": "student2123",
		                                      "next": "https://evil.example.com"})
		assert r.status_code == 303 and not r.headers["location"].startswith("http")


class TestSharedDBAndRepo:
	def test_modules_use_same_tables(self, db):
		"""三個模組共用同一個資料庫：教室、使用者是同一張表"""
		names = {r["table_name"] for r in db.execute(
			"SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
		assert {"users", "rooms", "bookings", "courses", "course_sessions"} <= names

	def test_each_member_has_commits(self):
		out = subprocess.run(["git", "shortlog", "-sne", "HEAD"], cwd=os.environ["PROJECT_DIR"],
		                     capture_output=True, text=True, encoding="utf-8").stdout
		print("\n" + out)
		authors = [line for line in out.splitlines() if line.strip()]
		assert len(authors) >= 3


class TestQueryBookingIntegration:
	"""空間的查詢與借用整合"""

	def test_detail_has_booking_link(self, guest, rooms):
		assert f"/booking/new?room_id={rooms['M112']}" in guest.get(f"/spaces/{rooms['M112']}").text

	def test_guest_redirected_back_after_login(self, rooms):
		c = new_client()
		r = c.get(f"/booking/new?room_id={rooms['M112']}")
		assert r.status_code == 303 and location(r) == f"/login?next=/booking/new?room_id={rooms['M112']}"
		r = c.post("/login", data={"username": "student1", "password": "student1123",
		                           "next": f"/booking/new?room_id={rooms['M112']}"})
		assert location(r) == f"/booking/new?room_id={rooms['M112']}"
		page = c.get(location(r)).text
		assert "M112" in page and "qty_" in page  # 預約頁已選好這間教室並列出可借物品

	def test_room_closed_by_query_module_hides_from_booking(self, admin, student1, db, rooms):
		"""空間模組把教室設為不開放，借用模組就不能借"""
		assert "M439" not in student1.get("/booking/new").text.split("<select")[1].split("</select>")[0]


class TestScheduleBookingIntegration:
	"""排課與空間借用整合"""

	def test_course_blocks_booking(self, teacher1, student1, db, rooms, monday):
		post_course(teacher1, TAG + "擋借用", rooms["M115"], monday, t1="09:00", t2="12:00")
		r = post_booking(student1, rooms["M115"], monday, "10:00", "11:00")
		assert r.status_code == 409 and "上課" in r.text

	def test_course_blocks_approval(self, teacher1, student1, admin, db, rooms, monday):
		"""借用單送出時沒衝突，之後排了課 → 管理員核准時要擋下"""
		day = monday + timedelta(1)
		post_booking(student1, rooms["M115"], day, "14:00", "15:00")
		bid = last_booking(db, rooms["M115"], day, "14:00")["id"]
		post_course(teacher1, TAG + "後排的課", rooms["M115"], day, t1="14:00", t2="16:00")
		r = review(admin, bid, "approve")
		assert "時段衝突" in location(r)

	def test_booking_warns_course(self, student1, admin, teacher1, db, rooms, monday):
		"""已核准的借用 → 老師排到同時段時會收到衝突警告"""
		day = monday + timedelta(2)
		post_booking(student1, rooms["M115"], day, "09:00", "10:00")
		review(admin, last_booking(db, rooms["M115"], day, "09:00")["id"], "approve")
		r = post_course(teacher1, TAG + "撞借用", rooms["M115"], day, t1="09:30", t2="11:00")
		# 導回課程清單，網址帶 warn=1（有 1 堂衝突），另外還有新增成功的 msg
		assert location(r).startswith("/schedule?") and "warn=1" in location(r)

	def test_schedule_calendar_shows_bookings(self, student1, admin, teacher1, db, rooms, monday):
		day = monday + timedelta(3)
		post_booking(student1, rooms["M115"], day, "16:00", "17:00", purpose=TAG + "週曆疊加")
		bid = last_booking(db, rooms["M115"], day, "16:00")["id"]
		review(admin, bid, "approve")
		events = teacher1.get(f"/schedule/events?room_id={rooms['M115']}&start={monday}T00:00:00").json()
		assert any(e["id"] == f"b{bid}" for e in events)

	def test_booking_calendar_shows_courses(self, teacher1, student1, db, rooms, monday):
		day = monday + timedelta(4)
		post_course(teacher1, TAG + "借用週曆看得到", rooms["M115"], day, t1="13:00", t2="15:00")
		page = student1.get(f"/booking/new?room_id={rooms['M115']}&week={monday}").text
		assert TAG + "借用週曆看得到" in page

	def test_drag_into_booking_reports_conflict(self, admin, student1, teacher1, db, rooms, monday):
		day = monday + timedelta(5)
		post_booking(student1, rooms["M115"], day, "10:00", "11:00")
		review(admin, last_booking(db, rooms["M115"], day, "10:00")["id"], "approve")
		post_course(teacher1, TAG + "拖去撞", rooms["M115"], day, t1="13:00", t2="14:00")
		sid = q1(db, "SELECT id FROM course_sessions WHERE course_id = %s",
		         (course_by_name(db, TAG + "拖去撞")["id"],))["id"]
		r = admin.post(f"/schedule/sessions/{sid}/move", json={"start": f"{day}T10:30:00", "end": f"{day}T11:30:00"})
		# 回應另外帶 ids／before（拖曳前的時段），給週曆的「復原」按鈕使用
		body = r.json()
		assert body["ok"] is True and body["conflict"] >= 1 and body["ids"] == [sid]  # conflict = 衝突的堂數
