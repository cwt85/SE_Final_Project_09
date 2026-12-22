# space_booking/routes.py
# 模組②：空間／物品預約借用
# 網址都以 /booking 開頭。整個模組都要登入。
#
# 借用單狀態流程（詳見 README.md）：
#   pending ──通過──→ approved ──領用──→ checked_out ──歸還──→ returned
#      ├──退件──→ rejected（申請人可「修改後重新申請」：帶入舊資料建立一張新的 pending 單）
#      ├──申請人編輯──→ pending（改原本那張，狀態不變）
#      └──申請人取消──→ cancelled
#
# 資料格式注意事項：
#   - 日期、時間：表單送來的是字串（"2026-11-24"、"13:00"），一律先轉成 Python 的
#     date / time 物件再交給 psycopg，它會自動對應到資料庫的 DATE / TIME 欄位。
#   - TIME 欄位沒有時區；「現在幾點」一律問資料庫並明確指定 Asia/Taipei，
#     不用 Python 的 datetime.now()，避免伺服器電腦時區不同造成判斷錯誤。
#   - TIMESTAMPTZ 欄位（審核／借出／歸還時間）一律在 SQL 裡用 now() 寫入，
#     顯示時用 AT TIME ZONE 'Asia/Taipei' 轉成台灣時間。
from datetime import date, time, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import RedirectResponse

from common.auth import AdminUser, LoginUser, require_login
from common.db import DB
from common.notifications import notify_admins, notify_user
from common.occupancy import event_card, find_conflicts, get_week_occupancy, week_range
from common.templating import render

# dependencies=[...] 會套用到這個 router 底下的「所有」網址：沒登入一律導向登入頁
router = APIRouter(prefix="/booking", tags=["② 預約借用"], dependencies=[Depends(require_login)])

# ---------- 常數 ----------
# 開放借用的時間範圍（週曆也只畫這段）
OPEN_TIME = time(7, 0)
CLOSE_TIME = time(22, 0)

# 借用單狀態的中文名稱
STATUS_LABELS = {
	"pending": "待審核", "approved": "已核准", "rejected": "已退件",
	"checked_out": "已借出", "returned": "已歸還", "cancelled": "已取消",
}
CATEGORY_LABELS = {"key": "鑰匙", "device": "設備", "other": "其他"}

# 管理頁的分頁：(網址參數, 顯示名稱, 要查的狀態；None = 全部)
ADMIN_TABS = [
	("pending", "待審核", "pending"),
	("approved", "待領用", "approved"),
	("checked_out", "待歸還", "checked_out"),
	("all", "全部紀錄", None),
]

# PostgreSQL「交易層級鎖」的編號（隨便選一個不會和別人撞的數字）。
# 為什麼要鎖？兩個管理員同時核准同一時段的兩張單，可能都先檢查「沒衝突」再寫入，
# 結果兩張都過。先拿到這把鎖的人做完（commit）之後，下一個人才能開始檢查，就不會重複核准。
# 交易結束（commit 或 rollback）時鎖會自動釋放，不用手動解鎖。
BOOKING_LOCK_KEY = 2_0001


# =========================================================
# 小工具
# =========================================================
def redirect(url: str, **params) -> RedirectResponse:
	"""表單送出後導回列表頁（303 讓瀏覽器改用 GET，按 F5 不會重複送出）。"""
	query = urlencode({k: v for k, v in params.items() if v})
	return RedirectResponse(f"{url}?{query}" if query else url, status_code=303)


def parse_date(text: str | None) -> date | None:
	"""'2026-11-24' → date；格式錯誤回傳 None。"""
	try:
		return date.fromisoformat((text or "").strip())
	except ValueError:
		return None


def parse_time(text: str | None) -> time | None:
	"""'13:00' 或 '13:00:00' → time（秒數一律捨去）；格式錯誤回傳 None。"""
	try:
		return time.fromisoformat((text or "").strip()).replace(second=0, microsecond=0)
	except ValueError:
		return None


def minutes(t: time) -> int:
	"""time → 從 00:00 起算的分鐘數，方便計算週曆上的位置。"""
	return t.hour * 60 + t.minute


async def db_now(db) -> tuple[date, time]:
	"""向資料庫問「台灣現在的日期和時間」。"""
	cur = await db.execute(
		"""SELECT (now() AT TIME ZONE 'Asia/Taipei')::date    AS today,
		          (now() AT TIME ZONE 'Asia/Taipei')::time(0) AS now_time"""
	)
	row = await cur.fetchone()
	return row["today"], row["now_time"]


async def lock_bookings(db) -> None:
	"""取得借用模組的交易鎖（說明見 BOOKING_LOCK_KEY）。要放在「檢查衝突」之前呼叫。"""
	await db.execute("SELECT pg_advisory_xact_lock(%s)", (BOOKING_LOCK_KEY,))


# =========================================================
# 查詢
# =========================================================
async def bookable_rooms(db) -> list[dict]:
	"""開放借用的空間（給下拉選單用）。"""
	cur = await db.execute(
		"""SELECT r.id, r.room_code, r.name, r.capacity, r.photo_url, f.floor
		   FROM rooms r
		   LEFT JOIN floor_plans f ON f.id = r.floor_plan_id
		   WHERE r.is_bookable
		   ORDER BY r.room_code"""
	)
	return await cur.fetchall()


# 某個物品「現在借出去、還沒歸還」的數量（不管是哪一天的單）；外層的 items 要取名 i
ITEM_OUT_SQL = """COALESCE((SELECT SUM(bi.quantity) FROM booking_items bi JOIN bookings b ON b.id = bi.booking_id
		                     WHERE bi.item_id = i.id AND b.status = 'checked_out'), 0)"""


async def item_options(db, room_id: int) -> list[dict]:
	"""
	某空間可以借的物品：所有還能借的設備／其他物品，加上「這間教室自己的」鑰匙。
	（不能在借 M101 的單子上借 M102 的鑰匙）
	on_shelf 是目前架上剩幾個，只給使用者參考；能不能借要看申請的時段，由 item_shortages() 檢查。
	"""
	cur = await db.execute(
		"""SELECT id, name, category, total_quantity,
		          GREATEST(total_quantity - """ + ITEM_OUT_SQL + """, 0) AS on_shelf
		   FROM items i
		   WHERE is_active
		     AND (category <> 'key' OR room_id = %s)
		   ORDER BY (category = 'key') DESC, id   -- 鑰匙排最前面""",
		(room_id,),
	)
	return await cur.fetchall()


async def item_shortages(
	db, day: date, start: time, end: time, requested: dict[int, int],
	exclude_booking_id: int | None = None,
) -> list[str]:
	"""
	檢查物品在這個時段夠不夠借。requested = {item_id: 數量}。
	和教室一樣，只有 approved / checked_out 的借用單才算「已經被借走」。
	回傳不夠的物品說明；空 list 代表都夠。
	"""
	if not requested:
		return []
	cur = await db.execute(
		"""SELECT i.id, i.name, i.total_quantity,
		          -- 同一天、時間重疊、已核准或已借出的單子，總共借走幾個
		          COALESCE((
		              SELECT SUM(bi.quantity)
		              FROM booking_items bi
		              JOIN bookings b ON b.id = bi.booking_id
		              WHERE bi.item_id = i.id
		                AND b.status IN ('approved', 'checked_out')
		                AND b.booking_date = %(day)s
		                AND b.start_time < %(end)s
		                AND %(start)s < b.end_time
		                -- 審核時要排除自己；用 IS DISTINCT FROM 是因為 exclude 為 NULL 時
		                -- 「b.id <> NULL」會變成 NULL，整筆被濾掉
		                AND b.id IS DISTINCT FROM %(exclude)s
		          ), 0) AS in_use
		   FROM items i
		   WHERE i.id = ANY(%(ids)s)
		   ORDER BY i.id""",
		{"day": day, "start": start, "end": end,
		 "exclude": exclude_booking_id, "ids": list(requested)},
	)
	problems = []
	for row in await cur.fetchall():
		left = row["total_quantity"] - row["in_use"]
		if requested[row["id"]] > left:
			problems.append(f"{row['name']}：這個時段只剩 {max(left, 0)} 個，申請了 {requested[row['id']]} 個")
	return problems


async def checkout_shortages(db, booking_id: int) -> list[str]:
	"""
	登記借出前，確認物品「實際上」還在架上：
	其他已借出（checked_out）還沒歸還的單子，不管哪一天的，都佔著實體物品。
	"""
	cur = await db.execute(
		"""SELECT i.name, i.total_quantity, bi.quantity,
		          COALESCE((
		              SELECT SUM(bi2.quantity)
		              FROM booking_items bi2
		              JOIN bookings b2 ON b2.id = bi2.booking_id
		              WHERE bi2.item_id = bi.item_id
		                AND b2.status = 'checked_out'
		                AND b2.id <> bi.booking_id
		          ), 0) AS out_now
		   FROM booking_items bi
		   JOIN items i ON i.id = bi.item_id
		   WHERE bi.booking_id = %s
		   ORDER BY i.id""",
		(booking_id,),
	)
	problems = []
	for row in await cur.fetchall():
		left = row["total_quantity"] - row["out_now"]
		if row["quantity"] > left:
			problems.append(f"{row['name']}：目前架上只剩 {max(left, 0)} 個（其他人借出未還），需要 {row['quantity']} 個")
	return problems


# 管理頁的篩選條件；列表和分頁筆數共用同一段，兩邊的數字才會一致。空字串 = 不篩選。
# 用 strpos 而不是 LIKE：使用者輸入的 % 和 _ 只會當成一般文字
ADMIN_FILTER_SQL = """
	(%(date_from)s::text = '' OR b.booking_date >= NULLIF(%(date_from)s::text, '')::date)
	AND (%(date_to)s::text = '' OR b.booking_date <= NULLIF(%(date_to)s::text, '')::date)
	AND (%(room)s::text = '' OR r.room_code = %(room)s::text)
	AND (%(applicant)s::text = ''
	     OR strpos(lower(u.full_name), lower(%(applicant)s::text)) > 0
	     OR strpos(lower(u.username), lower(%(applicant)s::text)) > 0)
	-- 關鍵字：比對事由、借的物品名稱，或直接輸入單號
	AND (%(q)s::text = ''
	     OR strpos(lower(coalesce(b.purpose, '')), lower(%(q)s::text)) > 0
	     OR b.id::text = %(q)s::text
	     OR EXISTS (SELECT 1 FROM booking_items bi JOIN items i ON i.id = bi.item_id
	                 WHERE bi.booking_id = b.id AND strpos(lower(i.name), lower(%(q)s::text)) > 0))"""
NO_FILTER = {"date_from": "", "date_to": "", "room": "", "applicant": "", "q": "", "status": ""}


def admin_filters(date_from: str = Query(""), date_to: str = Query(""),
                  room: str = Query(""), applicant: str = Query(""),
                  q: str = Query(""), status: str = Query("")) -> dict:
	"""
	從網址讀取篩選條件（日期區間、空間編號、申請人姓名或帳號、關鍵字、狀態）。
	列表頁和審核／借出／歸還都用它，處理完一張單之後才能帶著同樣的條件回到列表。
	status 不在 ADMIN_FILTER_SQL 裡，由呼叫的地方決定要不要用（管理頁只有「全部紀錄」分頁用）；不認得的值當成沒選。
	"""
	d1, d2 = parse_date(date_from), parse_date(date_to)   # 格式錯誤當成沒填
	if d1 and d2 and d1 > d2:
		d1, d2 = d2, d1                                   # 起訖填反了就對調
	clean = lambda text: text.replace("\x00", "").strip()  # PostgreSQL 的文字不能有 NUL 字元
	status = status.strip()
	return {"date_from": str(d1 or ""), "date_to": str(d2 or ""),
	        "room": clean(room), "applicant": clean(applicant), "q": clean(q)[:100],   # 關鍵字最多 100 字
	        "status": status if status in STATUS_LABELS else ""}


def my_filters(filters: dict = Depends(admin_filters)) -> dict:
	"""「我的借用紀錄」的篩選條件：和管理頁相同，但申請人一定是自己，所以不看 applicant。"""
	return {**filters, "applicant": ""}


async def booked_rooms(db, user_id: int | None = None) -> list[dict]:
	"""篩選列的空間選單：只列出有借用單的空間（user_id 有給就只看這個人的）。"""
	cur = await db.execute(
		"""SELECT room_code, name FROM rooms
		   WHERE id IN (SELECT room_id FROM bookings WHERE %(uid)s::int IS NULL OR user_id = %(uid)s)
		   ORDER BY room_code""",
		{"uid": user_id},
	)
	return await cur.fetchall()


def filter_context(filters: dict) -> dict:
	"""篩選列需要的模板變數；filter_query 是接在分頁、表單網址後面的查詢字串。"""
	return {"filters": filters, "filter_query": urlencode({k: v for k, v in filters.items() if v})}


async def fetch_bookings(db, user_id: int | None = None, status: str | None = None,
                         filters: dict = NO_FILTER) -> list[dict]:
	"""
	查借用單列表（含物品與經手人）。
	user_id / status 傳 None 代表不篩選，filters 見 admin_filters()。結果依日期、開始時間由早到晚排序。
	"""
	cur = await db.execute(
		"""SELECT b.id, b.user_id, b.room_id, b.booking_date, b.start_time, b.end_time,
		          b.purpose, b.status, b.review_comment,
		          r.room_code, r.name AS room_name,
		          u.full_name AS applicant, u.username AS applicant_username,
		          -- 把這張單借的所有物品組成一個字串，例如「M101 鑰匙 ×1、投影筆 ×1」
		          -- （欄位不能取名叫 items：查詢結果是 dict，row.items 會拿到 dict 的方法）
		          (SELECT string_agg(i.name || ' ×' || bi.quantity, '、' ORDER BY i.id)
		             FROM booking_items bi JOIN items i ON i.id = bi.item_id
		            WHERE bi.booking_id = b.id) AS item_list,
		          -- 核准之後課程才移過來，造成的衝突（還沒到的時段才需要提醒）
		          CASE WHEN b.status = 'approved'
		                AND b.booking_date >= (now() AT TIME ZONE 'Asia/Taipei')::date THEN
		            (SELECT string_agg(o.title || ' ' || to_char(o.start_time, 'HH24:MI') || '–'
		                               || to_char(o.end_time, 'HH24:MI'), '、' ORDER BY o.start_time)
		               FROM room_occupancy o
		              WHERE o.source = 'course' AND o.room_id = b.room_id AND o.occupy_date = b.booking_date
		                AND o.start_time < b.end_time AND b.start_time < o.end_time)
		          END AS course_clash,
		          -- TIMESTAMPTZ 轉成台灣時間的文字，顯示時不用再處理時區
		          to_char(b.created_at     AT TIME ZONE 'Asia/Taipei', 'YYYY-MM-DD HH24:MI') AS created_text,
		          to_char(b.reviewed_at    AT TIME ZONE 'Asia/Taipei', 'YYYY-MM-DD HH24:MI') AS reviewed_text,
		          to_char(b.checked_out_at AT TIME ZONE 'Asia/Taipei', 'YYYY-MM-DD HH24:MI') AS checked_out_text,
		          to_char(b.returned_at    AT TIME ZONE 'Asia/Taipei', 'YYYY-MM-DD HH24:MI') AS returned_text,
		          rv.full_name AS reviewer_name,
		          co.full_name AS checked_out_name,
		          rt.full_name AS returned_name
		   FROM bookings b
		   JOIN rooms r ON r.id = b.room_id
		   JOIN users u ON u.id = b.user_id
		   LEFT JOIN users rv ON rv.id = b.reviewed_by
		   LEFT JOIN users co ON co.id = b.checked_out_by
		   LEFT JOIN users rt ON rt.id = b.returned_by
		   -- 參數是 NULL 時條件恆成立 = 不篩選；::int / ::text 是告訴資料庫 NULL 的型別
		   WHERE (%(user_id)s::int  IS NULL OR b.user_id = %(user_id)s)
		     AND (%(status)s::text IS NULL OR b.status  = %(status)s)
		     AND """ + ADMIN_FILTER_SQL + """
		   ORDER BY b.booking_date, b.start_time, b.id""",
		# filters 放前面：它裡面可能也有 status 鍵（我的借用紀錄的篩選），以參數 user_id / status 為準
		{**filters, "user_id": user_id, "status": status},
	)
	return await cur.fetchall()


# =========================================================
# 週曆
# =========================================================
def split_lanes(events: list[dict]) -> None:
	"""
	時間重疊的方塊要左右並排，不然後畫的會蓋住先畫的。替每個方塊加上：
	  lane  第幾欄（從 0 開始）
	  lanes 這一群重疊的方塊總共分成幾欄
	"""
	events.sort(key=lambda ev: ev["top"])
	group: list[dict] = []       # 目前這一群互相重疊的方塊
	lane_ends: list[float] = []  # 每一欄最後一個方塊的底部位置
	for ev in events:
		if group and ev["top"] >= max(lane_ends):  # 和前面全部都不重疊 → 開始新的一群
			group, lane_ends = [], []
		# 找第一個已經空出來的欄；沒有就加一欄
		lane = next((i for i, end in enumerate(lane_ends) if end <= ev["top"]), len(lane_ends))
		lane_ends[lane:lane + 1] = [ev["top"] + ev["height"] - 0.01]  # 減 0.01：容許四捨五入的誤差
		ev["lane"] = lane
		group.append(ev)
		for other in group:  # 欄數可能變多了，整群一起更新
			other["lanes"] = len(lane_ends)


def build_calendar(monday: date, occupancy: list[dict], pending: list[dict], user_id: int) -> list[dict]:
	"""
	把占用資料整理成 7 天，每天一串「方塊」，給模板畫週曆。
	occupancy、pending 的每一列可以帶 card（滑過時的浮框資料，見 event_card）。
	方塊的位置用百分比：top = 開始時間在營業時間中的比例，height = 長度的比例。
	"""
	day_start, day_end = minutes(OPEN_TIME), minutes(CLOSE_TIME)
	span = day_end - day_start
	days = {monday + timedelta(days=i): [] for i in range(7)}

	def add(day: date, start: time, end: time, kind: str, title: str, card: dict | None):
		# 超出營業時間的部分切掉；完全在範圍外就不畫
		s = max(minutes(start), day_start)
		e = min(minutes(end), day_end)
		if day in days and s < e:
			days[day].append({
				"kind": kind,
				"title": title,
				"card": card,
				"time_text": f"{start:%H:%M}–{end:%H:%M}",
				"top": round((s - day_start) / span * 100, 3),
				"height": round((e - s) / span * 100, 3),
			})

	for row in occupancy:
		if row["source"] == "course":
			add(row["occupy_date"], row["start_time"], row["end_time"], "course", f"上課：{row['title']}", row.get("card"))
		else:
			mine = "（你的）" if row["owner_id"] == user_id else ""
			add(row["occupy_date"], row["start_time"], row["end_time"], "booking", f"借用：{row['title']}{mine}", row.get("card"))
	for row in pending:
		# 別人的待審核單只顯示「審核中」，不顯示事由
		title = f"審核中：{row['purpose'] or '借用'}（你的）" if row["user_id"] == user_id else "審核中"
		add(row["booking_date"], row["start_time"], row["end_time"], "pending", title, row.get("card"))

	for events in days.values():
		split_lanes(events)

	weekday_names = "一二三四五六日"
	return [
		{"date": d, "label": f"週{weekday_names[d.weekday()]}", "events": events}
		for d, events in days.items()
	]


async def render_new_form(
	request: Request, db, user: dict, room_id: int | None, week_day: date | None,
	form: dict, error: str | None = None, problems: list[str] | None = None,
	status_code: int = 200, editing_id: int | None = None, reapply_id: int | None = None,
	default_key: bool = False,
):
	"""
	畫出預約頁：空間選單、該空間當週借用狀況、預約表單。GET 和送出失敗時共用。
	同一個頁面有三種用法：
	  一般預約      editing_id = reapply_id = None，送出到 /booking/new
	  編輯待審核單  editing_id = 單號，送出到 /booking/{id}/edit（改原本那張）
	  退件後重新申請 reapply_id = 舊單號，表單先填好舊資料，送出到 /booking/new（建立新的一張）
	default_key=True：預設借 1 把這個空間的鑰匙（使用者可以改成 0）。送出失敗時不要開，才不會蓋掉使用者填的
	"""
	today, _ = await db_now(db)
	rooms = await bookable_rooms(db)
	room = next((r for r in rooms if r["id"] == room_id), None)
	if room_id is not None and room is None and error is None:
		error = "這個空間不存在或不開放借用，請重新選擇"

	monday, sunday = week_range(week_day or today)
	calendar, options = [], []
	if room:
		occupancy = await get_week_occupancy(db, room["id"], monday)
		cur = await db.execute(
			"""SELECT id, user_id, booking_date, start_time, end_time, purpose
			   FROM bookings
			   WHERE room_id = %s AND status = 'pending' AND booking_date BETWEEN %s AND %s
			     -- 編輯時不畫出正在編輯的這張（表單上的預覽方塊就是它的新時段）
			     AND id IS DISTINCT FROM %s""",
			(room["id"], monday, sunday, editing_id),
		)
		pending = await cur.fetchall()
		for row in occupancy:
			row["card"] = event_card(row, room, user)
		for row in pending:  # 申請人只有本人看得到（event_card 會檢查），所以姓名直接用登入者的
			row["card"] = event_card({
				**row, "source": "pending", "title": row["purpose"] or "借用",
				"owner_id": row["user_id"], "owner_name": user["full_name"],
			}, room, user)
		calendar = build_calendar(monday, occupancy, pending, user["id"])
		options = await item_options(db, room["id"])
		if default_key:
			keys = {f"qty_{it['id']}": "1" for it in options if it["category"] == "key" and it["total_quantity"] >= 1}
			form = {**form, "qty": {**form.get("qty", {}), **keys}}

	# 週曆左側的時間刻度：每小時一格
	hours = [f"{h:02d}:00" for h in range(OPEN_TIME.hour, CLOSE_TIME.hour)]
	return render(
		request, "space_booking/new.html", status_code=status_code,
		rooms=rooms, room=room, form=form, error=error, problems=problems or [],
		calendar=calendar, hours=hours, item_options=options, today=today,
		monday=monday, sunday=sunday,
		prev_week=monday - timedelta(days=7), next_week=monday + timedelta(days=7),
		open_time=f"{OPEN_TIME:%H:%M}", close_time=f"{CLOSE_TIME:%H:%M}",
		CATEGORY_LABELS=CATEGORY_LABELS, editing_id=editing_id, reapply_id=reapply_id,
	)


async def own_booking(db, booking_id: int, user_id: int, status: str) -> dict | None:
	"""
	讀取「自己的、某個狀態的」借用單和它的物品，給編輯／重新申請預先填表單用。
	不是自己的、狀態不對或不存在，一律回傳 None。
	"""
	cur = await db.execute(
		"""SELECT id, room_id, booking_date, start_time, end_time, purpose
		   FROM bookings
		   WHERE id = %s AND user_id = %s AND status = %s""",
		(booking_id, user_id, status),
	)
	booking = await cur.fetchone()
	if booking is None:
		return None
	cur = await db.execute("SELECT item_id, quantity FROM booking_items WHERE booking_id = %s", (booking_id,))
	booking["item_qty"] = {row["item_id"]: row["quantity"] for row in await cur.fetchall()}
	return booking


def form_from_booking(booking: dict, today: date) -> dict:
	"""借用單 → 表單欄位的值（和使用者送出的格式相同：字串、qty_<物品id>）。"""
	past = booking["booking_date"] < today
	return {
		# 舊單的日期已經過去（退件後隔幾天才重新申請）就留空，讓使用者重選
		"booking_date": "" if past else booking["booking_date"].isoformat(),
		"start_time": f"{booking['start_time']:%H:%M}",
		"end_time": f"{booking['end_time']:%H:%M}",
		"purpose": booking["purpose"] or "",
		"qty": {f"qty_{item_id}": str(qty) for item_id, qty in booking["item_qty"].items()},
	}


async def validate_booking(db, data) -> tuple[dict, int | None, date | None, dict]:
	"""
	檢查預約表單（新增和編輯共用）。物品欄位是動態的（qty_<物品id>），所以讀整份表單。
	檢查順序：空間 → 日期時間格式 → 物品 → （上鎖）時段衝突 → 物品數量。
	回傳 (form, room_id, day, result)：
	  form    使用者填的值，送出失敗時要填回表單
	  result  成功：{"start", "end", "requested"}；
	          失敗：{"error", "problems", "status_code"}
	"""
	room_id = data.get("room_id", "")
	form = {
		"booking_date": data.get("booking_date", ""),
		"start_time": data.get("start_time", ""),
		"end_time": data.get("end_time", ""),
		"purpose": data.get("purpose", "").strip(),
		# 先全部記下來：不管後面哪一項檢查沒過，回到表單時數量都還在
		"qty": {k: str(v).strip() for k, v in data.items() if k.startswith("qty_")},
	}
	room_id = int(room_id) if room_id.isdigit() else None
	day = parse_date(form["booking_date"])
	start = parse_time(form["start_time"])
	end = parse_time(form["end_time"])

	def fail(message: str, problems: list[str] | None = None, status_code: int = 400):
		return form, room_id, day, {"error": message, "problems": problems, "status_code": status_code}

	# ---- 1. 空間 ----
	rooms = await bookable_rooms(db)
	if room_id not in {r["id"] for r in rooms}:
		return fail("請選擇開放借用的空間")

	# ---- 2. 日期、時間 ----
	today, now_time = await db_now(db)
	if day is None or start is None or end is None:
		return fail("請填寫正確的日期與時間")
	if not start < end:  # 對應資料表的 CHECK (start_time < end_time)
		return fail("結束時間必須晚於開始時間")
	if start < OPEN_TIME or end > CLOSE_TIME:
		return fail(f"借用時間須在 {OPEN_TIME:%H:%M}–{CLOSE_TIME:%H:%M} 之間")
	if day < today or (day == today and start <= now_time):
		return fail("不能預約已經過去的時段")
	if len(form["purpose"]) > 200:
		return fail("借用事由請在 200 字以內")

	# ---- 3. 物品（可多項）----
	allowed = {row["id"]: row for row in await item_options(db, room_id)}
	requested: dict[int, int] = {}
	for key, value in form["qty"].items():
		if value == "":
			continue  # 沒填 = 不借
		if not value.isdigit():  # isdigit() 會擋掉負數、小數、文字
			return fail("物品數量必須是正整數")
		qty = int(value)
		if qty == 0:
			continue  # 填 0（或 00）= 不借；不能寫進資料庫，因為 CHECK (quantity > 0)
		item_id = key.removeprefix("qty_")
		if not item_id.isdigit() or int(item_id) not in allowed:
			return fail("借用物品不正確，請重新選擇")
		item = allowed[int(item_id)]
		if qty > item["total_quantity"]:  # 不能超過物品總數
			return fail(f"{item['name']} 最多只能借 {item['total_quantity']} 個")
		requested[item["id"]] = qty

	# ---- 4. 上鎖後檢查衝突（教室＋排課）與物品數量 ----
	# 只有 approved / checked_out 算占用；編輯中的單是 pending，不會和自己撞到
	await lock_bookings(db)
	conflicts = await find_conflicts(db, room_id, day, start, end)
	if conflicts:
		problems = [
			f"{'上課' if c['source'] == 'course' else '借用'}：{c['title']}"
			f"（{c['start_time']:%H:%M}–{c['end_time']:%H:%M}）"
			for c in conflicts
		]
		return fail("這個時段已經被占用，請換一個時間", problems, status_code=409)
	shortages = await item_shortages(db, day, start, end, requested)
	if shortages:
		return fail("借用物品數量不足", shortages, status_code=409)

	return form, room_id, day, {"start": start, "end": end, "requested": requested}


async def insert_booking_items(db, booking_id: int, requested: dict[int, int]) -> None:
	"""新增借用單的物品明細。"""
	if requested:
		async with db.cursor() as cur:
			await cur.executemany(
				"INSERT INTO booking_items (booking_id, item_id, quantity) VALUES (%s, %s, %s)",
				[(booking_id, item_id, qty) for item_id, qty in requested.items()],
			)


# =========================================================
# 一般使用者
# =========================================================
@router.get("")
async def my_bookings(request: Request, user: LoginUser, db: DB,
                      filters: dict = Depends(my_filters),
                      msg: str | None = None, error: str | None = None):
	"""我的借用紀錄（新的日期排前面），可依日期、空間、狀態、關鍵字篩選。"""
	# 狀態沒選（空字串）就傳 None = 不篩選
	bookings = await fetch_bookings(db, user_id=user["id"], status=filters["status"] or None, filters=filters)
	bookings.reverse()
	return render(request, "space_booking/index.html", bookings=bookings,
	              STATUS_LABELS=STATUS_LABELS, msg=msg, error=error,
	              filter_rooms=await booked_rooms(db, user["id"]), **filter_context(filters))


@router.get("/new")
async def new_booking(request: Request, user: LoginUser, db: DB,
                      room_id: int | None = None, week: str | None = None, from_id: int | None = Query(None, alias="from")):
	"""
	預約表單。空間查詢模組的「預約這個空間」會帶 ?room_id= 過來；?week= 是要看哪一週。
	?from=<被退件的單號>：「修改後重新申請」，表單先填好舊單的資料，送出後建立一張新的單
	（舊單維持「已退件」，保留審核意見當作紀錄；狀態只往前走，不會改回待審核）。
	"""
	if from_id is None:
		return await render_new_form(request, db, user, room_id, parse_date(week), form={}, default_key=True)

	old = await own_booking(db, from_id, user["id"], "rejected")
	if old is None:
		return redirect("/booking", error="只能重新申請自己被退件的借用單")
	today, _ = await db_now(db)
	form = form_from_booking(old, today)
	return await render_new_form(
		request, db, user, room_id or old["room_id"],
		parse_date(week) or parse_date(form["booking_date"]), form, reapply_id=from_id,
		default_key=room_id not in (None, old["room_id"]),   # 換了空間：舊空間的鑰匙不能用，改成預設新空間的
	)


@router.post("/new")
async def create_booking(request: Request, user: LoginUser, db: DB):
	"""送出預約：檢查（見 validate_booking）通過後寫入。"""
	data = await request.form()
	form, room_id, day, result = await validate_booking(db, data)
	if "error" in result:
		# 送出失敗：保留使用者填的資料，回到同一頁顯示錯誤（重新申請時也要保留「從哪張單來」）
		reapply_id = data.get("from", "")
		return await render_new_form(
			request, db, user, room_id, day, form, error=result["error"], problems=result["problems"],
			status_code=result["status_code"], reapply_id=int(reapply_id) if reapply_id.isdigit() else None,
		)

	# 寫入：先新增借用單拿到 id，再新增物品明細（同一個交易，失敗會全部取消）
	cur = await db.execute(
		"""INSERT INTO bookings (user_id, room_id, booking_date, start_time, end_time, purpose)
		   VALUES (%s, %s, %s, %s, %s, %s)
		   RETURNING id""",
		(user["id"], room_id, day, result["start"], result["end"], form["purpose"] or None),
	)
	booking_id = (await cur.fetchone())["id"]
	await insert_booking_items(db, booking_id, result["requested"])
	rc_cur = await db.execute("SELECT room_code FROM rooms WHERE id = %s", (room_id,))
	room_row = await rc_cur.fetchone()
	room_code = room_row["room_code"] if room_row else f"空間 #{room_id}"
	await notify_admins(
		db,
		"新預約申請",
		f"{user['full_name']} 申請借用 {room_code}（{day} {result['start']:%H:%M}–{result['end']:%H:%M}）",
		"/booking/admin?tab=pending",
	)
	return redirect("/booking", msg="已送出預約申請，請等候管理員審核")


@router.get("/{booking_id}/edit")
async def edit_booking_form(request: Request, booking_id: int, user: LoginUser, db: DB,
                            room_id: int | None = None, week: str | None = None):
	"""編輯自己「待審核」的借用單。表單先填好原本的資料；換空間或換週時保留在編輯模式。"""
	booking = await own_booking(db, booking_id, user["id"], "pending")
	if booking is None:
		return redirect("/booking", error="只能編輯自己尚在審核中的借用單")
	today, _ = await db_now(db)
	form = form_from_booking(booking, today)
	return await render_new_form(
		request, db, user, room_id or booking["room_id"],
		parse_date(week) or parse_date(form["booking_date"]), form, editing_id=booking_id,
		default_key=room_id not in (None, booking["room_id"]),   # 換了空間才預設新空間的鑰匙
	)


@router.post("/{booking_id}/edit")
async def update_booking(request: Request, booking_id: int, user: LoginUser, db: DB):
	"""
	儲存編輯：檢查規則和新增時完全相同，通過後改寫原本那張單，狀態維持待審核。
	UPDATE 的 WHERE 同時檢查本人與 status = 'pending'：
	編輯途中管理員剛好審核了這張單，就改不到，不會偷偷改掉已核准的內容。
	"""
	if await own_booking(db, booking_id, user["id"], "pending") is None:
		return redirect("/booking", error="只能編輯自己尚在審核中的借用單")

	data = await request.form()
	form, room_id, day, result = await validate_booking(db, data)
	if "error" in result:
		return await render_new_form(
			request, db, user, room_id, day, form, error=result["error"], problems=result["problems"],
			status_code=result["status_code"], editing_id=booking_id,
		)

	cur = await db.execute(
		"""UPDATE bookings
		   SET room_id = %s, booking_date = %s, start_time = %s, end_time = %s, purpose = %s
		   WHERE id = %s AND user_id = %s AND status = 'pending'
		   RETURNING id""",
		(room_id, day, result["start"], result["end"], form["purpose"] or None, booking_id, user["id"]),
	)
	if await cur.fetchone() is None:
		return redirect("/booking", error="這張借用單已經審核或取消，無法再編輯")
	# 物品明細整批換掉：刪掉舊的再新增（同一個交易，失敗會全部取消）
	await db.execute("DELETE FROM booking_items WHERE booking_id = %s", (booking_id,))
	await insert_booking_items(db, booking_id, result["requested"])
	return redirect("/booking", msg=f"已更新借用單 #{booking_id}，請等候管理員審核")


@router.post("/{booking_id}/cancel")
async def cancel_booking(booking_id: int, user: LoginUser, db: DB, filters: dict = Depends(my_filters)):
	"""申請人取消自己「待審核」的借用單。WHERE 同時檢查本人與狀態，別人的單或已審核的單都改不到。"""
	cur = await db.execute(
		"""UPDATE bookings SET status = 'cancelled'
		   WHERE id = %s AND user_id = %s AND status = 'pending'
		   RETURNING id""",
		(booking_id, user["id"]),
	)
	if await cur.fetchone() is None:
		return redirect("/booking", **filters, error="只能取消自己尚在審核中的借用單")
	return redirect("/booking", **filters, msg="已取消借用申請")


# =========================================================
# 管理員：審核、借出、歸還
# =========================================================
@router.get("/admin")
async def booking_admin(request: Request, user: AdminUser, db: DB, tab: str = "pending",
                        filters: dict = Depends(admin_filters),
                        msg: str | None = None, error: str | None = None):
	"""管理員：依分頁列出待審核／待領用／待歸還／全部的借用單，可依日期、空間、申請人、關鍵字篩選（全部紀錄還可選狀態）。"""
	tabs = {key: (label, status) for key, label, status in ADMIN_TABS}
	if tab not in tabs:
		tab = "pending"
	# 「全部紀錄」分頁可以再依狀態篩選；其他分頁本身就代表一種狀態
	status = (filters["status"] or None) if tab == "all" else tabs[tab][1]
	bookings = await fetch_bookings(db, status=status, filters=filters)
	if tab == "all":
		bookings.reverse()  # 全部紀錄：新的排前面

	# 待審核的單先幫管理員檢查一次衝突和物品數量，有問題直接在畫面上提醒
	for b in bookings:
		b["warnings"] = []
		if b["status"] == "pending":
			for c in await find_conflicts(db, b["room_id"], b["booking_date"], b["start_time"], b["end_time"]):
				b["warnings"].append(
					f"時段衝突（{'上課' if c['source'] == 'course' else '借用'}：{c['title']} "
					f"{c['start_time']:%H:%M}–{c['end_time']:%H:%M}）"
				)
			cur = await db.execute(
				"SELECT item_id, quantity FROM booking_items WHERE booking_id = %s", (b["id"],)
			)
			requested = {r["item_id"]: r["quantity"] for r in await cur.fetchall()}
			b["warnings"] += await item_shortages(
				db, b["booking_date"], b["start_time"], b["end_time"], requested, exclude_booking_id=b["id"]
			)

	# 各分頁的筆數（套用同樣的篩選條件）
	cur = await db.execute(
		"""SELECT b.status, count(*) AS n
		   FROM bookings b JOIN rooms r ON r.id = b.room_id JOIN users u ON u.id = b.user_id
		   WHERE """ + ADMIN_FILTER_SQL + " GROUP BY b.status",
		filters,
	)
	counts = {r["status"]: r["n"] for r in await cur.fetchall()}
	today, now_time = await db_now(db)
	return render(
		request, "space_booking/admin.html",
		bookings=bookings, tab=tab, tabs=ADMIN_TABS, counts=counts, total=sum(counts.values()),
		STATUS_LABELS=STATUS_LABELS, msg=msg, error=error, today=today, now_time=now_time,
		filter_rooms=await booked_rooms(db), **filter_context(filters),
	)


@router.get("/inventory")
async def inventory(request: Request, user: AdminUser, db: DB):
	"""
	庫存管理：每種物品的總數、借出中、待領用、目前剩餘，以及借出中的東西在誰手上。
	剩餘 = 總數 − 借出中。不另外存「剩餘數量」欄位，每次從借用單算，才不會和實際紀錄對不上。
	"""
	today, now_time = await db_now(db)
	cur = await db.execute(
		"""SELECT i.name, i.category, i.total_quantity, """ + ITEM_OUT_SQL + """ AS out_now,
		          -- 已核准、還沒來領的（時段還沒結束的才算）
		          COALESCE((SELECT SUM(bi.quantity) FROM booking_items bi JOIN bookings b ON b.id = bi.booking_id
		                    WHERE bi.item_id = i.id AND b.status = 'approved'
		                      AND (b.booking_date, b.end_time) > (%(today)s::date, %(now)s::time)), 0) AS reserved
		   FROM items i
		   WHERE i.is_active
		   ORDER BY (i.category = 'key'), i.category, i.name   -- 設備在前，鑰匙在後""",
		{"today": today, "now": now_time},
	)
	items = await cur.fetchall()
	# 借出中的每一筆：誰借的、哪張單、有沒有逾期
	cur = await db.execute(
		"""SELECT i.name, bi.quantity, b.id AS booking_id, u.full_name AS borrower, r.room_code,
		          b.booking_date, b.end_time,
		          (b.booking_date, b.end_time) <= (%(today)s::date, %(now)s::time) AS overdue
		   FROM booking_items bi
		   JOIN bookings b ON b.id = bi.booking_id
		   JOIN items i ON i.id = bi.item_id
		   JOIN users u ON u.id = b.user_id
		   JOIN rooms r ON r.id = b.room_id
		   WHERE b.status = 'checked_out'
		   ORDER BY b.booking_date, b.end_time""",
		{"today": today, "now": now_time},
	)
	borrowed: dict[str, list] = {}
	for row in await cur.fetchall():
		borrowed.setdefault(row["name"], []).append(row)
	for it in items:
		it["left"] = max(it["total_quantity"] - it["out_now"], 0)
		it["borrowers"] = borrowed.get(it["name"], [])
	return render(request, "space_booking/inventory.html", stock=items, CATEGORY_LABELS=CATEGORY_LABELS)


async def load_booking(db, booking_id: int) -> dict | None:
	"""讀一張借用單，並用 FOR UPDATE 鎖住這一列，避免同時被別人改。"""
	cur = await db.execute(
		"""SELECT id, user_id, room_id, booking_date, start_time, end_time, status
		   FROM bookings WHERE id = %s FOR UPDATE""",
		(booking_id,),
	)
	return await cur.fetchone()


@router.post("/admin/{booking_id}/review")
async def review_booking(
	booking_id: int,
	user: AdminUser,
	db: DB,
	action: str = Form(...),
	comment: str = Form(""),
	tab: str = Form("pending"),
	filters: dict = Depends(admin_filters),
):
	"""審核：通過（approve）或退件（reject），可加註審核意見。"""
	back = "/booking/admin"
	comment = comment.strip() or None
	if action not in ("approve", "reject"):
		return redirect(back, tab=tab, **filters, error="不明的審核動作")

	await lock_bookings(db)
	b = await load_booking(db, booking_id)
	if b is None or b["status"] != "pending":
		return redirect(back, tab=tab, **filters, error=f"借用單 #{booking_id} 不是待審核狀態，可能已被處理")

	if action == "approve":
		# 審核通過前要再檢查一次：pending 不算占用，可能有別人的單先被核准、或排課後來加進來
		today, now_time = await db_now(db)
		if b["booking_date"] < today or (b["booking_date"] == today and b["end_time"] <= now_time):
			return redirect(back, tab=tab, **filters, error=f"借用單 #{booking_id} 的時段已經過去，只能退件")
		conflicts = await find_conflicts(db, b["room_id"], b["booking_date"], b["start_time"], b["end_time"],
		                                 exclude_source="booking", exclude_id=booking_id)
		if conflicts:
			names = "、".join(f"{c['title']}（{c['start_time']:%H:%M}–{c['end_time']:%H:%M}）" for c in conflicts)
			return redirect(back, tab=tab, **filters, error=f"借用單 #{booking_id} 與 {names} 時段衝突，無法通過")
		cur = await db.execute(
			"SELECT item_id, quantity FROM booking_items WHERE booking_id = %s", (booking_id,)
		)
		requested = {r["item_id"]: r["quantity"] for r in await cur.fetchall()}
		shortages = await item_shortages(db, b["booking_date"], b["start_time"], b["end_time"],
		                                 requested, exclude_booking_id=booking_id)
		if shortages:
			return redirect(back, tab=tab, **filters, error=f"借用單 #{booking_id} 物品不足：" + "；".join(shortages))

	new_status = "approved" if action == "approve" else "rejected"
	# WHERE 再確認一次 status = 'pending'，保證狀態只能照流程往前走
	await db.execute(
		"""UPDATE bookings
		   SET status = %s, review_comment = %s, reviewed_by = %s, reviewed_at = now()
		   WHERE id = %s AND status = 'pending'""",
		(new_status, comment, user["id"], booking_id),
	)
	rc_cur = await db.execute("SELECT room_code FROM rooms WHERE id = %s", (b["room_id"],))
	room_row = await rc_cur.fetchone()
	room_code = room_row["room_code"] if room_row else f"空間 #{b['room_id']}"
	# STATUS_LABELS 本身就含「已」（例如「已退件」），這裡不要再加「已」，否則會變成「已已退件」
	detail = f"您申請的 {room_code}（{b['booking_date']} {b['start_time']:%H:%M}–{b['end_time']:%H:%M}）{STATUS_LABELS[new_status]}"
	if comment:
		detail += f"（意見：{comment}）"
	await notify_user(db, b["user_id"], f"預約{STATUS_LABELS[new_status]}", detail, "/booking")
	return redirect(back, tab=tab, **filters, msg=f"借用單 #{booking_id} {STATUS_LABELS[new_status]}")


@router.post("/admin/{booking_id}/checkout")
async def checkout_booking(booking_id: int, user: AdminUser, db: DB, tab: str = Form("approved"),
                           filters: dict = Depends(admin_filters)):
	"""領用：申請人來拿鑰匙和物品時，由管理員登記借出。"""
	back = "/booking/admin"
	await lock_bookings(db)
	b = await load_booking(db, booking_id)
	if b is None or b["status"] != "approved":
		return redirect(back, tab=tab, **filters, error=f"借用單 #{booking_id} 不是「已核准」狀態，無法登記借出")
	shortages = await checkout_shortages(db, booking_id)
	if shortages:
		return redirect(back, tab=tab, **filters, error=f"借用單 #{booking_id} 無法借出：" + "；".join(shortages))
	await db.execute(
		"""UPDATE bookings
		   SET status = 'checked_out', checked_out_by = %s, checked_out_at = now()
		   WHERE id = %s AND status = 'approved'""",
		(user["id"], booking_id),
	)
	return redirect(back, tab=tab, **filters, msg=f"借用單 #{booking_id} 已登記借出")


@router.post("/admin/{booking_id}/return")
async def return_booking(booking_id: int, user: AdminUser, db: DB, tab: str = Form("checked_out"),
                         filters: dict = Depends(admin_filters)):
	"""歸還：管理員確認東西都還回來後登記歸還。"""
	back = "/booking/admin"
	cur = await db.execute(
		"""UPDATE bookings
		   SET status = 'returned', returned_by = %s, returned_at = now()
		   WHERE id = %s AND status = 'checked_out'
		   RETURNING id""",
		(user["id"], booking_id),
	)
	if await cur.fetchone() is None:
		return redirect(back, tab=tab, **filters, error=f"借用單 #{booking_id} 不是「已借出」狀態，無法登記歸還")
	return redirect(back, tab=tab, **filters, msg=f"借用單 #{booking_id} 已登記歸還")
