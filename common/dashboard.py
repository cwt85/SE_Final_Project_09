# common/dashboard.py
# 「今日總覽」（首頁）的查詢：某一天所有教室的使用狀況、管理員待辦數量、我的行程。
# 教室占用一樣讀 room_occupancy VIEW，所以和借用、排課模組看到的資料一定一致。
from datetime import date, time

from common.auth import ROLE_USER  # 一般使用者就是學生（資料庫的 role 是 user，沒有 student）
from common.occupancy import OCCUPANCY_DETAIL_SQL, event_card

# 看板畫的時間範圍（和借用的開放時間相同）
START_HOUR, END_HOUR = 7, 22
_SPAN = (END_HOUR - START_HOUR) * 60  # 看板總長度（分鐘）


def percent(t: time) -> float:
	"""時間 → 在看板上的水平位置（0～100%），超出範圍就貼齊邊界。"""
	m = (t.hour - START_HOUR) * 60 + t.minute
	return round(min(max(m, 0), _SPAN) / _SPAN * 100, 3)


def place_events(events: list[dict]) -> int:
	"""
	決定每個時段要畫在第幾層，並標出重疊（衝突）的時段；回傳需要幾層。
	events 要先依開始時間排序。做法：放進第一個「前一個時段已經結束」的層，
	都還沒結束就往下開新的一層，這樣重疊的時段會上下錯開，不會互相蓋住。
	"""
	lane_ends: list[time] = []  # 每一層最後一個時段的結束時間
	for ev in events:
		# 找第一個空得出來的層；沒有就用下一個新的層號
		lane = next((i for i, end in enumerate(lane_ends) if end <= ev["start_time"]), len(lane_ends))
		lane_ends[lane:lane + 1] = [ev["end_time"]]  # 覆蓋這一層的結束時間；新的層則是加在最後
		ev["lane"] = lane
		ev["left"] = percent(ev["start_time"])
		ev["width"] = round(percent(ev["end_time"]) - ev["left"], 3)
		ev["conflict"] = any(
			o is not ev and o["start_time"] < ev["end_time"] and ev["start_time"] < o["end_time"]
			for o in events
		)
	return max(len(lane_ends), 1)


async def db_now(db) -> tuple[date, time]:
	"""向資料庫問台灣現在的日期與時間（不用伺服器時鐘，避免時區不同）。"""
	cur = await db.execute("SELECT now() AT TIME ZONE 'Asia/Taipei' AS now_tw")
	now = (await cur.fetchone())["now_tw"]
	return now.date(), now.time()


async def day_board(db, day: date, user: dict | None) -> list[dict]:
	"""每間教室一列，附上當天的所有時段；user 決定浮框（card）裡有哪些資料。"""
	cur = await db.execute(
		"""SELECT r.id, r.room_code, r.name, r.capacity, r.photo_url, f.floor
		   FROM rooms r
		   LEFT JOIN floor_plans f ON f.id = r.floor_plan_id   -- 樓層篩選用；還沒指派樓層的教室也要列出
		   WHERE r.is_bookable   -- 不開放借用的空間（例如辦公室），當天有排課才列出
		      OR EXISTS (SELECT 1 FROM room_occupancy o WHERE o.room_id = r.id AND o.occupy_date = %s)
		   ORDER BY r.room_code""",
		(day,),
	)
	rooms = await cur.fetchall()
	cur = await db.execute(
		OCCUPANCY_DETAIL_SQL + " WHERE o.occupy_date = %s ORDER BY o.start_time, o.end_time",
		(day,),
	)
	by_room: dict[int, list[dict]] = {}
	for row in await cur.fetchall():
		by_room.setdefault(row["room_id"], []).append(row)
	for room in rooms:
		room["events"] = by_room.get(room["id"], [])
		room["lanes"] = place_events(room["events"])
		for ev in room["events"]:
			ev["card"] = {**event_card(ev, room, user), "conflict": ev["conflict"]}
	return rooms


async def admin_queue(db, today: date, now_time: time) -> dict:
	"""管理員的待辦數量。衝突的條件和「衝突清單」頁相同，點進去數字才會一致。"""
	cur = await db.execute(
		"""SELECT
		     (SELECT count(*) FROM users    WHERE status = 'pending')     AS users_pending,
		     (SELECT count(*) FROM bookings WHERE status = 'pending')     AS to_review,
		     (SELECT count(*) FROM bookings WHERE status = 'approved')    AS to_checkout,
		     (SELECT count(*) FROM bookings WHERE status = 'checked_out') AS to_return,
		     (SELECT count(*) FROM bookings WHERE status = 'checked_out'
		        AND (booking_date, end_time) <= (%(today)s::date, %(now)s::time)) AS overdue,
		     (SELECT count(*)
		        FROM course_sessions a
		        JOIN course_sessions b ON a.id < b.id AND a.session_date = b.session_date
		         AND a.start_time < b.end_time AND b.start_time < a.end_time
		        JOIN courses ca ON ca.id = a.course_id
		        JOIN courses cb ON cb.id = b.course_id
		       WHERE a.room_id = b.room_id OR ca.teacher_id = cb.teacher_id)
		     -- 加上「課程和已核准借用」的衝突；過去的已經無法處理，不算
		     + (SELECT count(*)
		          FROM course_sessions s
		          JOIN bookings b ON b.room_id = s.room_id AND b.booking_date = s.session_date
		           AND b.start_time < s.end_time AND s.start_time < b.end_time
		         WHERE b.status IN ('approved', 'checked_out')
		           AND b.booking_date >= %(today)s::date) AS conflict_count""",
		{"today": today, "now": now_time},
	)
	return await cur.fetchone()


async def my_classes(db, user: dict, day: date) -> list[dict]:
	"""我當天的課：老師是自己教的，學生是自己選的。"""
	# 只有學生才看選課紀錄，和排課模組「我的課程」（/schedule）的規則一致。
	# 學生被改成老師後，舊的選課紀錄還留在資料庫裡；不看身分的話，
	# 老師的「我的課程」會出現別的老師的課。
	enrolled = ""
	if user["role"] == ROLE_USER:
		# 選課表由排課模組在第一次使用時才建立，還沒有這張表就先不查，避免出錯
		cur = await db.execute("SELECT to_regclass('course_enrollments') IS NOT NULL AS ready")
		if (await cur.fetchone())["ready"]:
			enrolled = "OR c.id IN (SELECT course_id FROM course_enrollments WHERE student_id = %(uid)s)"
	cur = await db.execute(
		# enrolled 只會是上面寫死的字串，不含使用者輸入，所以可以用 f-string
		f"""SELECT c.course_code, c.name, r.id AS room_id, r.room_code, s.start_time, s.end_time
		    FROM course_sessions s
		    JOIN courses c ON c.id = s.course_id
		    JOIN rooms r ON r.id = s.room_id
		    WHERE s.session_date = %(day)s AND (c.teacher_id = %(uid)s {enrolled})
		    ORDER BY s.start_time""",
		{"day": day, "uid": user["id"]},
	)
	return await cur.fetchall()


async def my_open_bookings(db, user: dict, today: date) -> list[dict]:
	"""我還沒結束的借用：今天以後的申請，加上還沒歸還的。"""
	cur = await db.execute(
		"""SELECT b.booking_date, b.start_time, b.end_time, b.purpose, b.status, r.room_code
		   FROM bookings b JOIN rooms r ON r.id = b.room_id
		   WHERE b.user_id = %s
		     AND (b.status = 'checked_out' OR (b.status IN ('pending', 'approved') AND b.booking_date >= %s))
		   ORDER BY b.booking_date, b.start_time""",
		(user["id"], today),
	)
	return await cur.fetchall()
