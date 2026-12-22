# common/notifications.py
# 共用站內通知模組：建表保護、寫入通知、查詢與標記已讀。


async def ensure_notifications_table(db) -> None:
	"""確保 notifications 資料表存在（支援未重建 DB 的本機／雲端環境）。"""
	await db.execute(
		"""CREATE TABLE IF NOT EXISTS notifications (
		       id         INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
		       user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
		       title      VARCHAR(100) NOT NULL,
		       message    TEXT NOT NULL,
		       link       TEXT,
		       is_read    BOOLEAN NOT NULL DEFAULT FALSE,
		       created_at TIMESTAMPTZ NOT NULL DEFAULT now()
		   )"""
	)
	await db.execute(
		"""CREATE INDEX IF NOT EXISTS idx_notifications_user_unread
		   ON notifications (user_id, is_read, created_at DESC)"""
	)


async def notify_user(db, user_id: int, title: str, message: str, link: str | None = None) -> None:
	"""發送一則通知給指定使用者。"""
	await ensure_notifications_table(db)
	await db.execute(
		"""INSERT INTO notifications (user_id, title, message, link)
		   VALUES (%s, %s, %s, %s)""",
		(user_id, title, message, link),
	)


async def notify_admins(db, title: str, message: str, link: str | None = None) -> None:
	"""發送通知給所有已啟用的管理員。"""
	await ensure_notifications_table(db)
	await db.execute(
		"""INSERT INTO notifications (user_id, title, message, link)
		   SELECT id, %s, %s, %s
		   FROM users
		   WHERE role = 'admin' AND status = 'active'""",
		(title, message, link),
	)


async def fetch_notifications(db, user_id: int, limit: int = 20) -> tuple[int, list[dict]]:
	"""取得使用者的未讀數量與最近通知列表。"""
	await ensure_notifications_table(db)
	cnt_cur = await db.execute(
		"SELECT COUNT(*) AS n FROM notifications WHERE user_id = %s AND NOT is_read",
		(user_id,),
	)
	unread_count = (await cnt_cur.fetchone())["n"]

	cur = await db.execute(
		"""SELECT id, title, message, link, is_read,
		          to_char(created_at AT TIME ZONE 'Asia/Taipei', 'MM/DD HH24:MI') AS time_text
		   FROM notifications
		   WHERE user_id = %s
		   ORDER BY is_read ASC, created_at DESC, id DESC
		   LIMIT %s""",
		(user_id, limit),
	)
	return unread_count, await cur.fetchall()


async def mark_notification_read(db, notif_id: int, user_id: int) -> None:
	"""將使用者的單筆通知標為已讀。"""
	await ensure_notifications_table(db)
	await db.execute(
		"UPDATE notifications SET is_read = TRUE WHERE id = %s AND user_id = %s",
		(notif_id, user_id),
	)


async def mark_all_notifications_read(db, user_id: int) -> None:
	"""將使用者的所有未讀通知標為已讀。"""
	await ensure_notifications_table(db)
	await db.execute(
		"UPDATE notifications SET is_read = TRUE WHERE user_id = %s AND NOT is_read",
		(user_id,),
	)
