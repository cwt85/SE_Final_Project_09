# 純函式的單元測試：不需要網站、不需要資料庫，直接呼叫專案裡的函式
from datetime import date, time

from common.occupancy import week_range
from course_schedule.routes import _count_weeks, _parse_form
from space_booking.routes import build_calendar, parse_date, parse_time


class TestParse:
	def test_parse_time_drops_seconds(self):
		# 秒數一律捨去，避免 13:00:59 和 13:00 被當成不同時間
		assert parse_time("13:05:59") == time(13, 5)

	def test_parse_time_invalid(self):
		assert parse_time("25:00") is None
		assert parse_time("abc") is None
		assert parse_time(None) is None

	def test_parse_date(self):
		assert parse_date("2026-12-04") == date(2026, 12, 4)
		assert parse_date("2026-13-01") is None


class TestWeekRange:
	def test_friday(self):
		# 2026-12-04 是週五 → 那週是 11/30（一）～12/06（日）
		assert week_range(date(2026, 12, 4)) == (date(2026, 11, 30), date(2026, 12, 6))

	def test_monday_and_sunday_stay_in_same_week(self):
		assert week_range(date(2026, 11, 30))[0] == date(2026, 11, 30)
		assert week_range(date(2026, 12, 6))[0] == date(2026, 11, 30)


class TestBuildCalendar:
	MON = date(2026, 11, 30)

	def test_seven_days(self):
		cal = build_calendar(self.MON, [], [], user_id=1)
		assert len(cal) == 7 and cal[0]["label"] == "週一" and cal[6]["label"] == "週日"

	def test_block_position(self):
		# 07:00～22:00 共 900 分鐘；08:00～10:00 → top = 60/900、height = 120/900
		occ = [{"source": "course", "title": "微積分", "occupy_date": self.MON,
		        "start_time": time(8), "end_time": time(10), "owner_id": 9}]
		ev = build_calendar(self.MON, occ, [], user_id=1)[0]["events"][0]
		assert ev["kind"] == "course"
		assert ev["top"] == round(60 / 900 * 100, 3)
		assert ev["height"] == round(120 / 900 * 100, 3)

	def test_others_pending_hides_purpose(self):
		# 別人的待審核單只顯示「審核中」，不洩漏事由
		pending = [{"user_id": 2, "booking_date": self.MON, "start_time": time(9),
		            "end_time": time(10), "purpose": "秘密會議"}]
		ev = build_calendar(self.MON, [], pending, user_id=1)[0]["events"][0]
		assert ev["title"] == "審核中"

	def test_outside_open_hours_clipped(self):
		occ = [{"source": "booking", "title": "x", "occupy_date": self.MON,
		        "start_time": time(5), "end_time": time(6), "owner_id": 1}]
		assert build_calendar(self.MON, occ, [], user_id=1)[0]["events"] == []


class TestCourseForm:
	"""課程表單：_parse_form(課號, 課名, 教室, 星期幾(0=週一), 開始日期, 結束日期, 開始時間, 結束時間)"""

	def test_ok_and_week_count(self):
		f, err = _parse_form("C1", "課", 1, 0, "2026-12-07", "2026-12-21", "09:00", "11:00")
		assert err is None and f["d1"] == date(2026, 12, 7) and f["d2"] == date(2026, 12, 21)
		assert _count_weeks(f) == 3  # 12/7、12/14、12/21 三個週一

	def test_end_time_before_start(self):
		assert _parse_form("C1", "課", 1, 0, "2026-12-07", "2026-12-21", "11:00", "09:00")[1]

	def test_class_hours(self):
		# 可以排課的時間是 07:00～21:00，剛好等於邊界可以
		def error(t1, t2):
			return _parse_form("C1", "課", 1, 0, "2026-12-07", "2026-12-21", t1, t2)[1]
		assert error("07:00", "21:00") is None
		for t1, t2 in (("06:59", "09:00"), ("20:00", "21:01"), ("03:00", "05:00"), ("21:30", "22:00")):
			assert "07:00～21:00" in error(t1, t2), (t1, t2)

	def test_end_date_before_start(self):
		assert _parse_form("C1", "課", 1, 0, "2026-12-21", "2026-12-07", "09:00", "11:00")[1]

	def test_no_selected_weekday_in_range(self):
		# 12/7（一）～12/8（二）之間沒有週五：表單本身合法，但 _count_weeks 為 0，路由會擋下
		f, err = _parse_form("C1", "課", 1, 4, "2026-12-07", "2026-12-08", "09:00", "11:00")
		assert err is None and _count_weeks(f) == 0

	def test_blank_name(self):
		assert _parse_form("C1", "  ", 1, 0, "2026-12-07", "2026-12-21", "09:00", "11:00")[1]
