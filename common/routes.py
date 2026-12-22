# common/routes.py
# 共用功能的網址：首頁（今日總覽）、登入、登出、本地/雲端模式切換、註冊、帳號審核
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from psycopg.errors import UniqueViolation

from common import dashboard
from common.auth import (
	ROLE_ADMIN, ROLE_LABELS, AdminUser, LoginUser, hash_password, login_user, logout_user, refresh_user, verify_password,
)
from common.config import MODE_LABELS
from common.db import DB, available_modes
from common.notifications import (
	fetch_notifications, mark_all_notifications_read, mark_notification_read, notify_admins,
)
from common.templating import render

router = APIRouter(tags=["共用"])


def safe_next(next_url: str | None) -> str:
	"""
	只允許跳回本站的相對路徑，避免「開放式重新導向」漏洞
	（例如有人做一個 /login?next=https://壞網站 的連結騙使用者點）。
	"""
	if next_url and next_url.startswith("/") and not next_url.startswith("//"):
		return next_url
	return "/"


# ---------- 首頁：今日總覽 ----------
@router.get("/")
async def home(request: Request, db: DB, day: str = ""):
	"""某一天所有教室的使用狀況（公開）；?day=2026-12-15 可以看別天，沒給或格式錯就是今天。"""
	user = await refresh_user(request, db)
	today, now_time = await dashboard.db_now(db)
	one_day = timedelta(days=1)
	try:
		shown = date.fromisoformat(day) if day else today
		prev_day, next_day = shown - one_day, shown + one_day
	except (ValueError, OverflowError):  # OverflowError：日期太極端，前後一天超出範圍
		shown, prev_day, next_day = today, today - one_day, today + one_day
	hours = range(dashboard.START_HOUR, dashboard.END_HOUR)
	is_admin = user is not None and user["role"] == ROLE_ADMIN
	return render(
		request, "common/home.html",
		board=await dashboard.day_board(db, shown, user),
		queue=await dashboard.admin_queue(db, today, now_time) if is_admin else None,
		classes=await dashboard.my_classes(db, user, shown) if user else [],
		my_bookings=await dashboard.my_open_bookings(db, user, today) if user else [],
		hours=hours, day=shown, today=today, prev_day=prev_day, next_day=next_day,
		weekday="一二三四五六日"[shown.weekday()],
		now_time=now_time,  # 看板標題旁的「現在時間」，之後由頁面上的 JS 更新
	)


# ---------- 登入／登出 ----------
@router.get("/login")
async def login_page(request: Request, next: str = "/", msg: str | None = None):
	return render(request, "common/login.html", next=next, msg=msg)


@router.post("/login")
async def login(
	request: Request,
	db: DB,
	username: str = Form(...),
	password: str = Form(...),
	next: str = Form("/"),
):
	cur = await db.execute("SELECT * FROM users WHERE username = %s", (username.strip(),))
	row = await cur.fetchone()

	# 帳號不存在和密碼錯誤顯示同一個訊息，避免別人藉此猜出哪些帳號存在
	if row is None or not verify_password(password, row["password_hash"]):
		error = "帳號或密碼錯誤"
	elif row["status"] == "pending":
		error = "帳號尚在審核中，請等候管理員核准"
	elif row["status"] in ("rejected", "disabled"):
		error = "帳號已被退回或停用，請洽管理員"
	else:
		login_user(request, row)
		return RedirectResponse(safe_next(next), status_code=303)

	return render(request, "common/login.html", status_code=401,
	              next=next, error=error, username=username)


@router.get("/logout")
async def logout(request: Request):
	logout_user(request)
	return RedirectResponse("/", status_code=303)


# ---------- 切換本地／雲端模式 ----------
@router.post("/db-mode")
async def switch_db_mode(request: Request, mode: str = Form(...), next: str = Form("/")):
	"""
	切換資料庫模式。切換時一定會登出：兩邊是不同的資料庫，
	本地的 id=4 和雲端的 id=4 可能是不同的人，不登出會用錯身分操作資料。
	"""
	if mode in available_modes(request) and mode != request.session.get("db_mode"):
		logout_user(request)
		request.session["db_mode"] = mode
		msg = f"已切換到{MODE_LABELS[mode]}，請重新登入"
	else:
		msg = None
	url = f"/login?next={quote(safe_next(next))}"
	if msg:
		url += f"&msg={quote(msg)}"
	return RedirectResponse(url, status_code=303)


# ---------- 註冊 ----------
@router.get("/register")
async def register_page(request: Request):
	return render(request, "common/register.html", form={})


@router.post("/register")
async def register(
	request: Request,
	db: DB,
	username: str = Form(...),
	full_name: str = Form(...),
	email: str = Form(""),
	password: str = Form(...),
	password2: str = Form(...),
):
	form = {"username": username.strip(), "full_name": full_name.strip(), "email": email.strip()}

	# 基本檢查（瀏覽器端也有檢查，但後端一定要再檢查一次，因為瀏覽器端可以被繞過）
	error = None
	if not form["username"] or not form["full_name"]:
		error = "帳號和姓名不可空白"
	# 長度上限和 users 資料表的 VARCHAR 一致；超過時資料庫會報錯（500），所以先檢查
	elif len(form["username"]) > 50 or len(form["full_name"]) > 50:
		error = "帳號和姓名不能超過 50 個字"
	elif len(form["email"]) > 100:
		error = "Email 不能超過 100 個字"
	elif len(password) < 6:
		error = "密碼至少 6 個字元"
	# bcrypt 最多處理 72 bytes，超過會直接出錯。要算 bytes 而不是字數：英數字 1 個 byte，中文通常 3 個
	elif len(password.encode("utf-8")) > 72:
		error = "密碼太長：最多 72 個英數字（中文約 24 個字）"
	elif password != password2:
		error = "兩次輸入的密碼不一致"

	if error is None:
		try:
			# 新帳號一律是一般使用者、待審核；角色由管理員在審核時調整
			await db.execute(
				"""INSERT INTO users (username, password_hash, full_name, email)
				   VALUES (%s, %s, %s, %s)""",
				(form["username"], hash_password(password), form["full_name"], form["email"] or None),
			)
			await notify_admins(
				db,
				"新帳號待審核",
				f"{form['full_name']}（{form['username']}）已註冊，請審核帳號",
				"/admin/users",
			)
		except UniqueViolation:
			error = "這個帳號已經有人使用"

	if error:
		return render(request, "common/register.html", status_code=400, form=form, error=error)
	return RedirectResponse("/login?msg=註冊成功，請等候管理員審核", status_code=303)


# ---------- 帳號審核（管理員） ----------
@router.get("/admin/users")
async def user_list(request: Request, user: AdminUser, db: DB, msg: str | None = None):
	# 待審核的排最前面，方便管理員處理
	cur = await db.execute(
		"""SELECT id, username, full_name, email, role, status, created_at
		   FROM users
		   ORDER BY (status = 'pending') DESC, id"""
	)
	return render(request, "common/users.html", users=await cur.fetchall(), msg=msg)


@router.post("/admin/users/{user_id}/status")
async def set_user_status(
	user_id: int,
	user: AdminUser,
	db: DB,
	status: str = Form(...),
):
	# 只接受這幾種狀態（資料庫也有 CHECK 限制，這裡先擋可以給比較清楚的錯誤）
	if status not in ("active", "rejected", "disabled") or user_id == user["id"]:
		return RedirectResponse("/admin/users", status_code=303)  # 不能改自己的狀態
	cur = await db.execute(
		"""UPDATE users SET status = %s, approved_by = %s, approved_at = now()
		   WHERE id = %s RETURNING full_name""",
		(status, user["id"], user_id),
	)
	row = await cur.fetchone()
	if row is None:
		return RedirectResponse("/admin/users", status_code=303)
	result = {"active": "已啟用", "rejected": "已退回", "disabled": "已停用"}[status]
	return RedirectResponse("/admin/users?msg=" + quote(f"{result}「{row['full_name']}」的帳號"), status_code=303)


@router.post("/admin/users/{user_id}/role")
async def set_user_role(
	user_id: int,
	user: AdminUser,
	db: DB,
	role: str = Form(...),
):
	if role in ROLE_LABELS and user_id != user["id"]:  # 不能改自己的角色，避免把自己降級鎖死
		cur = await db.execute("UPDATE users SET role = %s WHERE id = %s RETURNING full_name", (role, user_id))
		if row := await cur.fetchone():
			msg = f"已將「{row['full_name']}」的角色改為{ROLE_LABELS[role]}"
			return RedirectResponse("/admin/users?msg=" + quote(msg), status_code=303)
	return RedirectResponse("/admin/users", status_code=303)


# ---------- 站內通知 API ----------
@router.get("/api/notifications")
async def api_notifications(user: LoginUser, db: DB):
	"""取得目前登入者的未讀數量與最近通知。"""
	unread_count, items = await fetch_notifications(db, user["id"])
	return {"unread_count": unread_count, "items": items}


@router.post("/api/notifications/{notif_id}/read")
async def api_notification_read(notif_id: int, user: LoginUser, db: DB):
	"""標記單筆通知為已讀。"""
	await mark_notification_read(db, notif_id, user["id"])
	return {"ok": True}


@router.post("/api/notifications/read-all")
async def api_notification_read_all(user: LoginUser, db: DB):
	"""標記目前登入者的所有通知為已讀。"""
	await mark_all_notifications_read(db, user["id"])
	return {"ok": True}
