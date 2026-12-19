# 模組②：空間／物品預約借用
# 投影片需求：
#   • 事先建置好測試用的空間資料
#   • 登入才能使用：選擇教室以週為單位列出借用狀況；預約（空間、日期、時段、多項物品）
#   • 管理員審核通過或退件，可加註審核意見
#   • 領用／歸還由管理員註記
#   • 可瀏覽借用紀錄
import re
import threading
from datetime import timedelta

from conftest import TAG, last_booking, location, new_client, post_booking, q1, review


class TestSeedAndLogin:
	def test_seed_rooms_exist(self, db):
		assert q1(db, "SELECT count(*) AS n FROM rooms WHERE is_bookable")["n"] >= 1

	def test_login_required(self, guest):
		for url in ("/booking", "/booking/new", "/booking/admin"):
			r = guest.get(url)
			assert r.status_code == 303 and location(r).startswith("/login"), url

	def test_room_select_lists_bookable_rooms(self, student1, db):
		page = student1.get("/booking/new").text
		for r in db.execute("SELECT room_code, is_bookable FROM rooms WHERE room_code NOT LIKE 'E2E-%%'"):
			assert (r["room_code"] in page) == r["is_bookable"], r["room_code"]


class TestWeeklyCalendar:
	"""選擇空間，以週為單位列出當週該教室的借用狀況"""

	def test_week_shows_course_booking_and_pending(self, student1, student2, admin, db, rooms, monday):
		room = rooms["M115"]
		# 準備：同一週裡一堂課、一張已核准、一張待審核
		db.execute("""INSERT INTO courses (course_code, name, teacher_id, created_by)
		              SELECT 'E2E', %s, id, id FROM users WHERE username = 'teacher1'""", (TAG + "週曆課",))
		cid = q1(db, "SELECT id FROM courses WHERE name = %s", (TAG + "週曆課",))["id"]
		db.execute("""INSERT INTO course_sessions (course_id, room_id, session_date, start_time, end_time)
		              VALUES (%s, %s, %s, '08:00', '10:00')""", (cid, room, monday))
		assert post_booking(student2, room, monday + timedelta(1), "10:00", "12:00", purpose=TAG + "核准").status_code == 303
		b = last_booking(db, room, monday + timedelta(1), "10:00")
		assert review(admin, b["id"], "approve").status_code == 303
		assert post_booking(student2, room, monday + timedelta(2), "13:00", "14:00", purpose=TAG + "秘密").status_code == 303

		page = student1.get(f"/booking/new?room_id={room}&week={monday}").text
		assert "上課：" + TAG + "週曆課" in page
		assert "借用：" + TAG + "核准" in page
		assert "審核中" in page and TAG + "秘密" not in page  # 別人的待審核不顯示事由
		# 可切換上／下週
		assert f"week={monday - timedelta(7)}" in page and f"week={monday + timedelta(7)}" in page
		# 下一週不應出現這週的資料
		assert TAG + "核准" not in student1.get(f"/booking/new?room_id={room}&week={monday + timedelta(7)}").text


class TestCreateBooking:
	"""可以預約登記借用教室（空間編號、日期、時間區間、借用物品可多項）"""

	def test_multiple_items(self, student1, db, rooms, items, monday):
		room = rooms["M112"]
		qty = {items["M112 鑰匙"]["id"]: 1, items["投影筆"]["id"]: 2, items["筆電"]["id"]: 1}
		r = post_booking(student1, room, monday, "09:00", "11:00", qty)
		assert r.status_code == 303 and "已送出" in location(r)
		b = last_booking(db, room, monday, "09:00")
		assert b["status"] == "pending"
		got = {r["item_id"]: r["quantity"] for r in db.execute(
			"SELECT item_id, quantity FROM booking_items WHERE booking_id = %s", (b["id"],))}
		assert got == qty

	def test_zero_quantity_means_not_borrowed(self, student1, db, rooms, items, monday):
		room = rooms["M112"]
		assert post_booking(student1, room, monday, "13:00", "14:00", {items["投影筆"]["id"]: "00"}).status_code == 303
		b = last_booking(db, room, monday, "13:00")
		assert q1(db, "SELECT count(*) AS n FROM booking_items WHERE booking_id = %s", (b["id"],))["n"] == 0

	def test_key_selected_by_default(self, student1, db, rooms, items, monday):
		"""新預約預設借 1 把鑰匙；編輯時保留原本的數量，換空間才預設新空間的鑰匙"""
		def qty(page, name):
			tag = re.search(rf'<input[^>]*name="qty_{items[name]["id"]}"[^>]*>', page.text).group()
			return re.search(r'value="([^"]*)"', tag).group(1)
		page = student1.get("/booking/new", params={"room_id": rooms["M112"]})
		assert qty(page, "M112 鑰匙") == "1" and qty(page, "投影筆") == ""

		# 使用者改成不借、但送出失敗：不能又變回 1
		r = post_booking(student1, rooms["M112"], monday, "12:00", "10:00", {items["M112 鑰匙"]["id"]: 0})
		assert r.status_code == 400 and qty(r, "M112 鑰匙") == "0"

		# 沒借鑰匙的單：編輯時維持沒借，換到別的空間才預設那裡的鑰匙
		assert post_booking(student1, rooms["M112"], monday, "15:00", "16:00").status_code == 303
		url = f"/booking/{last_booking(db, rooms['M112'], monday, '15:00')['id']}/edit"
		assert qty(student1.get(url), "M112 鑰匙") == ""
		assert qty(student1.get(url, params={"room_id": rooms["M112"]}), "M112 鑰匙") == ""
		assert qty(student1.get(url, params={"room_id": rooms["M115"]}), "M115 鑰匙") == "1"

	def test_validation(self, student1, db, rooms, items, monday):
		room = rooms["M112"]
		yesterday = q1(db, "SELECT (now() AT TIME ZONE 'Asia/Taipei')::date - 1 AS d")["d"]
		cases = [
			("過去日期", dict(day=yesterday)),
			("時間顛倒", dict(start="12:00", end="10:00")),
			("時間相同", dict(start="10:00", end="10:00")),
			("早於開放時間", dict(start="06:00", end="08:00")),
			("晚於關閉時間", dict(start="21:00", end="23:00")),
			("日期格式錯", dict(day="2026/99/99")),
			("超過物品總數", dict(qty={items["筆電"]["id"]: items["筆電"]["total_quantity"] + 1})),
			("負數", dict(qty={items["投影筆"]["id"]: -1})),
			("小數", dict(qty={items["投影筆"]["id"]: "1.5"})),
			("別間教室的鑰匙", dict(qty={items["M115 鑰匙"]["id"]: 1})),
		]
		for name, c in cases:
			r = post_booking(student1, room, c.get("day", monday), c.get("start", "15:00"),
			                 c.get("end", "16:00"), c.get("qty"))
			assert r.status_code == 400, f"{name} 應該被擋下，卻回 {r.status_code}"
		assert q1(db, "SELECT count(*) AS n FROM bookings WHERE booking_date = %s AND start_time = '15:00'",
		          (monday,))["n"] == 0

	def test_non_bookable_room_rejected(self, student1, rooms, monday):
		assert post_booking(student1, rooms["M439"], monday, "09:00", "10:00").status_code == 400


class TestConflicts:
	def test_approved_booking_blocks_overlap(self, student1, student2, admin, db, rooms, monday):
		room = rooms["M226"]
		post_booking(student1, room, monday, "10:00", "12:00")
		review(admin, last_booking(db, room, monday, "10:00")["id"], "approve")
		assert post_booking(student2, room, monday, "11:00", "13:00").status_code == 409   # 重疊
		assert post_booking(student2, room, monday, "09:00", "10:30").status_code == 409   # 重疊
		assert post_booking(student2, room, monday, "12:00", "13:00").status_code == 303   # 剛好接著，不算衝突
		assert post_booking(student2, room, monday, "08:00", "10:00").status_code == 303   # 剛好接著，不算衝突

	def test_pending_does_not_block(self, student1, student2, rooms, monday):
		room = rooms["M226"]
		assert post_booking(student1, room, monday, "15:00", "16:00").status_code == 303
		assert post_booking(student2, room, monday, "15:00", "16:00").status_code == 303

	def test_item_shortage(self, student1, student2, admin, db, rooms, items, monday):
		laptop = items["筆電"]
		post_booking(student1, rooms["M112"], monday, "09:00", "12:00", {laptop["id"]: laptop["total_quantity"]})
		review(admin, last_booking(db, rooms["M112"], monday, "09:00")["id"], "approve")
		# 另一間教室、同時段，筆電已經全部被借走
		r = post_booking(student2, rooms["M115"], monday, "10:00", "11:00", {laptop["id"]: 1})
		assert r.status_code == 409 and "數量不足" in r.text


class TestReview:
	"""管理員審核通過或退件，可加註審核意見"""

	def test_approve_with_comment(self, student1, admin, db, rooms, users, monday):
		post_booking(student1, rooms["M112"], monday, "09:00", "10:00")
		b = last_booking(db, rooms["M112"], monday, "09:00")
		r = review(admin, b["id"], "approve", "請準時歸還")
		assert r.status_code == 303 and "已核准" in location(r) and "已已" not in location(r)
		b = q1(db, "SELECT * FROM bookings WHERE id = %s", (b["id"],))
		assert b["status"] == "approved" and b["review_comment"] == "請準時歸還"
		assert b["reviewed_by"] == users["admin"] and b["reviewed_at"] is not None

	def test_reject_with_comment(self, student1, admin, db, rooms, monday):
		post_booking(student1, rooms["M112"], monday, "11:00", "12:00")
		b = last_booking(db, rooms["M112"], monday, "11:00")
		r = review(admin, b["id"], "reject", "該時段有活動")
		assert "已退件" in location(r) and "已已" not in location(r)
		b = q1(db, "SELECT * FROM bookings WHERE id = %s", (b["id"],))
		assert b["status"] == "rejected" and b["review_comment"] == "該時段有活動"
		# 申請人在自己的紀錄裡看得到審核意見
		assert "該時段有活動" in student1.get("/booking").text

	def test_cannot_review_twice(self, student1, admin, db, rooms, monday):
		post_booking(student1, rooms["M112"], monday, "13:00", "14:00")
		b = last_booking(db, rooms["M112"], monday, "13:00")
		review(admin, b["id"], "approve")
		r = review(admin, b["id"], "reject")
		assert "不是待審核" in location(r)
		assert q1(db, "SELECT status FROM bookings WHERE id = %s", (b["id"],))["status"] == "approved"

	def test_approve_rechecks_conflict(self, student1, student2, admin, db, rooms, monday):
		"""兩張重疊的待審核單：先核准一張，另一張就不能再核准"""
		post_booking(student1, rooms["M255"], monday, "09:00", "11:00")
		post_booking(student2, rooms["M255"], monday, "10:00", "12:00")
		a = last_booking(db, rooms["M255"], monday, "09:00")
		b = last_booking(db, rooms["M255"], monday, "10:00")
		review(admin, a["id"], "approve")
		r = review(admin, b["id"], "approve")
		assert "時段衝突" in location(r)
		assert q1(db, "SELECT status FROM bookings WHERE id = %s", (b["id"],))["status"] == "pending"

	def test_non_admin_cannot_review(self, student1, db, rooms, monday):
		post_booking(student1, rooms["M112"], monday, "15:00", "16:00")
		b = last_booking(db, rooms["M112"], monday, "15:00")
		assert review(student1, b["id"], "approve").status_code == 403
		assert student1.get("/booking/admin").status_code == 403

	def test_concurrent_approve_only_one_wins(self, student1, student2, admin, db, rooms, monday):
		"""兩個管理員同時核准互相衝突的單，只能有一張成功（重複 5 輪）"""
		for i in range(5):
			start = f"{8 + i * 2:02d}:00"
			end = f"{9 + i * 2:02d}:00"
			post_booking(student1, rooms["M255"], monday + timedelta(3), start, end)
			post_booking(student2, rooms["M255"], monday + timedelta(3), start, end)
			ids = [r["id"] for r in db.execute(
				"""SELECT id FROM bookings WHERE room_id = %s AND booking_date = %s AND start_time = %s
				   AND purpose LIKE %s""", (rooms["M255"], monday + timedelta(3), start, TAG + "%"))]
			assert len(ids) == 2
			second = new_client()
			second.cookies = admin.cookies  # 同一個管理員的第二個視窗
			clients = [admin, second]
			threads = [threading.Thread(target=review, args=(c, bid, "approve")) for c, bid in zip(clients, ids)]
			for t in threads:
				t.start()
			for t in threads:
				t.join()
			n = q1(db, "SELECT count(*) AS n FROM bookings WHERE id = ANY(%s) AND status = 'approved'", (ids,))["n"]
			assert n == 1, f"第 {i + 1} 輪有 {n} 張被核准"


class TestCheckoutReturn:
	"""領用／歸還：由管理員註記借出、確認歸還"""

	def test_full_flow(self, student1, admin, db, rooms, items, users, monday):
		room = rooms["M112"]
		# 用投影筆（5 支）而不用 M112 鑰匙（1 支）：如果資料庫裡有別張「已借出未歸還」的單拿著鑰匙，
		# 借出會被正確擋下，測試就會因為資料而不是程式失敗
		post_booking(student1, room, monday, "18:00", "20:00", {items["投影筆"]["id"]: 1})
		bid = last_booking(db, room, monday, "18:00")["id"]
		# 還沒核准不能借出
		r = admin.post(f"/booking/admin/{bid}/checkout", data={"tab": "approved"})
		assert "無法登記借出" in location(r)
		review(admin, bid, "approve")
		# 借出
		admin.post(f"/booking/admin/{bid}/checkout", data={"tab": "approved"})
		b = q1(db, "SELECT * FROM bookings WHERE id = %s", (bid,))
		assert b["status"] == "checked_out" and b["checked_out_by"] == users["admin"] and b["checked_out_at"]
		# 歸還
		admin.post(f"/booking/admin/{bid}/return", data={"tab": "checked_out"})
		b = q1(db, "SELECT * FROM bookings WHERE id = %s", (bid,))
		assert b["status"] == "returned" and b["returned_by"] == users["admin"] and b["returned_at"]
		# 重複歸還被擋
		r = admin.post(f"/booking/admin/{bid}/return", data={"tab": "checked_out"})
		assert "無法登記歸還" in location(r)

	def test_non_admin_cannot_checkout(self, student1, db, rooms, monday):
		post_booking(student1, rooms["M112"], monday, "20:00", "21:00")
		bid = last_booking(db, rooms["M112"], monday, "20:00")["id"]
		assert student1.post(f"/booking/admin/{bid}/checkout", data={}).status_code == 403
		assert student1.post(f"/booking/admin/{bid}/return", data={}).status_code == 403


class TestRecords:
	"""可瀏覽借用紀錄"""

	def test_my_records_only_mine(self, student1, student2, db, rooms, monday):
		post_booking(student1, rooms["M115"], monday, "09:00", "10:00", purpose=TAG + "甲的單")
		post_booking(student2, rooms["M115"], monday, "11:00", "12:00", purpose=TAG + "乙的單")
		page = student1.get("/booking").text
		assert TAG + "甲的單" in page and TAG + "乙的單" not in page

	def test_admin_sees_all(self, admin, student1, student2, rooms, monday):
		post_booking(student1, rooms["M115"], monday, "13:00", "14:00", purpose=TAG + "丙的單")
		post_booking(student2, rooms["M115"], monday, "15:00", "16:00", purpose=TAG + "丁的單")
		page = admin.get("/booking/admin?tab=all").text
		assert TAG + "丙的單" in page and TAG + "丁的單" in page

	def test_admin_filters(self, admin, student1, student2, db, rooms, monday):
		"""管理頁依日期、空間、申請人篩選；分頁筆數一致，處理完保留條件"""
		day2 = monday + timedelta(1)
		for who, room, day, name in ((student1, "M115", monday, "篩甲"), (student2, "M115", day2, "篩乙"),
		                             (student1, "M112", day2, "篩丙")):
			assert post_booking(who, rooms[room], day, "09:00", "10:00", purpose=TAG + name).status_code == 303

		def found(tab="pending", **params):
			page = admin.get("/booking/admin", params={"tab": tab, **params}).text
			return {n for n in ("篩甲", "篩乙", "篩丙") if TAG + n in page}
		week = {"date_from": str(monday), "date_to": str(day2)}
		assert found(**week) == {"篩甲", "篩乙", "篩丙"}
		assert found(date_from=str(day2), date_to=str(day2)) == {"篩乙", "篩丙"}
		assert found(date_from=str(day2), date_to=str(monday)) == {"篩甲", "篩乙", "篩丙"}   # 起訖填反會對調
		assert found(**week, room="M115") == {"篩甲", "篩乙"}
		assert found(**week, applicant="陳同學") == found(**week, applicant="STUDENT1") == {"篩甲", "篩丙"}
		assert found(**week, room="M112", applicant="student1") == {"篩丙"}
		assert found(**week, applicant="%") == set()                     # % 不是萬用字元
		assert found(**{**week, "date_from": "亂填"}) >= {"篩甲"}                # 格式錯誤當成沒填，不會 500
		page = admin.get("/booking/admin", params={"tab": "pending", **week, "room": "M115"}).text
		assert '待審核<span class="count">2</span>' in page               # 筆數也跟著篩選
		assert "沒有符合篩選條件" in admin.get("/booking/admin", params={**week, "applicant": "查無此人"}).text

		# 每個分頁都有篩選列、條件都有作用，而且切換分頁的連結會帶著條件
		for status in ("pending", "approved", "checked_out"):
			db.execute("UPDATE bookings SET status = %s WHERE purpose LIKE %s", (status, TAG + "篩_"))
			for tab in (status, "all"):
				assert found(tab=tab, **week, room="M115") == {"篩甲", "篩乙"}, tab
				page = admin.get("/booking/admin", params={"tab": tab, **week, "room": "M115"}).text
				assert 'class="booking-filters"' in page and f'name="tab" value="{tab}"' in page
				assert all(f'?tab={k}&amp;date_from={monday}' in page for k in ("pending", "approved", "checked_out", "all")), tab
		db.execute("UPDATE bookings SET status = 'pending' WHERE purpose LIKE %s", (TAG + "篩_",))

		bid = last_booking(db, rooms["M115"], monday, "09:00")["id"]
		r = admin.post(f"/booking/admin/{bid}/review", params={**week, "room": "M115"},
		               data={"action": "reject", "tab": "pending"})
		assert r.status_code == 303 and "room=M115" in location(r) and f"date_from={monday}" in location(r)

	def test_my_filters(self, student1, student2, db, rooms, monday):
		"""我的借用紀錄依日期、空間篩選；只看得到自己的，取消後保留條件"""
		day2 = monday + timedelta(1)
		for who, room, day, name in ((student1, "M115", monday, "我甲"), (student1, "M112", day2, "我乙"),
		                             (student2, "M115", monday + timedelta(2), "我丙")):
			assert post_booking(who, rooms[room], day, "09:00", "10:00", purpose=TAG + name).status_code == 303

		def found(**params):
			page = student1.get("/booking", params=params).text
			return {n for n in ("我甲", "我乙", "我丙") if TAG + n in page}
		week = {"date_from": str(monday), "date_to": str(monday + timedelta(6))}
		assert found() == found(**week) == {"我甲", "我乙"}
		assert found(date_from=str(day2), date_to=str(day2)) == {"我乙"}
		assert found(**week, room="M115") == {"我甲"}
		assert found(**week, applicant="student2") == {"我甲", "我乙"}   # 這頁不看申請人，也看不到別人的
		page = student1.get("/booking", params={**week, "room": "查無此室"}).text
		assert "沒有符合篩選條件" in page and 'name="applicant"' not in page

		bid = last_booking(db, rooms["M115"], monday, "09:00")["id"]
		r = student1.post(f"/booking/{bid}/cancel", params={**week, "room": "M115"})
		assert "已取消" in location(r) and "room=M115" in location(r) and f"date_from={monday}" in location(r)

	def test_cancel_own_pending_only(self, student1, student2, db, rooms, monday):
		post_booking(student1, rooms["M115"], monday, "17:00", "18:00")
		bid = last_booking(db, rooms["M115"], monday, "17:00")["id"]
		r = student2.post(f"/booking/{bid}/cancel")          # 別人的單
		assert "只能取消" in location(r)
		student1.post(f"/booking/{bid}/cancel")
		assert q1(db, "SELECT status FROM bookings WHERE id = %s", (bid,))["status"] == "cancelled"


class TestInventory:
	"""庫存管理頁的數字跟著借出、歸還變動；設備不足時無法預約、核准、借出"""

	@staticmethod
	def row(admin, name):
		"""庫存頁上某物品的 [總數, 借出中, 待領用, 剩餘]。"""
		page = admin.get("/booking/inventory").text
		tr = next(x for x in page.split("<tr>") if f"<strong>{name}</strong>" in x)
		return [int(re.search(r"\d+", c).group()) for c in re.findall(r"<td>(.*?)</td>", tr, re.S)[2:6]]

	def test_admin_only_and_menu(self, admin, teacher1, student1, guest):
		for c in (teacher1, student1):
			assert c.get("/booking/inventory").status_code == 403
			assert "/booking/inventory" not in c.get("/").text
		assert location(guest.get("/booking/inventory")).startswith("/login")
		assert "/booking/inventory" in admin.get("/").text

	def test_stock_flow_and_shortage(self, student1, student2, admin, db, rooms, items, monday):
		laptop = items["筆電"]
		total, out, reserved, left = self.row(admin, "筆電")
		assert total == laptop["total_quantity"] and left == total - out

		# 借走全部 → 核准後是「待領用」，登記借出後剩餘減少
		assert post_booking(student1, rooms["M115"], monday, "09:00", "11:00", {laptop["id"]: left}).status_code == 303
		# 同時段先送出的另一張（待審核不算占用，所以送得出去）
		assert post_booking(student2, rooms["M112"], monday, "10:00", "12:00", {laptop["id"]: 1}).status_code == 303
		first = last_booking(db, rooms["M115"], monday, "09:00")["id"]
		second = last_booking(db, rooms["M112"], monday, "10:00")["id"]
		assert "已核准" in location(review(admin, first, "approve"))
		assert self.row(admin, "筆電") == [total, out, reserved + left, left]

		# 該時段沒有筆電了：不能核准，也不能再預約；不重疊的時段可以
		assert "物品不足" in location(review(admin, second, "approve"))
		r = post_booking(student2, rooms["M226"], monday, "10:00", "12:00", {laptop["id"]: 1})
		assert r.status_code == 409 and "借用物品數量不足" in r.text and "只剩 0 個" in r.text
		assert post_booking(student2, rooms["M226"], monday, "11:00", "12:00", {laptop["id"]: 1}).status_code == 303
		third = last_booking(db, rooms["M226"], monday, "11:00")["id"]
		assert "已核准" in location(review(admin, third, "approve"))

		admin.post(f"/booking/admin/{first}/checkout", data={"tab": "approved"})
		assert self.row(admin, "筆電") == [total, total, reserved + 1, 0]
		assert "已借完" in admin.get("/booking/inventory").text
		assert "目前已全部借出" in student1.get("/booking/new", params={"room_id": rooms["M112"]}).text
		# 東西還沒還回來，下一張單不能登記借出；歸還後就可以
		r = admin.post(f"/booking/admin/{third}/checkout", data={"tab": "approved"})
		assert "無法借出" in location(r)
		admin.post(f"/booking/admin/{first}/return", data={"tab": "checked_out"})
		assert self.row(admin, "筆電") == [total, out, reserved + 1, left]
		assert "已登記借出" in location(admin.post(f"/booking/admin/{third}/checkout", data={"tab": "approved"}))
		admin.post(f"/booking/admin/{third}/return", data={"tab": "checked_out"})
