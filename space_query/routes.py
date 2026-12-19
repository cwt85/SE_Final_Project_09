# space_query/routes.py
# 模組①：管院空間查詢
# 網址都以 /spaces 開頭。瀏覽「不需要登入」；編輯教室資料要管理員。
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from common.auth import AdminUser
from common.db import DB
from common.templating import render

router = APIRouter(prefix="/spaces", tags=["① 空間查詢"])


# 欄位長度上限，和 rooms 資料表的 VARCHAR 一致；超過時資料庫會報錯（500），所以先檢查
MAX_CODE, MAX_NAME = 20, 100


def _check_room_text(room_code: str, name: str) -> str | None:
	"""檢查空間編號與名稱（新增、修改共用），回傳錯誤訊息；沒問題回傳 None。"""
	if not room_code or not name:
		return "空間編號與空間名稱不可為空白！"
	if len(room_code) > MAX_CODE:
		return f"空間編號不能超過 {MAX_CODE} 個字！"
	if len(name) > MAX_NAME:
		return f"空間名稱不能超過 {MAX_NAME} 個字！"
	return None


async def _sync_room_key(db, room_id: int, room_code: str, is_bookable: bool, old_code: str | None = None):
	"""讓教室的鑰匙（items 資料表）和教室資料保持一致；新增、修改教室後呼叫。

	借用頁只會列出「這間教室自己的鑰匙」，沒有這筆資料就借不到鑰匙。
	- 教室改編號：鑰匙名稱跟著改（只改系統取的名字，例如「M112 鑰匙」）
	- 開放借用但還沒有鑰匙：補上一把；已經有就不動，所以重複儲存不會多出來
	刪除教室時不用處理：items.room_id 設定了 ON DELETE CASCADE，鑰匙會一起刪除。
	"""
	if old_code is not None and old_code != room_code:
		await db.execute(
			"UPDATE items SET name = %s WHERE room_id = %s AND category = 'key' AND name = %s",
			(f"{room_code} 鑰匙", room_id, f"{old_code} 鑰匙"),
		)
	if is_bookable:
		await db.execute(
			"""INSERT INTO items (name, category, total_quantity, room_id)
			   SELECT %s, 'key', 1, %s
			   WHERE NOT EXISTS (SELECT 1 FROM items WHERE room_id = %s AND category = 'key')""",
			(f"{room_code} 鑰匙", room_id, room_id),
		)


def _parse_room_numbers(capacity: str, floor_plan_id: str, map_x: str, map_y: str):
	"""檢查表單裡的數字欄位，回傳 (容量, 平面圖 id, X, Y, 錯誤訊息)。

	範圍和 rooms 資料表的 CHECK 限制一致：capacity >= 0、map_x／map_y 在 0～100。
	瀏覽器表單（type=number、min、max）雖然會先擋，但請求可以繞過瀏覽器直接送，
	所以後端也要檢查；不檢查的話，資料庫會丟出 CheckViolation，使用者看到 500。
	有錯誤時，數字欄位回傳原本輸入的字串，讓表單可以把使用者打的內容放回去。
	"""
	capacity, floor_plan_id = capacity.strip(), floor_plan_id.strip()
	map_x, map_y = map_x.strip(), map_y.strip()

	# 容量：可以不填；有填就必須是 >= 0 的整數
	cap = None
	if capacity:
		try:
			cap = int(capacity)
		except ValueError:
			return capacity, None, map_x or None, map_y or None, "容納人數必須是整數！"
		if cap < 0:
			return capacity, None, map_x or None, map_y or None, "容納人數不可小於 0！"

	# 平面圖：下拉選單送來的 id，可以不選；被竄改成非數字時當成錯誤
	fp_id = None
	if floor_plan_id:
		try:
			fp_id = int(floor_plan_id)
		except ValueError:
			return cap, None, map_x or None, map_y or None, "平面圖選項不正確，請重新選擇！"

	# 座標：可以不填；有填就必須是 0～100 的數字（單位是平面圖寬／高的百分比）
	coords = []
	for label, raw in (("X", map_x), ("Y", map_y)):
		if not raw:
			coords.append(None)
			continue
		try:
			val = float(raw)
		except ValueError:
			return cap, fp_id, map_x or None, map_y or None, f"平面圖 {label} 座標必須是數字！"
		# val == val 用來排除 NaN（NaN 和自己比較永遠不相等）；0～100 也一併排除 inf
		if not (val == val and 0 <= val <= 100):
			return cap, fp_id, map_x or None, map_y or None, f"平面圖 {label} 座標必須介於 0 到 100 之間！"
		coords.append(val)

	return cap, fp_id, coords[0], coords[1], None


@router.get("")
async def room_list(request: Request, db: DB):
	"""空間列表（公開）。"""
	cur = await db.execute(
		"""SELECT r.id, r.room_code, r.name, r.room_type, r.capacity, r.is_bookable,
		          r.photo_url, r.map_x, r.map_y, r.floor_plan_id,
		          f.floor
		   FROM rooms r
		   LEFT JOIN floor_plans f ON f.id = r.floor_plan_id   -- 還沒放上平面圖的教室也要列出
		   ORDER BY r.room_code"""
	)
	rooms = await cur.fetchall()

	fp_cur = await db.execute(
		"""SELECT id, building, floor, image_url
		   FROM floor_plans
		   ORDER BY floor"""
	)
	floor_plans = await fp_cur.fetchall()

	return render(
		request,
		"space_query/index.html",
		rooms=rooms,
		floor_plans=floor_plans,
	)


# ⚠ 所有 /admin 相關的網址必須寫在 /{room_id} 前面：
#    FastAPI 由上往下比對網址，寫在後面的話 "admin" 會被當成 room_id 去轉整數而失敗
@router.get("/admin")
async def room_admin(
	request: Request,
	user: AdminUser,
	db: DB,
	msg: str | None = None,
	error: str | None = None,
):
	"""教室資料管理列表（管理員）。"""
	cur = await db.execute(
		"""SELECT r.id, r.room_code, r.name, r.room_type, r.capacity, r.is_bookable,
		          r.map_x, r.map_y,
		          f.floor
		   FROM rooms r
		   LEFT JOIN floor_plans f ON f.id = r.floor_plan_id
		   ORDER BY r.room_code"""
	)
	rooms = await cur.fetchall()
	return render(
		request,
		"space_query/admin.html",
		rooms=rooms,
		msg=msg,
		error=error,
	)


@router.get("/admin/new")
async def room_new_page(request: Request, user: AdminUser, db: DB):
	"""新增空間表單頁（管理員）。"""
	fp_cur = await db.execute("SELECT id, building, floor, image_url FROM floor_plans ORDER BY floor")
	floor_plans = await fp_cur.fetchall()
	return render(
		request,
		"space_query/form.html",
		room=None,
		floor_plans=floor_plans,
	)


@router.post("/admin/new")
async def room_new(
	request: Request,
	user: AdminUser,
	db: DB,
	room_code: str = Form(...),
	name: str = Form(...),
	room_type: str = Form("classroom"),
	capacity: str = Form(""),  # 用字串接收，自己檢查；用 int 的話打錯字會變成 422 JSON
	is_bookable: str | None = Form(None),
	equipment: str = Form(""),
	description: str = Form(""),
	panorama_url: str = Form(""),
	floor_plan_id: str = Form(""),
	map_x: str = Form(""),
	map_y: str = Form(""),
):
	"""處理新增空間（管理員）。"""
	# 數字欄位先檢查範圍，避免撞到資料表的 CHECK 限制而出現 500
	cap, fp_id, mx, my, error = _parse_room_numbers(capacity, floor_plan_id, map_x, map_y)
	bookable_val = (is_bookable == "true")

	form_data = {
		"room_code": room_code.strip(),
		"name": name.strip(),
		"room_type": room_type,
		"capacity": cap,
		"is_bookable": bookable_val,
		"equipment": equipment.strip(),
		"description": description.strip(),
		"panorama_url": panorama_url.strip(),
		"floor_plan_id": fp_id,
		"map_x": mx,
		"map_y": my,
	}

	error = _check_room_text(form_data["room_code"], form_data["name"]) or error

	if error is None:
		try:
			cur = await db.execute(
				"""INSERT INTO rooms (
				       room_code, name, room_type, capacity, equipment,
				       description, panorama_url, floor_plan_id, map_x, map_y, is_bookable
				   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
				   RETURNING id""",
				(
					form_data["room_code"],
					form_data["name"],
					form_data["room_type"],
					form_data["capacity"],
					form_data["equipment"] or None,
					form_data["description"] or None,
					form_data["panorama_url"] or None,
					form_data["floor_plan_id"],
					form_data["map_x"],
					form_data["map_y"],
					form_data["is_bookable"],
				),
			)
			await _sync_room_key(db, (await cur.fetchone())["id"], form_data["room_code"], bookable_val)
			return RedirectResponse("/spaces/admin?msg=" + quote(f"已成功新增空間 {form_data['room_code']}"), status_code=303)
		except UniqueViolation:
			await db.rollback()
			error = f"空間代號「{form_data['room_code']}」已經存在，請使用其他代號！"

	fp_cur = await db.execute("SELECT id, building, floor, image_url FROM floor_plans ORDER BY floor")
	floor_plans = await fp_cur.fetchall()
	return render(
		request,
		"space_query/form.html",
		status_code=400,
		room=None,
		floor_plans=floor_plans,
		form=form_data,
		error=error,
	)


@router.get("/admin/{room_id}/edit")
async def room_edit_page(room_id: int, request: Request, user: AdminUser, db: DB):
	"""編輯空間表單頁（管理員）。"""
	cur = await db.execute("SELECT * FROM rooms WHERE id = %s", (room_id,))
	room = await cur.fetchone()
	if room is None:
		raise HTTPException(status_code=404, detail="找不到這個空間")

	fp_cur = await db.execute("SELECT id, building, floor, image_url FROM floor_plans ORDER BY floor")
	floor_plans = await fp_cur.fetchall()

	return render(
		request,
		"space_query/form.html",
		room=room,
		floor_plans=floor_plans,
	)


@router.post("/admin/{room_id}/edit")
async def room_edit(
	room_id: int,
	request: Request,
	user: AdminUser,
	db: DB,
	room_code: str = Form(...),
	name: str = Form(...),
	room_type: str = Form("classroom"),
	capacity: str = Form(""),  # 用字串接收，自己檢查；用 int 的話打錯字會變成 422 JSON
	is_bookable: str | None = Form(None),
	equipment: str = Form(""),
	description: str = Form(""),
	panorama_url: str = Form(""),
	floor_plan_id: str = Form(""),
	map_x: str = Form(""),
	map_y: str = Form(""),
):
	"""處理修改空間（管理員）。"""
	# 先讀出舊編號（鑰匙改名要用）；FOR UPDATE 鎖住這一列，避免兩個人同時修改
	cur = await db.execute("SELECT room_code FROM rooms WHERE id = %s FOR UPDATE", (room_id,))
	old = await cur.fetchone()
	if old is None:
		raise HTTPException(status_code=404, detail="找不到這個空間")
	# 數字欄位先檢查範圍，避免撞到資料表的 CHECK 限制而出現 500
	cap, fp_id, mx, my, error = _parse_room_numbers(capacity, floor_plan_id, map_x, map_y)
	bookable_val = (is_bookable == "true")

	form_data = {
		"id": room_id,
		"room_code": room_code.strip(),
		"name": name.strip(),
		"room_type": room_type,
		"capacity": cap,
		"is_bookable": bookable_val,
		"equipment": equipment.strip(),
		"description": description.strip(),
		"panorama_url": panorama_url.strip(),
		"floor_plan_id": fp_id,
		"map_x": mx,
		"map_y": my,
	}

	error = _check_room_text(form_data["room_code"], form_data["name"]) or error

	if error is None:
		try:
			await db.execute(
				"""UPDATE rooms
				   SET room_code = %s,
				       name = %s,
				       room_type = %s,
				       capacity = %s,
				       equipment = %s,
				       description = %s,
				       panorama_url = %s,
				       floor_plan_id = %s,
				       map_x = %s,
				       map_y = %s,
				       is_bookable = %s,
				       updated_at = now()
				   WHERE id = %s""",
				(
					form_data["room_code"],
					form_data["name"],
					form_data["room_type"],
					form_data["capacity"],
					form_data["equipment"] or None,
					form_data["description"] or None,
					form_data["panorama_url"] or None,
					form_data["floor_plan_id"],
					form_data["map_x"],
					form_data["map_y"],
					form_data["is_bookable"],
					room_id,
				),
			)
			await _sync_room_key(db, room_id, form_data["room_code"], bookable_val, old_code=old["room_code"])
			return RedirectResponse("/spaces/admin?msg=" + quote(f"已成功更新空間 {form_data['room_code']}"), status_code=303)
		except UniqueViolation:
			await db.rollback()
			error = f"空間代號「{form_data['room_code']}」已經有人使用，請換一個代號！"

	fp_cur = await db.execute("SELECT id, building, floor, image_url FROM floor_plans ORDER BY floor")
	floor_plans = await fp_cur.fetchall()
	return render(
		request,
		"space_query/form.html",
		status_code=400,
		room=form_data,
		floor_plans=floor_plans,
		error=error,
	)


@router.post("/admin/{room_id}/delete")
async def room_delete(room_id: int, request: Request, user: AdminUser, db: DB):
	"""處理刪除空間（管理員）。"""
	cur = await db.execute("SELECT room_code FROM rooms WHERE id = %s", (room_id,))
	row = await cur.fetchone()
	room_code = row["room_code"] if row else f"ID {room_id}"

	try:
		await db.execute("DELETE FROM rooms WHERE id = %s", (room_id,))
		return RedirectResponse("/spaces/admin?msg=" + quote(f"已成功刪除空間 {room_code}"), status_code=303)
	except ForeignKeyViolation:
		return RedirectResponse(
			"/spaces/admin?error=" + quote(f"無法刪除「{room_code}」：該教室已被預約或已排定課程。若不再開放，請透過「編輯」關閉「開放預約借用」。"),
			status_code=303,
		)


@router.get("/{room_id}")
async def room_detail(room_id: int, request: Request, db: DB):
	"""單一空間的詳細資訊（公開）。"""
	cur = await db.execute(
		"""SELECT r.*, f.floor, f.image_url AS floor_plan_url
		   FROM rooms r
		   LEFT JOIN floor_plans f ON f.id = r.floor_plan_id
		   WHERE r.id = %s""",
		(room_id,),
	)
	room = await cur.fetchone()
	if room is None:
		raise HTTPException(status_code=404, detail="找不到這個空間")
	return render(request, "space_query/detail.html", room=room)
