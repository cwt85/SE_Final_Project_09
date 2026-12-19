# 模組③：課程排課
# 投影片需求：
#   • 登入才能使用
#   • 老師可登記想要排課的時段（課程、日期、區間、希望的教室）
#     新增／修改／刪除課程；清單列出自己的課程；只能調整自己的課程
#     管理員可以增刪調整所有課程，將課程指派給老師
#   • 可以用週日曆形式檢視所有目前排課的狀態
#   • 管理員可以列出所有老師課程時間衝突的課程清單
#   • 管理員可以透過滑鼠 drag drop 修改課程的日期時間
from datetime import timedelta

from conftest import TAG, course_by_name, edit_course, location, post_course, q1


def sessions(db, course_id):
	return list(db.execute("""SELECT id, room_id, session_date, start_time, end_time FROM course_sessions
	                          WHERE course_id = %s ORDER BY session_date""", (course_id,)))


class TestLogin:
	def test_login_required(self, guest):
		for url in ("/schedule", "/schedule/calendar", "/schedule/new", "/schedule/conflicts"):
			r = guest.get(url)
			assert r.status_code == 303 and location(r).startswith("/login"), url


class TestTeacherCourses:
	def test_create_weekly_sessions(self, teacher1, db, rooms, users, monday):
		"""老師登記排課：課程、日期、區間、希望的教室；重複 3 週"""
		name = TAG + "課程A"
		r = post_course(teacher1, name, rooms["M226"], monday, weeks=3, t1="09:10", t2="12:00")
		assert r.status_code == 303 and location(r).startswith("/schedule")
		c = course_by_name(db, name)
		assert c["teacher_id"] == users["teacher1"]
		s = sessions(db, c["id"])
		assert [x["session_date"] for x in s] == [monday + timedelta(weeks=i) for i in range(3)]
		assert all(x["room_id"] == rooms["M226"] and str(x["start_time"]) == "09:10:00" for x in s)

	def test_list_only_own_courses(self, teacher1, teacher2, db, rooms, monday):
		post_course(teacher1, TAG + "一的課", rooms["M226"], monday, t1="13:00", t2="14:00")
		post_course(teacher2, TAG + "二的課", rooms["M255"], monday, t1="13:00", t2="14:00")
		p1, p2 = teacher1.get("/schedule").text, teacher2.get("/schedule").text
		assert TAG + "一的課" in p1 and TAG + "二的課" not in p1
		assert TAG + "二的課" in p2 and TAG + "一的課" not in p2

	def test_edit_own_course(self, teacher1, db, rooms, monday):
		name = TAG + "要改的課"
		post_course(teacher1, name, rooms["M226"], monday, weeks=2, t1="15:00", t2="16:00")
		c = course_by_name(db, name)
		r = edit_course(teacher1, c["id"], course_code="E2E2", name=name + "改",
		                room_id=rooms["M255"], start_time="16:00", end_time="18:00")
		assert r.status_code == 303
		c2 = q1(db, "SELECT * FROM courses WHERE id = %s", (c["id"],))
		assert c2["name"] == name + "改" and c2["course_code"] == "E2E2"
		assert all(s["room_id"] == rooms["M255"] and str(s["end_time"]) == "18:00:00" for s in sessions(db, c["id"]))

	def test_teacher_cannot_assign_other_teacher(self, teacher1, db, rooms, users, monday):
		name = TAG + "偷指派"
		post_course(teacher1, name, rooms["M226"], monday, t1="19:00", t2="20:00", teacher_id=users["teacher2"])
		assert course_by_name(db, name)["teacher_id"] == users["teacher1"]

	def test_delete_own_course(self, teacher1, db, rooms, monday):
		name = TAG + "要刪的課"
		post_course(teacher1, name, rooms["M226"], monday, weeks=2, t1="07:00", t2="08:00")
		c = course_by_name(db, name)
		assert teacher1.post(f"/schedule/{c['id']}/delete").status_code == 303
		assert course_by_name(db, name) is None and sessions(db, c["id"]) == []

	def test_cannot_touch_others_course(self, teacher1, teacher2, db, rooms, monday):
		"""只能調整自己的課程"""
		name = TAG + "別人的課"
		post_course(teacher1, name, rooms["M226"], monday, t1="20:00", t2="21:00")
		c = course_by_name(db, name)
		assert teacher2.get(f"/schedule/{c['id']}/edit").status_code == 403
		# 送完整、合法的表單（不是缺欄位被 422 擋下），也要因為不是自己的課而 403
		full = {"name": "竄改", "room_id": str(rooms["M226"]), "weekday": str(monday.weekday()),
		        "start_date": str(monday), "end_date": str(monday), "start_time": "20:00", "end_time": "21:00"}
		assert teacher2.post(f"/schedule/{c['id']}/edit", data=full).status_code == 403
		assert teacher2.post(f"/schedule/{c['id']}/delete").status_code == 403
		assert course_by_name(db, name) is not None

	def test_validation(self, teacher1, db, rooms, monday):
		# 時間顛倒、結束日期早於開始日期（weeks=0）
		for t1, t2, weeks in (("11:00", "10:00", 1), ("10:00", "11:00", 0)):
			r = post_course(teacher1, TAG + "錯誤", rooms["M226"], monday, weeks=weeks, t1=t1, t2=t2)
			assert r.status_code != 303, (t1, t2, weeks)
		# 日期範圍內沒有選定的星期（週一～週二之間沒有週五）：不能建立 0 堂的課
		r = teacher1.post("/schedule/new", data={
			"name": TAG + "錯誤", "room_id": str(rooms["M226"]), "weekday": "4",
			"start_date": str(monday), "end_date": str(monday + timedelta(days=1)),
			"start_time": "10:00", "end_time": "11:00"})
		assert r.status_code != 303 and "沒有選定的星期" in r.text
		assert course_by_name(db, TAG + "錯誤") is None

	def test_student_cannot_create(self, student1, rooms, monday):
		assert student1.get("/schedule/new").status_code == 403
		assert post_course(student1, TAG + "學生", rooms["M226"], monday).status_code == 403


class TestAdminCourses:
	"""管理員可以增刪調整所有課程，將課程指派給老師"""

	def test_admin_assigns_teacher(self, admin, teacher2, db, rooms, users, monday):
		name = TAG + "指派給二"
		post_course(admin, name, rooms["M226"], monday, t1="09:00", t2="10:00", teacher_id=users["teacher2"])
		c = course_by_name(db, name)
		assert c["teacher_id"] == users["teacher2"] and c["created_by"] == users["admin"]
		assert name in teacher2.get("/schedule").text  # 老師的清單看得到被指派的課

	def test_admin_reassigns_and_deletes_any(self, admin, teacher1, db, rooms, users, monday):
		name = TAG + "管理員改"
		post_course(teacher1, name, rooms["M226"], monday, t1="10:00", t2="11:00")
		c = course_by_name(db, name)
		assert edit_course(admin, c["id"], teacher_id=users["teacher2"]).status_code == 303
		assert q1(db, "SELECT teacher_id FROM courses WHERE id = %s", (c["id"],))["teacher_id"] == users["teacher2"]
		assert admin.post(f"/schedule/{c['id']}/delete").status_code == 303
		assert course_by_name(db, name) is None

	def test_admin_lists_all(self, admin, teacher1, teacher2, rooms, monday):
		post_course(teacher1, TAG + "全部甲", rooms["M226"], monday, t1="16:00", t2="17:00")
		post_course(teacher2, TAG + "全部乙", rooms["M255"], monday, t1="16:00", t2="17:00")
		page = admin.get("/schedule").text
		assert TAG + "全部甲" in page and TAG + "全部乙" in page


class TestCalendar:
	"""用週日曆形式檢視所有目前排課的狀態"""

	def test_calendar_page(self, teacher1):
		r = teacher1.get("/schedule/calendar")
		assert r.status_code == 200 and "calendar.js" in r.text

	def test_events_include_all_teachers(self, teacher1, teacher2, db, rooms, monday):
		post_course(teacher2, TAG + "週曆二", rooms["M255"], monday, t1="08:00", t2="09:00")
		sid = sessions(db, course_by_name(db, TAG + "週曆二")["id"])[0]["id"]
		events = teacher1.get("/schedule/events").json()
		ev = next(e for e in events if e["id"] == sid)
		assert ev["start"] == f"{monday}T08:00:00" and ev["end"] == f"{monday}T09:00:00"

	def test_only_admin_can_drag(self, admin, teacher1):
		assert 'data-admin="1"' in admin.get("/schedule/calendar").text
		assert 'data-admin="0"' in teacher1.get("/schedule/calendar").text


class TestConflicts:
	"""管理員可以列出時間衝突的課程清單"""

	def test_room_and_teacher_conflicts(self, admin, teacher1, db, rooms, monday):
		day = monday + timedelta(days=4)
		post_course(teacher1, TAG + "衝突甲", rooms["M226"], day, t1="09:00", t2="11:00")
		post_course(admin, TAG + "衝突乙", rooms["M226"], day, t1="10:00", t2="12:00")       # 同教室重疊
		post_course(teacher1, TAG + "衝堂丙", rooms["M255"], day, t1="10:30", t2="11:30")   # 同老師、不同教室
		post_course(admin, TAG + "不衝突", rooms["M226"], day, t1="12:00", t2="13:00")      # 剛好接著
		page = admin.get("/schedule/conflicts").text
		assert TAG + "衝突甲" in page and TAG + "衝突乙" in page and "教室衝突" in page
		assert TAG + "衝堂丙" in page and "老師衝堂" in page
		assert TAG + "不衝突" not in page

	def test_teacher_forbidden(self, teacher1):
		assert teacher1.get("/schedule/conflicts").status_code == 403


class TestDragDrop:
	"""管理員可以透過滑鼠 drag drop 修改課程的日期時間（前端呼叫 /sessions/{id}/move）"""

	def test_admin_move(self, admin, teacher1, db, rooms, monday):
		post_course(teacher1, TAG + "拖曳", rooms["M226"], monday, t1="09:00", t2="10:00")
		sid = sessions(db, course_by_name(db, TAG + "拖曳")["id"])[0]["id"]
		new_day = monday + timedelta(days=2)
		r = admin.post(f"/schedule/sessions/{sid}/move",
		               json={"start": f"{new_day}T14:00:00", "end": f"{new_day}T15:30:00"})
		assert r.status_code == 200 and r.json()["ok"]
		s = q1(db, "SELECT * FROM course_sessions WHERE id = %s", (sid,))
		assert s["session_date"] == new_day and str(s["start_time"]) == "14:00:00" and str(s["end_time"]) == "15:30:00"

	def test_move_validation_and_permission(self, admin, teacher1, teacher2, student1, db, rooms, monday):
		post_course(teacher1, TAG + "拖曳二", rooms["M226"], monday, t1="09:00", t2="10:00")
		sid = sessions(db, course_by_name(db, TAG + "拖曳二")["id"])[0]["id"]
		body = {"start": f"{monday}T10:00:00", "end": f"{monday}T11:00:00"}
		# 老師可以拖曳自己的課，別的老師和學生不行
		assert teacher1.post(f"/schedule/sessions/{sid}/move", json=body).status_code == 200
		for other in (teacher2, student1):
			assert other.post(f"/schedule/sessions/{sid}/move", json=body).status_code == 403
		cross = {"start": f"{monday}T23:00:00", "end": f"{monday + timedelta(1)}T01:00:00"}
		assert admin.post(f"/schedule/sessions/{sid}/move", json=cross).status_code == 400
		assert admin.post("/schedule/sessions/999999/move", json=body).status_code == 404
