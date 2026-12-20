# test_5_regressions.py：check.html 其餘項目＋ git 紀錄中修過的 bug（回歸測試）
# 每個測試的 docstring 寫出對應的 check.html 代號或 commit
import json
import re
import uuid
from datetime import timedelta

import pytest

from conftest import (TAG, course_by_name, edit_course, last_booking, location, new_client,
                      post_booking, post_course, q1, review)


def sessions(db, course_id):
	return db.execute("SELECT * FROM course_sessions WHERE course_id = %s ORDER BY session_date",
	                  (course_id,)).fetchall()


# ---------- 用一個臨時註冊的帳號測帳號流程，測完刪掉，不動種子帳號 ----------
@pytest.fixture
def new_account(db):
	username = "e2e_" + uuid.uuid4().hex[:8]
	password = "pass1234"
	yield {"username": username, "password": password}
	uid = q1(db, "SELECT id FROM users WHERE username = %s", (username,))
	if uid:
		db.execute("DELETE FROM course_enrollments WHERE student_id = %s", (uid["id"],))
		db.execute("DELETE FROM users WHERE id = %s", (uid["id"],))


def my_classes_panel(client, day) -> str:
	"""今日總覽裡「我的課程」那一塊的 HTML（上方的教室看板會列出所有課，不能整頁比對）"""
	html = client.get(f"/?day={day}").text
	start = html.index("<h2>我的課程</h2>")
	return html[start:html.index("</section>", start)]


def try_login(username, password):
	c = new_client()
	r = c.post("/login", data={"username": username, "password": password, "next": "/"})
	return c, r


class TestRegisterApprove:
	def test_register_then_admin_approves(self, admin, db, new_account):
		"""c1 註冊後為待審核、不能登入；c2 管理員通過後可以登入"""
		u, p = new_account["username"], new_account["password"]
		r = new_client().post("/register", data={"username": u, "full_name": "E2E註冊", "email": "",
		                                         "password": p, "password2": p})
		assert r.status_code == 303 and "審核" in location(r)
		row = q1(db, "SELECT id, status, role FROM users WHERE username = %s", (u,))
		assert row["status"] == "pending" and row["role"] == "user"
		_, r = try_login(u, p)
		assert r.status_code != 303                         # 待審核不能登入
		assert admin.post(f"/admin/users/{row['id']}/status", data={"status": "active"}).status_code == 303
		_, r = try_login(u, p)
		assert r.status_code == 303                         # 通過後可以登入


class TestAccountChangesImmediate:
	def test_disable_and_role_change_take_effect_without_relogin(self, admin, db, new_account):
		"""commit c6c4172：停用帳號、改角色，不必重新登入就生效"""
		u, p = new_account["username"], new_account["password"]
		new_client().post("/register", data={"username": u, "full_name": "E2E即時", "password": p, "password2": p})
		uid = q1(db, "SELECT id FROM users WHERE username = %s", (u,))["id"]
		admin.post(f"/admin/users/{uid}/status", data={"status": "active"})
		c, r = try_login(u, p)
		assert r.status_code == 303 and c.get("/booking").status_code == 200

		# 一般使用者不能新增課程 → 改成老師後，同一個登入狀態馬上可以
		assert c.get("/schedule/new").status_code == 403
		admin.post(f"/admin/users/{uid}/role", data={"role": "teacher"})
		assert c.get("/schedule/new").status_code == 200
		admin.post(f"/admin/users/{uid}/role", data={"role": "user"})
		assert c.get("/schedule/new").status_code == 403

		# 停用 → 下一個請求就被當成沒登入
		admin.post(f"/admin/users/{uid}/status", data={"status": "disabled"})
		r = c.get("/booking")
		assert r.status_code in (302, 303) and "/login" in location(r)


class TestDashboard:
	def test_my_classes_teacher_vs_student(self, admin, teacher1, db, rooms, monday, new_account):
		"""今日總覽「我的課程」：學生看到選的課；學生改成老師後，舊的選課紀錄不再出現（commit 946c26f）"""
		name = TAG + "總覽的課"
		post_course(teacher1, name, rooms["M226"], monday, t1="08:00", t2="09:00")
		cid = course_by_name(db, name)["id"]
		u, p = new_account["username"], new_account["password"]
		new_client().post("/register", data={"username": u, "full_name": "E2E選課", "password": p, "password2": p})
		uid = q1(db, "SELECT id FROM users WHERE username = %s", (u,))["id"]
		admin.post(f"/admin/users/{uid}/status", data={"status": "active"})
		c, _ = try_login(u, p)

		assert c.post("/schedule/enroll", data={"course_ids": str(cid)}).status_code == 303
		assert name in my_classes_panel(c, monday)              # 學生（role = user）看得到選的課
		assert name in my_classes_panel(teacher1, monday)       # 老師看得到自己教的課

		admin.post(f"/admin/users/{uid}/role", data={"role": "teacher"})
		assert name not in my_classes_panel(c, monday)          # 改成老師：別人的課不再出現
		assert name not in c.get("/schedule").text              # 和 /schedule 的規則一致

	def test_my_open_bookings_only_mine(self, student1, student2, db, rooms, monday):
		"""今日總覽「進行中的借用」只列自己的"""
		purpose = TAG + "總覽借用"
		post_booking(student1, rooms["M112"], monday, "08:00", "09:00", purpose=purpose)
		assert purpose in student1.get("/").text
		assert purpose not in student2.get("/").text


class TestEventCard:
	"""滑過時段的浮框：總覽、排課週曆、預約頁週曆都有，依身分決定送到瀏覽器的資料"""

	def test_details_by_role_on_every_calendar(self, admin, teacher1, student1, student2, guest, db, rooms, monday):
		course, purpose, waiting = TAG + "浮框的課", TAG + "浮框借用", TAG + "浮框待審"
		room = rooms["M112"]
		post_course(teacher1, course, room, monday, t1="08:00", t2="09:00", code="E2E-C1")
		post_booking(student1, room, monday, "10:00", "11:00", purpose=purpose)
		review(admin, last_booking(db, room, monday, "10:00")["id"], "approve")
		post_booking(student1, room, monday, "13:00", "14:00", purpose=waiting)   # 待審核：只有預約頁會畫
		teacher, borrower = (q1(db, "SELECT full_name FROM users WHERE username = %s", (u,))["full_name"]
		                     for u in ("teacher1", "student1"))
		photo = q1(db, "SELECT photo_url FROM rooms WHERE id = %s", (room,))["photo_url"] or ""

		home, booking = f"/?day={monday}", f"/booking/new?room_id={room}&week={monday}"
		events = f"/schedule/events?room_id={room}&start={monday}"

		def cards(client, url):
			"""頁面上的浮框資料 {開始時間: card}"""
			r = client.get(url)
			assert r.status_code == 200
			found = ([e["extendedProps"]["card"] for e in r.json() if e["start"].startswith(str(monday))]
			         if url == events else [json.loads(c) for c in re.findall(r"data-card='([^']*)'", r.text)])
			assert found and all(c["photo"] == photo and c["room"].startswith("M112") for c in found)
			return {c["time"][:5]: c for c in found}

		for url in (home, booking, events):
			for client in (admin, teacher1):                        # 課程：登入後看得到課名與老師
				c = cards(client, url)["08:00"]
				assert (c["title"], c["who"], c["extra"]) == (course, f"授課老師：{teacher}", "E2E-C1")
			for client in (admin, student1, student2, teacher1):    # 借用：借用人只有管理員和本人看得到
				b = cards(client, url)["10:00"]
				assert b["title"] == purpose and b["extra"] == "待領用"
				assert b["who"] == (f"借用人：{borrower}" if client in (admin, student1) else "")

		# 審核中：事由和申請人只有本人看得到
		assert cards(student1, booking)["13:00"]["title"] == waiting
		other = cards(student2, booking)["13:00"]
		assert other["kind"] == "pending" and other["title"] == other["who"] == ""

		# 沒登入只能看總覽，而且整頁原始碼都不能有這些資料（JSON 裡的中文是 \\uXXXX，兩種寫法都要檢查）
		assert set(cards(guest, home)) == {"08:00", "10:00"}
		page = guest.get(home).text
		for secret in (course, purpose, waiting, teacher, borrower, "E2E-C1", "待領用"):
			assert secret not in page and json.dumps(secret)[1:-1] not in page


class TestBookingEditReapply:
	def test_edit_pending_and_reapply_rejected(self, admin, student1, student2, db, rooms, items, monday):
		"""commit cfae968：待審核單可以編輯；被退件的可以修改後重新申請（舊單保留）"""
		day = monday + timedelta(days=6)   # 週日，不會有課
		post_booking(student1, rooms["M112"], day, "10:00", "11:00")
		b = last_booking(db, rooms["M112"], day, "10:00")
		assert f"/booking/{b['id']}/edit" in student1.get("/booking").text

		pen = items["投影筆"]["id"]
		r = student1.post(f"/booking/{b['id']}/edit", data={
			"room_id": str(rooms["M113"]), "booking_date": str(day), "start_time": "13:00", "end_time": "14:00",
			"purpose": TAG, f"qty_{pen}": "2"})
		assert r.status_code == 303 and "msg=" in r.headers["location"]
		b2 = q1(db, "SELECT * FROM bookings WHERE id = %s", (b["id"],))
		assert b2["room_id"] == rooms["M113"] and str(b2["start_time"]) == "13:00:00" and b2["status"] == "pending"
		assert q1(db, "SELECT quantity FROM booking_items WHERE booking_id = %s AND item_id = %s", (b["id"], pen))["quantity"] == 2

		# 別人不能編輯
		r = student2.post(f"/booking/{b['id']}/edit", data={"room_id": str(rooms["M113"]), "booking_date": str(day),
		                                                     "start_time": "15:00", "end_time": "16:00", "purpose": TAG})
		assert "error=" in r.headers["location"]

		# 退件後：不能編輯，但可以重新申請
		review(admin, b["id"], "reject", "E2E退件")
		assert "error=" in student1.get(f"/booking/{b['id']}/edit").headers["location"]
		page = student1.get(f"/booking/new?from={b['id']}")
		assert page.status_code == 200 and 'value="13:00"' in page.text and "重新送出申請" in page.text
		r = student1.post("/booking/new", data={"room_id": str(rooms["M113"]), "booking_date": str(day),
		                                        "start_time": "13:00", "end_time": "14:00", "purpose": TAG, "from": str(b["id"])})
		assert r.status_code == 303
		assert q1(db, "SELECT status, review_comment FROM bookings WHERE id = %s", (b["id"],)) == \
		       {"status": "rejected", "review_comment": "E2E退件"}
		new = last_booking(db, rooms["M113"], day, "13:00")
		assert new["id"] != b["id"] and new["status"] == "pending"


class TestCourseClashReminder:
	def test_course_moved_into_approved_booking_is_flagged(self, admin, student1, teacher1, db, rooms, monday):
		"""commit 59daab2：借用核准後，課程才移到同一時段 → 借用人和管理員都看到提醒"""
		day = monday + timedelta(days=3)
		post_booking(student1, rooms["M115"], day, "10:00", "11:00")
		b = last_booking(db, rooms["M115"], day, "10:00")
		review(admin, b["id"], "approve")
		post_course(teacher1, TAG + "後來移過來", rooms["M115"], day, t1="14:00", t2="15:00")
		sid = sessions(db, course_by_name(db, TAG + "後來移過來")["id"])[0]["id"]
		admin.post(f"/schedule/sessions/{sid}/move", json={"start": f"{day}T10:00:00", "end": f"{day}T11:00:00"})
		assert "這個時段後來排了課" in student1.get("/booking").text
		assert "和課程衝突" in admin.get("/booking/admin?tab=approved").text


class TestDragWholeSemester:
	def test_drag_moves_every_week_and_undo_restores(self, admin, teacher1, db, rooms, monday):
		"""k5／commit c41c290、1089ddd：拖一堂整學期一起改、編輯頁顯示新時段、可以復原"""
		name = TAG + "整學期拖曳"
		post_course(teacher1, name, rooms["M226"], monday, weeks=3, t1="09:00", t2="10:00")
		cid = course_by_name(db, name)["id"]
		before = sessions(db, cid)
		wed = monday + timedelta(days=2)
		r = admin.post(f"/schedule/sessions/{before[0]['id']}/move",
		               json={"start": f"{wed}T14:00:00", "end": f"{wed}T15:30:00"})
		body = r.json()
		after = sessions(db, cid)
		assert len(body["ids"]) == 3
		assert [s["session_date"] for s in after] == [wed + timedelta(weeks=i) for i in range(3)]  # 每堂留在自己那週
		assert all(str(s["start_time"]) == "14:00:00" and str(s["end_time"]) == "15:30:00" for s in after)

		# 老師的編輯頁顯示新的固定時段（週三 14:00）
		page = teacher1.get(f"/schedule/{cid}/edit").text
		assert 'value="14:00' in page and 'value="2" selected' in page

		# 復原：把 before 送回 /sessions/save
		r = admin.post("/schedule/sessions/save", json={"changes": body["before"]})
		assert r.status_code == 200 and r.json()["saved"] == 3
		assert [(s["session_date"], str(s["start_time"])) for s in sessions(db, cid)] == \
		       [(s["session_date"], str(s["start_time"])) for s in before]

	def test_edit_name_after_drag_keeps_dragged_time(self, admin, teacher1, db, rooms, monday):
		"""commit 1089ddd：編輯頁開著時管理員拖曳了，只改課名儲存不會把時段蓋回舊的"""
		name = TAG + "開著編輯頁"
		post_course(teacher1, name, rooms["M226"], monday, weeks=2, t1="09:00", t2="10:00")
		cid = course_by_name(db, name)["id"]
		page = teacher1.get(f"/schedule/{cid}/edit")              # 老師先打開編輯頁（記住舊時段）
		sid = sessions(db, cid)[0]["id"]
		admin.post(f"/schedule/sessions/{sid}/move", json={"start": f"{monday}T16:00:00", "end": f"{monday}T17:00:00"})
		# 用「打開頁面當時」的表單內容，只改課名送出
		from conftest import _FormReader
		reader = _FormReader()
		reader.feed(page.text)
		r = teacher1.post(f"/schedule/{cid}/edit", data={**reader.data, "name": name + "改"})
		assert r.status_code == 303 and "沒有變動" in location(r)
		assert all(str(s["start_time"]) == "16:00:00" for s in sessions(db, cid))


class TestEnrollClash:
	def test_enroll_page_and_list_warn_clash(self, teacher1, teacher2, db, rooms, monday, new_account, admin):
		"""commit 1089ddd：選課頁顯示上課時間與撞課，課程清單提醒撞時間"""
		post_course(teacher1, TAG + "撞課甲", rooms["M226"], monday, t1="10:00", t2="12:00")
		post_course(teacher2, TAG + "撞課乙", rooms["M255"], monday, t1="11:00", t2="13:00")
		a, b = course_by_name(db, TAG + "撞課甲")["id"], course_by_name(db, TAG + "撞課乙")["id"]
		u, p = new_account["username"], new_account["password"]
		new_client().post("/register", data={"username": u, "full_name": "E2E撞課", "password": p, "password2": p})
		uid = q1(db, "SELECT id FROM users WHERE username = %s", (u,))["id"]
		admin.post(f"/admin/users/{uid}/status", data={"status": "active"})
		c, _ = try_login(u, p)
		c.post("/schedule/enroll", data={"course_ids": str(a)})
		page = c.get("/schedule/enroll").text
		assert "撞時間" in page and TAG + "撞課甲" in page
		c.post("/schedule/enroll", data={"course_ids": str(b)})
		assert "你選的課有時間衝突" in c.get("/schedule").text


class TestRoomRenameSync:
	def test_renamed_room_shows_in_booking_and_schedule(self, admin, teacher1, db):
		"""x3：修改教室資料後，借用和排課頁面同步更新"""
		base = {"room_code": "E2E-SYNC1", "name": "E2E同步前", "room_type": "classroom", "capacity": "30",
		        "is_bookable": "true", "equipment": "", "description": "", "panorama_url": "",
		        "floor_plan_id": "", "map_x": "", "map_y": ""}
		assert admin.post("/spaces/admin/new", data=base).status_code == 303
		rid = q1(db, "SELECT id FROM rooms WHERE room_code = 'E2E-SYNC1'")["id"]
		r = admin.post(f"/spaces/admin/{rid}/edit", data=dict(base, room_code="E2E-SYNC2", name="E2E同步後"))
		assert r.status_code == 303
		booking_page = teacher1.get(f"/booking/new?room_id={rid}").text
		assert "E2E-SYNC2" in booking_page and "E2E同步後" in booking_page and "E2E同步前" not in booking_page
		assert "E2E-SYNC2" in teacher1.get("/schedule/calendar").text
		assert "E2E-SYNC2" in teacher1.get("/spaces").text


class TestDemotedTeacherKeepsCourse:
	def test_admin_edits_name_only(self, admin, db, rooms, monday, new_account):
		"""授課老師被改成一般使用者後，管理員只改課名，不能把課默默換給別的老師"""
		u, p = new_account["username"], new_account["password"]
		new_client().post("/register", data={"username": u, "full_name": "E2E前老師", "password": p, "password2": p})
		uid = q1(db, "SELECT id FROM users WHERE username = %s", (u,))["id"]
		name = TAG + "前老師的課"
		try:
			post_course(admin, name, rooms["M226"], monday, teacher_id=uid)
			cid = course_by_name(db, name)["id"]
			assert "目前不是老師" in admin.get(f"/schedule/{cid}/edit").text
			assert edit_course(admin, cid, name=name + "改").status_code == 303
			c = q1(db, "SELECT name, teacher_id FROM courses WHERE id = %s", (cid,))
			assert c == {"name": name + "改", "teacher_id": uid}
			# 新增課程時，選單只列老師
			assert "E2E前老師" not in admin.get("/schedule/new").text
		finally:   # 課程要先刪，new_account 才刪得掉這個帳號（外鍵）
			db.execute("DELETE FROM courses WHERE teacher_id = %s", (uid,))


class TestTooLongInput:
	"""超過資料表欄位長度：回到表單顯示錯誤，而不是 500；剛好等於上限則可以存"""

	def test_course(self, teacher1, db, rooms, monday):
		long_name = (TAG + "長" * 100)[:100]
		for code, name, text in (("C" * 21, TAG + "課號太長", "課號不能超過"), ("C1", long_name + "長", "課名不能超過")):
			r = post_course(teacher1, name, rooms["M226"], monday, code=code)
			assert r.status_code == 200 and text in r.text
		assert post_course(teacher1, long_name, rooms["M226"], monday, code="C" * 20).status_code == 303
		cid = course_by_name(db, long_name)["id"]
		r = edit_course(teacher1, cid, name=long_name + "長")
		assert r.status_code == 200 and "課名不能超過" in r.text

	def test_room(self, admin, db):
		ok = {"room_code": ("E2E-" + "R" * 20)[:20], "name": "名" * 100, "room_type": "classroom"}
		for bad, text in (({"room_code": ok["room_code"] + "R"}, "空間編號不能超過"), ({"name": "名" * 101}, "空間名稱不能超過")):
			r = admin.post("/spaces/admin/new", data={**ok, **bad})
			assert r.status_code == 400 and text in r.text
		assert admin.post("/spaces/admin/new", data=ok).status_code == 303
		rid = q1(db, "SELECT id FROM rooms WHERE room_code = %s", (ok["room_code"],))["id"]
		r = admin.post(f"/spaces/admin/{rid}/edit", data={**ok, "name": "名" * 101})
		assert r.status_code == 400 and "空間名稱不能超過" in r.text

	def test_register(self, db, new_account):
		u = new_account["username"]
		ok = {"username": u, "full_name": "E2E長度", "email": "", "password": "密" * 24, "password2": "密" * 24}
		for bad, text in (({"username": "e2e_" + "a" * 47}, "不能超過 50"), ({"full_name": "名" * 51}, "不能超過 50"),
		                  ({"email": "a" * 95 + "@b.com"}, "不能超過 100"),
		                  ({"password": "密" * 25, "password2": "密" * 25}, "密碼太長")):
			r = new_client().post("/register", data={**ok, **bad})
			assert r.status_code == 400 and text in r.text
		assert new_client().post("/register", data=ok).status_code == 303   # 剛好 72 bytes 可以註冊


class TestRoomKey:
	"""新增的教室也要能借鑰匙（領用教室鑰匙是借用模組的需求）"""

	@staticmethod
	def keys(db, room_id):
		return [r["name"] for r in db.execute(
			"SELECT name FROM items WHERE room_id = %s AND category = 'key'", (room_id,)).fetchall()]

	def test_new_room_key_can_be_borrowed(self, admin, student1, db, monday):
		data = {"room_code": "E2E-KEY1", "name": "E2E鑰匙", "room_type": "classroom", "is_bookable": "true"}
		assert admin.post("/spaces/admin/new", data=data).status_code == 303
		rid = q1(db, "SELECT id FROM rooms WHERE room_code = 'E2E-KEY1'")["id"]
		assert self.keys(db, rid) == ["E2E-KEY1 鑰匙"]

		# 改編號：鑰匙名稱跟著改，而且不會多一把
		data["room_code"] = "E2E-KEY2"
		assert admin.post(f"/spaces/admin/{rid}/edit", data=data).status_code == 303
		assert self.keys(db, rid) == ["E2E-KEY2 鑰匙"]
		assert "E2E-KEY2 鑰匙" in student1.get(f"/booking/new?room_id={rid}").text

		# 真的借得到：申請 → 核准 → 領用
		key = q1(db, "SELECT id FROM items WHERE room_id = %s", (rid,))["id"]
		r = student1.post("/booking/new", data={"room_id": str(rid), "booking_date": str(monday), "start_time": "09:00",
		                                        "end_time": "10:00", "purpose": TAG, f"qty_{key}": "1"})
		assert r.status_code == 303
		b = last_booking(db, rid, monday, "09:00")
		review(admin, b["id"], "approve")
		assert admin.post(f"/booking/admin/{b['id']}/checkout", data={"tab": "approved"}).status_code == 303
		assert q1(db, "SELECT status FROM bookings WHERE id = %s", (b["id"],))["status"] == "checked_out"

	def test_key_added_when_room_opens_and_removed_with_room(self, admin, db):
		data = {"room_code": "E2E-KEY3", "name": "E2E不開放", "room_type": "other"}
		admin.post("/spaces/admin/new", data=data)
		rid = q1(db, "SELECT id FROM rooms WHERE room_code = 'E2E-KEY3'")["id"]
		assert self.keys(db, rid) == []                            # 不開放借用：不需要鑰匙
		for _ in range(2):                                         # 存兩次也只有一把
			admin.post(f"/spaces/admin/{rid}/edit", data={**data, "is_bookable": "true"})
		assert self.keys(db, rid) == ["E2E-KEY3 鑰匙"]
		admin.post(f"/spaces/admin/{rid}/delete")
		assert q1(db, "SELECT id FROM rooms WHERE id = %s", (rid,)) is None and self.keys(db, rid) == []

	def test_edit_unknown_room_404(self, admin):
		r = admin.post("/spaces/admin/99999999/edit", data={"room_code": "E2E-X", "name": "x", "is_bookable": "true"})
		assert r.status_code == 404


class TestClassHours:
	def test_create_edit_drag_outside_hours_rejected(self, admin, teacher1, db, rooms, monday):
		"""課程只能排在 07:00～21:00（以前凌晨的課存得進去，週曆卻看不到）"""
		name = TAG + "排課時間"
		r = post_course(teacher1, name, rooms["M226"], monday, t1="03:00", t2="05:00")
		assert r.status_code == 200 and "上課時間必須在 07:00～21:00" in r.text and course_by_name(db, name) is None

		assert post_course(teacher1, name, rooms["M226"], monday, weeks=2, t1="07:00", t2="21:00").status_code == 303
		cid = course_by_name(db, name)["id"]
		before = sessions(db, cid)
		r = edit_course(teacher1, cid, start_time="06:00")
		assert r.status_code == 200 and "上課時間必須在 07:00～21:00" in r.text

		sid = before[0]["id"]
		for t1, t2 in (("06:30", "08:00"), ("20:00", "21:30")):
			change = {"start": f"{monday}T{t1}:00", "end": f"{monday}T{t2}:00"}
			assert admin.post(f"/schedule/sessions/{sid}/move", json=change).status_code == 400
			assert admin.post("/schedule/sessions/save", json={"changes": [{"id": sid, **change}]}).status_code == 400
		# 「只改這一堂」也要檢查；輸入的時間留在表單上，方便修改
		one = {"session_id": sid, "room_id": rooms["M226"], "session_date": str(monday)}
		for t1, t2 in (("06:59", "08:00"), ("20:00", "21:01")):
			r = teacher1.post(f"/schedule/{cid}/edit", data={**one, "start_time": t1, "end_time": t2})
			assert r.status_code == 200 and "上課時間必須在 07:00～21:00" in r.text and f'value="{t1}"' in r.text
		assert sessions(db, cid) == before   # 全部被擋下，時段沒有變
		r = teacher1.post(f"/schedule/{cid}/edit", data={**one, "start_time": "07:00", "end_time": "08:00"})
		assert r.status_code == 303          # 範圍內可以儲存

	def test_form_lets_user_pick_any_time(self, teacher1):
		"""時間欄位不設 min／max：任何時間都能選，按下送出才由後端檢查"""
		for tag in re.findall(r'<input type="time"[^>]*>', teacher1.get("/schedule/new").text):
			assert "min=" not in tag and "max=" not in tag


class TestPageTitle:
	def test_every_page_has_same_title(self, guest, admin, teacher1, student1, rooms):
		"""瀏覽器分頁的標題固定為「管院空間系統」（包含錯誤頁）"""
		room = rooms["M112"]
		pages = {
			guest: ["/", "/login", "/register", "/spaces", f"/spaces/{room}", "/no-such-page"],
			admin: ["/admin/users", "/spaces/admin", "/spaces/admin/new", f"/spaces/admin/{room}/edit",
			        "/booking/admin", "/schedule", "/schedule/calendar", "/schedule/conflicts"],
			teacher1: ["/schedule/new"],
			student1: ["/booking", f"/booking/new?room_id={room}", "/schedule/enroll"],
		}
		for client, urls in pages.items():
			for url in urls:
				assert "<title>管院空間系統</title>" in client.get(url).text, url


class TestToast:
	"""提示訊息統一由 base.html 輸出成 data-toast，再由 app.js 用 toast 顯示"""

	@staticmethod
	def toasts(r):
		return re.findall(r'<div hidden data-toast="(\w+)"[^>]*>(.*?)</div>', r.text, re.S)

	def test_redirect_messages(self, guest, admin, student1):
		for client, url in ((guest, "/login"), (admin, "/admin/users"), (admin, "/spaces/admin"),
		                    (admin, "/booking/admin"), (student1, "/booking"), (admin, "/schedule")):
			r = client.get(url, params={"msg": "測試<b>"})
			assert ("ok", "測試&lt;b&gt;") in self.toasts(r), url   # 有跳脫，不會變成 HTML
			assert 'class="alert' not in r.text, url                # 沒有留下舊的橫幅
		for client, url in ((admin, "/spaces/admin"), (admin, "/booking/admin"), (student1, "/booking"),
		                    (student1, "/schedule/enroll")):
			assert ("error", "測試") in self.toasts(client.get(url, params={"error": "測試"})), url

	def test_form_errors_and_conflict_warning(self, guest, admin, teacher1, rooms, monday):
		r = guest.post("/login", data={"username": "admin", "password": "wrong", "next": "/"})
		assert [k for k, _ in self.toasts(r)] == ["error"]
		r = post_course(teacher1, TAG + "toast", rooms["M226"], monday, t1="03:00", t2="05:00")
		assert [k for k, _ in self.toasts(r)] == ["error"]
		assert ("warn", "有 3 堂課和其他課程或借用衝突") in self.toasts(admin.get("/schedule?warn=3"))

	def test_no_message_no_toast(self, admin):
		for url in ("/", "/booking/new", "/schedule", "/schedule/calendar", "/spaces/admin/new"):
			assert self.toasts(admin.get(url)) == [], url
