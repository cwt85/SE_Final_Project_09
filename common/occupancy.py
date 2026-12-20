# common/occupancy.py
# 「教室占用」的共用查詢：借用模組和排課模組都用這裡的函式，
# 這就是投影片上「排課與空間借用整合」的關鍵。
#
# 資料來源是資料庫的 VIEW room_occupancy，它把
#   已核准／已借出的借用單 (bookings) + 所有上課時段 (course_sessions)
# 合成同一張表。詳見 docs/database.md 第 5 節。
from datetime import date, time, timedelta

from common.auth import ROLE_ADMIN

# 占用加上詳細資料。owner：課程是授課老師，借用是借用人（誰看得到由 event_card 決定）
OCCUPANCY_DETAIL_SQL = """
	SELECT o.room_id, o.source, o.source_id, o.title, o.occupy_date, o.start_time, o.end_time,
	       o.owner_id, u.full_name AS owner_name, c.course_code, b.status
	FROM room_occupancy o
	JOIN users u ON u.id = o.owner_id
	LEFT JOIN course_sessions s ON o.source = 'course'  AND s.id = o.source_id
	LEFT JOIN courses c         ON c.id = s.course_id
	LEFT JOIN bookings b        ON o.source = 'booking' AND b.id = o.source_id
"""
_STATUS_LABELS = {"approved": "待領用", "checked_out": "已借出"}


def event_card(row: dict, room: dict, user: dict | None) -> dict:
	"""
	一個時段的浮框資料（滑過時段時顯示，畫面由 app.js 的 eventCard 產生）。總覽、排課週曆、預約頁共用。

	「誰看得到什麼」只在這裡決定。沒有權限看的資料不會放進結果，因為送到瀏覽器的
	內容就算沒顯示在畫面上，從網頁原始碼還是看得到：
	  - 沒登入：只有教室、時間、上課或借用
	  - 登入後：課名、課程代碼、老師、借用事由與狀態
	  - 借用人：只有管理員和本人
	  - 審核中（source = "pending"）：事由和申請人只有本人看得到

	row 的欄位同 OCCUPANCY_DETAIL_SQL；room 要有 id、room_code、name、capacity、photo_url、floor。
	"""
	kind = row["source"]
	mine = user is not None and row["owner_id"] == user["id"]
	is_admin = user is not None and user["role"] == ROLE_ADMIN
	title = who = extra = ""
	if kind == "course" and user:
		title, who, extra = row["title"], f"授課老師：{row['owner_name']}", row["course_code"] or ""
	elif kind == "booking" and user:
		title, extra = row["title"], _STATUS_LABELS.get(row["status"], "")
		who = f"借用人：{row['owner_name']}" if mine or is_admin else ""
	elif kind == "pending" and mine:
		title, who = row["title"], f"借用人：{row['owner_name']}"

	floor, capacity = room["floor"], room["capacity"]
	place = []
	if floor is not None:
		place.append(f"B{-floor}" if floor < 0 else f"{floor}F")
	if capacity:
		place.append(f"{capacity} 人")
	return {
		"kind": kind, "title": title, "who": who, "extra": extra,
		"time": f"{row['start_time']:%H:%M}–{row['end_time']:%H:%M}",
		"room": f"{room['room_code']} {room['name']}", "place": "，".join(place),
		"photo": room["photo_url"] or "", "href": f"/spaces/{room['id']}",
	}


def week_range(any_day: date) -> tuple[date, date]:
	"""給任意一天，回傳那一週的週一和週日。"""
	monday = any_day - timedelta(days=any_day.weekday())  # weekday()：週一=0 … 週日=6
	return monday, monday + timedelta(days=6)


async def find_conflicts(
	db,
	room_id: int,
	day: date,
	start: time,
	end: time,
	exclude_source: str | None = None,
	exclude_id: int | None = None,
) -> list[dict]:
	"""
	找出和指定時段重疊的占用。回傳空 list 代表沒有衝突，可以安排。

	重疊的條件：已有的開始 < 新的結束，而且 新的開始 < 已有的結束
	（剛好接在一起，例如 10:00 結束、10:00 開始，不算衝突）

	修改既有資料時，要用 exclude_source / exclude_id 排除自己，否則會跟自己衝突：
	  exclude_source="booking" 或 "course"，exclude_id=那一筆的 id
	"""
	cur = await db.execute(
		"""
		SELECT source, source_id, title, occupy_date, start_time, end_time
		FROM room_occupancy
		WHERE room_id = %(room_id)s
		  AND occupy_date = %(day)s
		  AND start_time < %(end)s
		  AND %(start)s < end_time
		  -- 排除自己；COALESCE 是為了不傳 exclude 時（NULL）也能正確判斷
		  AND NOT COALESCE(source = %(ex_src)s AND source_id = %(ex_id)s, FALSE)
		ORDER BY start_time
		""",
		{"room_id": room_id, "day": day, "start": start, "end": end,
		 "ex_src": exclude_source, "ex_id": exclude_id},
	)
	return await cur.fetchall()


async def get_week_occupancy(db, room_id: int, any_day: date) -> list[dict]:
	"""取得某教室在 any_day 所在那一週的所有占用（含詳細資料），給週曆畫面使用。"""
	monday, sunday = week_range(any_day)
	cur = await db.execute(
		OCCUPANCY_DETAIL_SQL + """
		WHERE o.room_id = %s AND o.occupy_date BETWEEN %s AND %s
		ORDER BY o.occupy_date, o.start_time
		""",
		(room_id, monday, sunday),
	)
	return await cur.fetchall()
