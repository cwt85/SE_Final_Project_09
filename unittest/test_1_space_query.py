# 模組①：管院空間查詢
# 投影片需求：
#   • 管理員帳號可以增刪修改教室資料
#   • 不須登入可以查詢瀏覽空間資訊（360 全景、管院平面圖標示教室位置）
from conftest import location, post_booking, q1

NEW_ROOM = {"room_code": "E2E-R1", "name": "E2E測試教室", "room_type": "classroom",
            "capacity": "30", "is_bookable": "true", "equipment": "投影機",
            "description": "測試用", "panorama_url": "", "floor_plan_id": "1",
            "map_x": "12.5", "map_y": "40"}


class TestBrowseWithoutLogin:
	"""不須登入可以查詢瀏覽空間資訊"""

	def test_list_is_public(self, guest, rooms):
		r = guest.get("/spaces")
		assert r.status_code == 200
		for code in rooms:
			if not code.startswith("E2E-"):
				assert code in r.text

	def test_detail_is_public(self, guest, rooms):
		r = guest.get(f"/spaces/{rooms['M112']}")
		assert r.status_code == 200 and "M112" in r.text

	def test_detail_shows_floor_plan_with_pin(self, guest, db, rooms):
		"""管院平面圖，標示教室位置：有平面圖圖片，且用 map_x / map_y 畫出標記"""
		room = q1(db, "SELECT * FROM rooms WHERE id = %s", (rooms["M112"],))
		r = guest.get(f"/spaces/{room['id']}")
		assert "floorplan-img" in r.text and "map-pin" in r.text
		assert f"left: {room['map_x']}%" in r.text

	def test_floor_plan_images_served(self, guest, db):
		for fp in db.execute("SELECT image_url FROM floor_plans"):
			assert guest.get(fp["image_url"]).status_code == 200, fp["image_url"]

	def test_pannellum_loaded(self, guest, rooms):
		"""360 全景照片：頁面有載入 Pannellum"""
		assert "pannellum" in guest.get(f"/spaces/{rooms['M112']}").text

	def test_panorama_images_served(self, guest):
		for name in ("m101.jpg", "m102.jpg"):
			assert guest.get(f"/static/space_query/panoramas/{name}").status_code == 200

	def test_unknown_room_404(self, guest):
		assert guest.get("/spaces/999999").status_code == 404


class TestPanoramaData:
	def test_some_room_has_panorama(self, db):
		"""至少要有一間教室設定了全景照片，demo 時才看得到 360 瀏覽"""
		n = q1(db, "SELECT count(*) AS n FROM rooms WHERE panorama_url IS NOT NULL AND room_code NOT LIKE 'E2E-%%'")["n"]
		assert n > 0, "沒有任何教室設定 panorama_url：全景檢視器永遠不會出現"


class TestAdminPermission:
	def test_guest_redirected_to_login(self, guest):
		r = guest.get("/spaces/admin")
		assert r.status_code == 303 and location(r).startswith("/login")

	def test_student_forbidden(self, student1, rooms):
		assert student1.get("/spaces/admin").status_code == 403
		assert student1.post("/spaces/admin/new", data=NEW_ROOM).status_code == 403
		assert student1.post(f"/spaces/admin/{rooms['M112']}/delete").status_code == 403

	def test_teacher_forbidden(self, teacher1):
		assert teacher1.get("/spaces/admin").status_code == 403


class TestAdminCRUD:
	"""管理員帳號可以增刪修改教室資料"""

	def test_create_edit_delete(self, admin, guest, db):
		# 新增
		r = admin.post("/spaces/admin/new", data=NEW_ROOM)
		assert r.status_code == 303, r.text[:300]
		room = q1(db, "SELECT * FROM rooms WHERE room_code = 'E2E-R1'")
		assert room and room["capacity"] == 30 and room["is_bookable"] and float(room["map_x"]) == 12.5
		assert guest.get("/spaces").text.count("E2E-R1") >= 1  # 公開列表看得到

		# 修改（加上全景照片 → 詳細頁出現全景檢視器）
		edit = dict(NEW_ROOM, name="E2E測試教室改", capacity="45",
		            panorama_url="/static/space_query/panoramas/m101.jpg")
		r = admin.post(f"/spaces/admin/{room['id']}/edit", data=edit)
		assert r.status_code == 303
		room = q1(db, "SELECT * FROM rooms WHERE id = %s", (room["id"],))
		assert room["name"] == "E2E測試教室改" and room["capacity"] == 45
		assert "panorama-viewer" in guest.get(f"/spaces/{room['id']}").text

		# 刪除
		r = admin.post(f"/spaces/admin/{room['id']}/delete")
		assert r.status_code == 303 and "已成功刪除" in location(r)
		assert q1(db, "SELECT 1 AS x FROM rooms WHERE id = %s", (room["id"],)) is None

	def test_duplicate_code_rejected(self, admin):
		r = admin.post("/spaces/admin/new", data=dict(NEW_ROOM, room_code="M112"))
		assert r.status_code == 400 and "已經存在" in r.text

	def test_edit_to_duplicate_code_rejected(self, admin, rooms):
		r = admin.post(f"/spaces/admin/{rooms['M115']}/edit", data=dict(NEW_ROOM, room_code="M112"))
		assert r.status_code == 400 and "已經有人使用" in r.text

	def test_blank_name_rejected(self, admin):
		r = admin.post("/spaces/admin/new", data=dict(NEW_ROOM, room_code="E2E-R2", name="  "))
		assert r.status_code == 400

	def test_delete_room_in_use_is_blocked(self, admin, student1, db, rooms, monday):
		"""已被預約／排課的教室不能刪（外鍵），要顯示友善訊息而不是 500"""
		# 先自己建一張借用單，並確認成功才去刪；不然教室沒人用時會真的被刪掉
		assert post_booking(student1, rooms["M112"], monday, "09:00", "10:00").status_code == 303
		r = admin.post(f"/spaces/admin/{rooms['M112']}/delete")
		assert r.status_code == 303 and "無法刪除" in location(r)
		assert q1(db, "SELECT 1 AS x FROM rooms WHERE id = %s", (rooms["M112"],))


class TestAdminInputEdgeCases:
	"""表單輸入超出資料表限制時，應回 400 而不是 500"""

	def test_negative_capacity(self, admin):
		r = admin.post("/spaces/admin/new", data=dict(NEW_ROOM, room_code="E2E-R3", capacity="-1"))
		assert r.status_code == 400, f"capacity=-1 回 {r.status_code}"

	def test_map_x_out_of_range(self, admin):
		r = admin.post("/spaces/admin/new", data=dict(NEW_ROOM, room_code="E2E-R4", map_x="150"))
		assert r.status_code == 400, f"map_x=150 回 {r.status_code}"

	def test_map_x_not_number(self, admin):
		r = admin.post("/spaces/admin/new", data=dict(NEW_ROOM, room_code="E2E-R5", map_x="abc"))
		assert r.status_code == 400, f"map_x=abc 回 {r.status_code}"
