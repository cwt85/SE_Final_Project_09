# course_schedule/routes.py
# 模組③：課程排課
# 網址都以 /schedule 開頭。整個模組都要登入。
from collections import Counter
from datetime import date, datetime, time, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from common.auth import ROLE_ADMIN, ROLE_TEACHER, ROLE_USER, AdminUser, LoginUser, require_login
from common.db import DB
from common.occupancy import event_card, find_conflicts, get_week_occupancy
from common.templating import render

router = APIRouter(prefix="/schedule", tags=["③ 課程排課"], dependencies=[Depends(require_login)])

ROLE_STUDENT = ROLE_USER   # 一般使用者就是學生

# 欄位長度上限，和 courses 資料表的 VARCHAR 一致；超過時資料庫會報錯（500），所以先檢查
MAX_CODE, MAX_NAME = 20, 100

# 可以排課的時間：畫面上任何時間都能選，送出（新增、編輯、拖曳放開）時才檢查
CLASS_START, CLASS_END = time(7, 0), time(21, 0)
HOURS_ERROR = f"上課時間必須在 {CLASS_START:%H:%M}～{CLASS_END:%H:%M} 之間"


# ---------- 共用輔助 ----------

def _redirect(url: str = "/schedule", **params) -> RedirectResponse:
    """表單送出後導回頁面，結果訊息用網址參數帶過去（msg 成功、error 失敗、warn 衝突堂數）。"""
    query = urlencode({k: v for k, v in params.items() if v})
    return RedirectResponse(f"{url}?{query}" if query else url, status_code=303)


async def _add_slots(db, courses: list[dict]) -> list[dict]:
    """替每門課加上 slot（例如「週一 09:00–12:00」）和 room，給清單顯示。取最多堂使用的時段。"""
    cur = await db.execute(
        """SELECT s.course_id, s.session_date, s.start_time, s.end_time, r.room_code
           FROM course_sessions s JOIN rooms r ON r.id = s.room_id
           WHERE s.course_id = ANY(%s) ORDER BY s.session_date, s.start_time""",
        ([c["id"] for c in courses],),
    )
    slots: dict[int, Counter] = {}
    for s in await cur.fetchall():
        text = f"週{'一二三四五六日'[s['session_date'].weekday()]} {s['start_time']:%H:%M}–{s['end_time']:%H:%M}"
        slots.setdefault(s["course_id"], Counter())[(text, s["room_code"])] += 1
    for c in courses:
        found = slots.get(c["id"])
        c["slot"], c["room"] = found.most_common(1)[0][0] if found else ("尚未排課", "")
        if found and len(found) > 1:
            c["slot"] += "（部分堂不同）"
    return courses


async def _ensure_enroll_table(db):
    """模組自己建選課表，不必改 sql/ 資料夾。"""
    await db.execute("""CREATE TABLE IF NOT EXISTS course_enrollments (
      course_id  integer NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
      student_id integer NOT NULL REFERENCES users(id),
      created_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (course_id, student_id))""")


def _require_student(user):
    if user["role"] != ROLE_STUDENT:
        raise HTTPException(status_code=403)


def _forbid_student(user):
    if user["role"] == ROLE_STUDENT:
        raise HTTPException(status_code=403)


async def _form_options(db, teacher_id: int | None = None):
    """表單的下拉選單資料：所有教室、所有老師。

    編輯課程時要傳入目前的授課老師 teacher_id：他可能已經不是老師（角色被改過），
    如果選單裡沒有他，瀏覽器會自動選第一位老師，管理員只改課名也會把課換給別人。"""
    cur = await db.execute("SELECT id, room_code FROM rooms ORDER BY room_code")
    rooms = await cur.fetchall()
    cur = await db.execute(
        "SELECT id, full_name, role FROM users WHERE role = 'teacher' OR id = %s ORDER BY full_name",
        (teacher_id,),   # 沒傳時是 NULL，「id = NULL」不會成立，等於只列老師
    )
    teachers = await cur.fetchall()
    return rooms, teachers


async def _get_course_or_403(db, course_id: int, user):
    """找不到 → 404；不是管理員且不是自己的課 → 403。"""
    cur = await db.execute("SELECT id, course_code, name, teacher_id FROM courses WHERE id = %s", (course_id,))
    course = await cur.fetchone()
    if course is None:
        raise HTTPException(status_code=404, detail="找不到這門課程")
    if user["role"] != ROLE_ADMIN and course["teacher_id"] != user["id"]:
        raise HTTPException(status_code=403)
    return course


async def _session_list(db, course_id: int):
    """這門課的每一堂（編輯頁列出來，可以點進去只改單獨一堂）。"""
    cur = await db.execute(
        """SELECT s.id, s.session_date, s.start_time, s.end_time, r.room_code
           FROM course_sessions s JOIN rooms r ON r.id = s.room_id
           WHERE s.course_id = %s ORDER BY s.session_date, s.start_time""",
        (course_id,),
    )
    return await cur.fetchall()


async def _get_schedule(db, course_id: int):
    """整理一門課的時段，回傳（固定時段, 和固定時段不同的堂）。

    各堂的時段可能不同（例如以前拖曳只改一堂時留下的資料），不能拿第一堂代表整門課：
    最多堂使用的「教室＋星期＋時間」當作固定時段，其他不一樣的另外列出。"""
    cur = await db.execute(
        """SELECT s.room_id, r.room_code, s.session_date, s.start_time, s.end_time
           FROM course_sessions s JOIN rooms r ON r.id = s.room_id
           WHERE s.course_id = %s ORDER BY s.session_date, s.start_time""",
        (course_id,),
    )
    sessions = await cur.fetchall()
    if not sessions:
        return {}, []

    def slot(s):
        return s["room_id"], s["session_date"].weekday(), s["start_time"], s["end_time"]

    usual = Counter(slot(s) for s in sessions).most_common(1)[0][0]   # 一樣多時取日期較早的
    room_id, weekday, start_time, end_time = usual
    # 頭尾兩堂可能被拖到同一週的別天，換算回那一週的固定星期，重新產生時才不會少一堂
    first, last = (d + timedelta(days=weekday - d.weekday())
                   for d in (sessions[0]["session_date"], sessions[-1]["session_date"]))
    form = {"room_id": room_id, "weekday": weekday, "start_time": start_time, "end_time": end_time,
            "start_date": first, "end_date": last}
    return form, [s for s in sessions if slot(s) != usual]


def _parse_form(course_code, name, room_id, weekday, start_date, end_date, start_time, end_time):
    """解析表單：星期幾 + 起訖日期 + 時間，每週重複。"""
    try:
        d1, d2 = date.fromisoformat(start_date), date.fromisoformat(end_date)
        t1, t2 = time.fromisoformat(start_time), time.fromisoformat(end_time)
    except ValueError:
        return None, "日期或時間格式不正確"
    if not name.strip():
        return None, "請填寫課名"
    if len(course_code.strip()) > MAX_CODE:
        return None, f"課號不能超過 {MAX_CODE} 個字"
    if len(name.strip()) > MAX_NAME:
        return None, f"課名不能超過 {MAX_NAME} 個字"
    if d2 < d1:
        return None, "結束日期不能早於開始日期"
    if t2 <= t1:
        return None, "結束時間必須晚於開始時間"
    if t1 < CLASS_START or t2 > CLASS_END:
        return None, HOURS_ERROR
    if not 0 <= weekday <= 6:
        return None, "請選擇星期幾"
    return {"code": course_code.strip() or None, "name": name.strip(), "room_id": room_id,
            "weekday": weekday, "d1": d1, "d2": d2, "t1": t1, "t2": t2}, None


def _slot_key(room_id, weekday, d1, d2, t1, t2) -> str:
    """把時段設定變成一串文字，用來比較「開啟編輯頁時」和「送出時」是否相同。"""
    return f"{room_id}|{weekday}|{d1}|{d2}|{t1:%H:%M}|{t2:%H:%M}"


def _count_weeks(f: dict) -> int:
    """起訖日期內，選定的星期總共有幾天（也就是會排幾堂）。"""
    first = f["d1"] + timedelta(days=(f["weekday"] - f["d1"].weekday()) % 7)
    return max((f["d2"] - first).days // 7 + 1, 0)


async def _create_sessions(db, course_id: int, f: dict) -> int:
    """每週 weekday 建立一堂，直到結束日期；回傳有衝突的堂數（只警告）。"""
    warn = 0
    day = f["d1"] + timedelta(days=(f["weekday"] - f["d1"].weekday()) % 7)
    while day <= f["d2"]:
        cur = await db.execute(
            """INSERT INTO course_sessions (course_id, room_id, session_date, start_time, end_time)
               VALUES (%s, %s, %s, %s, %s) RETURNING id""",
            (course_id, f["room_id"], day, f["t1"], f["t2"]),
        )
        sid = (await cur.fetchone())["id"]
        if await find_conflicts(db, f["room_id"], day, f["t1"], f["t2"],
                                exclude_source="course", exclude_id=sid):
            warn += 1
        day += timedelta(days=7)
    return warn


# ---------- 課程清單 ----------

@router.get("")
async def course_list(request: Request, user: LoginUser, db: DB, warn: int = 0,
                      msg: str | None = None):
    """學生看自己選的課，老師看自己的課，管理員看全部。"""
    await _ensure_enroll_table(db)
    is_admin = user["role"] == ROLE_ADMIN
    is_student = user["role"] == ROLE_STUDENT
    cur = await db.execute(
        """SELECT c.id, c.course_code, c.name, u.full_name AS teacher_name,
                  count(s.id) AS session_count,
                  min(s.session_date) AS first_date,
                  max(s.session_date) AS last_date
           FROM courses c
           JOIN users u ON u.id = c.teacher_id
           LEFT JOIN course_sessions s ON s.course_id = c.id
           WHERE (%(is_student)s AND c.id IN
                    (SELECT course_id FROM course_enrollments WHERE student_id = %(uid)s))
              OR (NOT %(is_student)s AND (%(is_admin)s OR c.teacher_id = %(uid)s))
           GROUP BY c.id, u.full_name
           ORDER BY c.course_code""",
        {"is_admin": is_admin, "uid": user["id"], "is_student": is_student},
    )
    courses = await _add_slots(db, await cur.fetchall())
    clashes = []
    if is_student:   # 自己選的課互相撞時間就提醒（a < b：每一組只列一次）
        cur = await db.execute(
            """SELECT DISTINCT ca.name AS course_a, cb.name AS course_b
               FROM course_enrollments ea
               JOIN course_enrollments eb ON eb.student_id = ea.student_id AND ea.course_id < eb.course_id
               JOIN course_sessions a ON a.course_id = ea.course_id
               JOIN course_sessions b ON b.course_id = eb.course_id AND a.session_date = b.session_date
                AND a.start_time < b.end_time AND b.start_time < a.end_time
               JOIN courses ca ON ca.id = ea.course_id
               JOIN courses cb ON cb.id = eb.course_id
               WHERE ea.student_id = %s ORDER BY 1, 2""",
            (user["id"],),
        )
        clashes = await cur.fetchall()
    return render(request, "course_schedule/index.html", courses=courses, clashes=clashes,
                  is_admin=is_admin, is_student=is_student, warn=warn, msg=msg)


# ---------- 週曆 ----------

@router.get("/calendar")
async def calendar(request: Request, user: LoginUser, db: DB):
    cur = await db.execute("SELECT id, room_code FROM rooms ORDER BY room_code")
    return render(request, "course_schedule/calendar.html",
                  is_admin=user["role"] == ROLE_ADMIN,
                  is_teacher=user["role"] == ROLE_TEACHER,
                  is_student=user["role"] == ROLE_STUDENT,
                  rooms=await cur.fetchall())


@router.get("/events")
async def events(user: LoginUser, db: DB, room_id: int = 0, start: str = ""):
    """學生只看自己選的課；選了教室就疊上該教室當週借用。
    只回傳資料（kind、teacher_id…），要用什麼顏色由 calendar.js 決定。"""
    await _ensure_enroll_table(db)
    cur = await db.execute(
        """SELECT s.id, s.course_id, c.teacher_id, c.course_code, c.name, r.room_code, u.full_name,
                  s.session_date, s.start_time, s.end_time,
                  r.id AS room_id, r.name AS room_name, r.capacity, r.photo_url, f.floor
           FROM course_sessions s
           JOIN courses c ON c.id = s.course_id
           JOIN rooms r ON r.id = s.room_id
           LEFT JOIN floor_plans f ON f.id = r.floor_plan_id
           JOIN users u ON u.id = c.teacher_id
           WHERE (NOT %(is_student)s
              OR c.id IN (SELECT course_id FROM course_enrollments WHERE student_id = %(uid)s))
             AND (%(room_id)s = 0 OR s.room_id = %(room_id)s)""",
        {"is_student": user["role"] == ROLE_STUDENT, "uid": user["id"], "room_id": room_id},
    )
    out = []
    for r in await cur.fetchall():
        code = r["course_code"] or ""
        # 滑過時的浮框資料（和總覽、預約頁共用，見 common/occupancy.py）
        card = event_card(
            {**r, "source": "course", "title": r["name"], "owner_id": r["teacher_id"], "owner_name": r["full_name"]},
            {**r, "id": r["room_id"], "name": r["room_name"]}, user)
        ev = {"id": r["id"], "title": f"{code} {r['name']}",
              "start": f"{r['session_date']}T{r['start_time']}",
              "end": f"{r['session_date']}T{r['end_time']}",
              "extendedProps": {"card": card, "kind": "course", "course_id": r["course_id"],
                                "code": code or r["name"][:6], "name": r["name"],
                                "room": r["room_code"], "teacher": r["full_name"],
                                "teacher_id": r["teacher_id"]}}
        out.append(ev)

    if room_id:
        try:
            any_day = datetime.fromisoformat(start).date() if start else date.today()
        except ValueError:
            any_day = date.today()
        any_day = any_day + timedelta(days=3)
        cur = await db.execute(
            """SELECT r.id, r.room_code, r.name, r.capacity, r.photo_url, f.floor
               FROM rooms r LEFT JOIN floor_plans f ON f.id = r.floor_plan_id WHERE r.id = %s""", (room_id,))
        room = await cur.fetchone()      # 教室不存在就不會有借用，下面的迴圈不會執行
        for o in await get_week_occupancy(db, room_id, any_day):
            if o["source"] == "course":
                continue
            out.append({
                "id": f"b{o['source_id']}", "title": o["title"],
                "start": f"{o['occupy_date']}T{o['start_time']}",
                "end": f"{o['occupy_date']}T{o['end_time']}",
                "editable": False,
                "extendedProps": {"card": event_card(o, room, user),
                                  "kind": "booking", "code": "借用", "name": o["title"],
                                  "room": room["room_code"], "teacher": ""},
            })
    return JSONResponse(out)


@router.post("/sessions/{session_id}/move")
async def session_move(session_id: int, request: Request, user: LoginUser, db: DB):
    """管理員（或這門課的老師）拖曳一堂 → 這門課整學期都改成新的星期與時間，每一堂留在自己原本那一週。

    一週上兩次以上的課，只搬和被拖曳那堂同時段的堂，才不會把兩堂疊在一起。"""
    data = await request.json()
    try:
        start = datetime.fromisoformat(data["start"])
        end = datetime.fromisoformat(data["end"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=400, detail="時間格式不正確")
    if start.date() != end.date() or end <= start:
        raise HTTPException(status_code=400, detail="時段必須在同一天內")
    if start.time() < CLASS_START or end.time() > CLASS_END:
        raise HTTPException(status_code=400, detail=HOURS_ERROR)
    # 先記下整門課目前的時段：回傳給前端，按「復原」時才能每一堂都還原
    cur = await db.execute(
        """SELECT id, session_date, start_time, end_time FROM course_sessions
           WHERE course_id = (SELECT course_id FROM course_sessions WHERE id = %s)""",
        (session_id,),
    )
    old = {r["id"]: r for r in await cur.fetchall()}
    s = old.get(session_id)
    if s is None:
        raise HTTPException(status_code=404, detail="找不到這個時段")
    if user["role"] != ROLE_ADMIN:   # 老師只能拖曳自己的課；一定要在後端檢查
        cur = await db.execute(
            """SELECT 1 FROM course_sessions s JOIN courses c ON c.id = s.course_id
               WHERE s.id = %s AND c.teacher_id = %s""",
            (session_id, user["id"]),
        )
        if await cur.fetchone() is None:
            raise HTTPException(status_code=403)
    # 新日期距離「原本那一週的週一」幾天；每一堂都用自己那週的週一加上這個天數
    old_monday = s["session_date"] - timedelta(days=s["session_date"].weekday())
    offset = (start.date() - old_monday).days
    # d 是被拖曳的那堂，s 是要一起改的堂。date_trunc('week', 日期) 會得到那一週的週一
    cur = await db.execute(
        """UPDATE course_sessions s
           SET session_date = date_trunc('week', s.session_date)::date + %(offset)s::int,
               start_time = %(start)s, end_time = %(end)s
           FROM course_sessions d
           WHERE d.id = %(id)s AND s.course_id = d.course_id
             AND (s.id = d.id
                  OR (date_trunc('week', s.session_date) <> date_trunc('week', d.session_date)
                      AND ((extract(isodow FROM s.session_date) = extract(isodow FROM d.session_date)
                            AND s.start_time = d.start_time AND s.end_time = d.end_time)
                           -- 那一週只有一堂：就算之前個別調整過，也一起改成新時段
                           OR NOT EXISTS (SELECT 1 FROM course_sessions x
                                          WHERE x.course_id = s.course_id AND x.id <> s.id
                                            AND date_trunc('week', x.session_date) = date_trunc('week', s.session_date)))))
           RETURNING s.id""",
        {"id": session_id, "offset": offset, "start": start.time(), "end": end.time()},
    )
    ids = [r["id"] for r in await cur.fetchall()]
    # 有幾堂和同教室的其他占用重疊（規則同 find_conflicts，一次查完整學期，不必每堂查一次）
    cur = await db.execute(
        """SELECT count(*) AS n FROM course_sessions s
           WHERE s.id = ANY(%s) AND EXISTS (
             SELECT 1 FROM room_occupancy o
             WHERE o.room_id = s.room_id AND o.occupy_date = s.session_date
               AND o.start_time < s.end_time AND s.start_time < o.end_time
               AND NOT (o.source = 'course' AND o.source_id = s.id))""",
        (ids,),
    )
    before = [{"id": i, "start": f"{old[i]['session_date']}T{old[i]['start_time']}",
               "end": f"{old[i]['session_date']}T{old[i]['end_time']}"} for i in ids]
    return JSONResponse({"ok": True, "ids": ids, "conflict": (await cur.fetchone())["n"], "before": before})


@router.post("/sessions/save")
async def sessions_save(request: Request, user: LoginUser, db: DB):
    """管理員（或這門課的老師）拖曳後按「復原」：把每一堂各自改回指定的日期與時間。"""
    data = await request.json()
    changes = data.get("changes", [])
    if not isinstance(changes, list) or not changes:
        raise HTTPException(status_code=400, detail="沒有要儲存的變更")
    parsed = []
    for c in changes:
        try:
            sid = int(c["id"])
            start = datetime.fromisoformat(c["start"])
            end = datetime.fromisoformat(c["end"])
        except (KeyError, ValueError, TypeError):
            raise HTTPException(status_code=400, detail="時間格式不正確")
        if start.date() != end.date() or end <= start:
            raise HTTPException(status_code=400, detail="時段必須在同一天內")
        if start.time() < CLASS_START or end.time() > CLASS_END:
            raise HTTPException(status_code=400, detail=HOURS_ERROR)
        parsed.append((sid, start, end))
    if user["role"] != ROLE_ADMIN:   # 老師只能還原自己課程的堂
        ids = list({p[0] for p in parsed})
        cur = await db.execute(
            """SELECT count(*) AS n FROM course_sessions s JOIN courses c ON c.id = s.course_id
               WHERE s.id = ANY(%s) AND c.teacher_id = %s""",
            (ids, user["id"]),
        )
        if (await cur.fetchone())["n"] != len(ids):
            raise HTTPException(status_code=403)
    # unnest 把幾個陣列並排成一張暫時的表，一次更新所有堂，不必每堂送一次 SQL
    await db.execute(
        """UPDATE course_sessions s
           SET session_date = v.day, start_time = v.t1, end_time = v.t2
           FROM unnest(%s::int[], %s::date[], %s::time[], %s::time[]) AS v(id, day, t1, t2)
           WHERE s.id = v.id""",
        ([p[0] for p in parsed], [p[1].date() for p in parsed],
         [p[1].time() for p in parsed], [p[2].time() for p in parsed]),
    )
    return JSONResponse({"ok": True, "saved": len(parsed)})


# ---------- 衝突清單 ----------

@router.get("/conflicts")
async def conflicts(request: Request, user: AdminUser, db: DB):
    # 上半：課程和課程（同教室或同老師）；下半：課程和已核准的借用（同教室）。
    # 過去的借用已經無法處理，不列出。條件要和 common/dashboard.py 的 conflict_count 一致
    cur = await db.execute(
        """SELECT a.session_date, r.room_code,
                  CASE WHEN a.room_id = b.room_id THEN '教室衝突' ELSE '老師衝堂' END AS conflict_type,
                  ca.id AS course_a_id, ca.name AS course_a, a.start_time AS a_start, a.end_time AS a_end,
                  cb.id AS course_b_id, cb.name AS course_b, b.start_time AS b_start, b.end_time AS b_end
           FROM course_sessions a
           JOIN course_sessions b
             ON a.id < b.id
            AND a.session_date = b.session_date
            AND a.start_time < b.end_time
            AND b.start_time < a.end_time
           JOIN courses ca ON ca.id = a.course_id
           JOIN courses cb ON cb.id = b.course_id
           JOIN rooms r ON r.id = a.room_id
           WHERE a.room_id = b.room_id
              OR ca.teacher_id = cb.teacher_id
           UNION ALL
           SELECT s.session_date, r.room_code, '和借用衝突',
                  c.id, c.name, s.start_time, s.end_time,
                  NULL, '借用：' || u.full_name || COALESCE('，' || b.purpose, ''), b.start_time, b.end_time
           FROM course_sessions s
           JOIN bookings b
             ON b.room_id = s.room_id
            AND b.booking_date = s.session_date
            AND b.start_time < s.end_time
            AND s.start_time < b.end_time
           JOIN courses c ON c.id = s.course_id
           JOIN rooms r ON r.id = s.room_id
           JOIN users u ON u.id = b.user_id
           WHERE b.status IN ('approved', 'checked_out')
             AND b.booking_date >= (now() AT TIME ZONE 'Asia/Taipei')::date
           ORDER BY session_date, a_start"""
    )
    return render(request, "course_schedule/conflicts.html", conflicts=await cur.fetchall())


# ---------- 學生選課（固定路徑，放在 /{course_id}/... 之前） ----------

@router.get("/enroll")
async def enroll_page(request: Request, user: LoginUser, db: DB, q: str = "", error: str | None = None):
    _require_student(user)
    await _ensure_enroll_table(db)
    q = q.strip()
    cur = await db.execute(
        """SELECT c.id, c.course_code, c.name, u.full_name AS teacher_name,
                  count(s.id) AS session_count,
                  min(s.session_date) AS first_date, max(s.session_date) AS last_date,
                  EXISTS (SELECT 1 FROM course_enrollments e
                          WHERE e.course_id = c.id AND e.student_id = %(uid)s) AS enrolled,
                  -- 和我已選的哪些課撞時間
                  (SELECT string_agg(DISTINCT c2.name, '、')
                     FROM course_enrollments e2
                     JOIN courses c2 ON c2.id = e2.course_id
                     JOIN course_sessions s2 ON s2.course_id = c2.id
                     JOIN course_sessions s1 ON s1.course_id = c.id AND s1.session_date = s2.session_date
                      AND s1.start_time < s2.end_time AND s2.start_time < s1.end_time
                    WHERE e2.student_id = %(uid)s AND c2.id <> c.id) AS clash
           FROM courses c
           JOIN users u ON u.id = c.teacher_id
           LEFT JOIN course_sessions s ON s.course_id = c.id
           WHERE %(q)s = '' OR c.name ILIKE %(like)s OR c.course_code ILIKE %(like)s
                 OR u.full_name ILIKE %(like)s
           GROUP BY c.id, u.full_name
           ORDER BY c.course_code""",
        {"uid": user["id"], "q": q, "like": f"%{q}%"},
    )
    return render(request, "course_schedule/enroll.html", q=q, error=error,
                  courses=await _add_slots(db, await cur.fetchall()))


@router.post("/enroll")
async def enroll_submit(request: Request, user: LoginUser, db: DB):
    _require_student(user)
    await _ensure_enroll_table(db)
    form = await request.form()
    added = 0
    for cid in form.getlist("course_ids"):
        if cid.isdigit():
            cur = await db.execute(
                """INSERT INTO course_enrollments (course_id, student_id)
                   SELECT id, %s FROM courses WHERE id = %s ON CONFLICT DO NOTHING""",
                (user["id"], int(cid)),
            )
            added += cur.rowcount
    if not added:
        return _redirect("/schedule/enroll", error="請先勾選要加入的課程")
    return _redirect(msg=f"已加入 {added} 門課")


# ---------- 新增課程（老師／管理員） ----------

@router.get("/new")
async def course_new_form(request: Request, user: LoginUser, db: DB):
    _forbid_student(user)
    rooms, teachers = await _form_options(db)
    return render(request, "course_schedule/form.html", course=None, form={}, rooms=rooms,
                  teachers=teachers, is_admin=user["role"] == ROLE_ADMIN, error=None)


@router.post("/new")
async def course_new(request: Request, user: LoginUser, db: DB,
                     course_code: str = Form(""), name: str = Form(""), room_id: int = Form(...),
                     weekday: int = Form(0), start_date: str = Form(""), end_date: str = Form(""),
                     start_time: str = Form(""), end_time: str = Form(""),
                     teacher_id: int | None = Form(None)):
    _forbid_student(user)
    is_admin = user["role"] == ROLE_ADMIN
    f, error = _parse_form(course_code, name, room_id, weekday, start_date, end_date, start_time, end_time)
    if not error and _count_weeks(f) == 0:
        error = "這段日期內沒有選定的星期，請調整日期或星期"
    if error:
        rooms, teachers = await _form_options(db)
        return render(request, "course_schedule/form.html", course=None, form=await request.form(),
                      rooms=rooms, teachers=teachers, is_admin=is_admin, error=error)
    owner_id = teacher_id if (is_admin and teacher_id) else user["id"]
    cur = await db.execute(
        """INSERT INTO courses (course_code, name, teacher_id, created_by)
           VALUES (%s, %s, %s, %s) RETURNING id""",
        (f["code"], f["name"], owner_id, user["id"]),
    )
    course_id = (await cur.fetchone())["id"]
    warn = await _create_sessions(db, course_id, f)
    return _redirect(msg=f"已新增「{f['name']}」，整學期共 {_count_weeks(f)} 堂", warn=warn)


# ---------- 修改課程 ----------

@router.get("/{course_id}/edit")
async def course_edit_form(course_id: int, request: Request, user: LoginUser, db: DB,
                           session_id: int | None = None):
    course = await _get_course_or_403(db, course_id, user)
    if session_id is not None:   # ?session_id=：只編輯單獨一堂
        cur = await db.execute(
            """SELECT id, room_id, session_date, start_time, end_time FROM course_sessions
               WHERE id = %s AND course_id = %s""",
            (session_id, course_id),
        )
        one = await cur.fetchone()
        if one is None:
            raise HTTPException(status_code=404, detail="找不到這一堂")
        rooms, teachers = await _form_options(db, course["teacher_id"])
        return render(request, "course_schedule/form.html", course=course, form=one, one_session=one,
                      rooms=rooms, teachers=teachers, is_admin=user["role"] == ROLE_ADMIN, error=None)
    form, adjusted = await _get_schedule(db, course_id)
    if form:   # 記住開啟頁面時的時段，送出時才知道使用者有沒有改
        form["original"] = _slot_key(form["room_id"], form["weekday"], form["start_date"],
                                     form["end_date"], form["start_time"], form["end_time"])
    rooms, teachers = await _form_options(db, course["teacher_id"])
    return render(request, "course_schedule/form.html", course=course, form=form, rooms=rooms,
                  teachers=teachers, is_admin=user["role"] == ROLE_ADMIN, error=None, adjusted=adjusted,
                  sessions=await _session_list(db, course_id))


@router.post("/{course_id}/edit")
async def course_edit(course_id: int, request: Request, user: LoginUser, db: DB,
                      course_code: str = Form(""), name: str = Form(""), room_id: int = Form(...),
                      weekday: int = Form(0), start_date: str = Form(""), end_date: str = Form(""),
                      start_time: str = Form(""), end_time: str = Form(""),
                      teacher_id: int | None = Form(None), original: str = Form(""),
                      session_date: str = Form(""), session_id: int | None = Form(None)):
    """儲存課程。時段有改就重排整學期；只改課名、課號或老師時，不動任何一堂。"""
    course = await _get_course_or_403(db, course_id, user)   # 老師只能改自己的，管理員全部
    if session_id is not None:   # 表單帶 session_id：只改單獨一堂，不動課程資料，也不動其他堂
        error = None
        try:
            day = date.fromisoformat(session_date)
            t1, t2 = time.fromisoformat(start_time), time.fromisoformat(end_time)
            if t2 <= t1:
                error = "結束時間必須晚於開始時間"
            elif t1 < CLASS_START or t2 > CLASS_END:
                error = HOURS_ERROR
        except ValueError:
            error = "日期或時間格式不正確"
        if error:
            rooms, teachers = await _form_options(db, course["teacher_id"])
            return render(request, "course_schedule/form.html", course=course, form=await request.form(),
                          one_session={"id": session_id}, rooms=rooms, teachers=teachers,
                          is_admin=user["role"] == ROLE_ADMIN, error=error)
        cur = await db.execute(
            """UPDATE course_sessions SET room_id = %s, session_date = %s, start_time = %s, end_time = %s
               WHERE id = %s AND course_id = %s RETURNING id""",
            (room_id, day, t1, t2, session_id, course_id),
        )
        if await cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="找不到這一堂")
        warn = 1 if await find_conflicts(db, room_id, day, t1, t2, exclude_source="course",
                                         exclude_id=session_id) else 0
        return _redirect(msg="已儲存這一堂的時段，其他堂沒有變動", warn=warn)
    is_admin = user["role"] == ROLE_ADMIN
    f, error = _parse_form(course_code, name, room_id, weekday, start_date, end_date, start_time, end_time)
    changed = False
    if not error:
        # 和「開啟頁面時」比，而不是和資料庫比：開著頁面的期間管理員可能拖曳過，
        # 這時只改課名就儲存，不能把拖曳後的新時段蓋回舊的
        changed = _slot_key(room_id, weekday, f["d1"], f["d2"], f["t1"], f["t2"]) != original
        old = original.split("|")
        if len(old) == 6 and old[1] != str(weekday) and old[2:4] == [str(f["d1"]), str(f["d2"])]:
            # 只換星期、沒改日期：頭尾日期移到同一週的新星期，堂數才不會變少
            f["d1"], f["d2"] = (d + timedelta(days=weekday - d.weekday()) for d in (f["d1"], f["d2"]))
        if changed and _count_weeks(f) == 0:   # 先擋下來，否則會刪光舊的堂卻沒有新的
            error = "這段日期內沒有選定的星期，請調整日期或星期"
    if error:
        rooms, teachers = await _form_options(db, course["teacher_id"])
        _, adjusted = await _get_schedule(db, course_id)
        return render(request, "course_schedule/form.html", course=course, form=await request.form(),
                      rooms=rooms, teachers=teachers, is_admin=is_admin, error=error, adjusted=adjusted,
                      sessions=await _session_list(db, course_id))
    owner_id = teacher_id if (is_admin and teacher_id) else course["teacher_id"]
    await db.execute(
        """UPDATE courses SET course_code = %s, name = %s, teacher_id = %s, updated_at = now()
           WHERE id = %s""",
        (f["code"], f["name"], owner_id, course_id),
    )
    warn, msg = 0, "已儲存課程資料，上課時段沒有變動"
    if changed:   # 刪除現有的每一堂，再依新設定重排整學期
        await db.execute("DELETE FROM course_sessions WHERE course_id = %s", (course_id,))
        warn = await _create_sessions(db, course_id, f)
        msg = f"已儲存，整學期 {_count_weeks(f)} 堂已更新"
    return _redirect(msg=msg, warn=warn)


# ---------- 刪除課程、退選 ----------

@router.post("/{course_id}/delete")
async def course_delete(course_id: int, user: LoginUser, db: DB):
    course = await _get_course_or_403(db, course_id, user)
    await db.execute("DELETE FROM course_sessions WHERE course_id = %s", (course_id,))
    await db.execute("DELETE FROM courses WHERE id = %s", (course_id,))
    return _redirect(msg=f"已刪除「{course['name']}」")


@router.post("/{course_id}/unenroll")
async def unenroll(course_id: int, user: LoginUser, db: DB):
    _require_student(user)
    await _ensure_enroll_table(db)
    await db.execute("DELETE FROM course_enrollments WHERE course_id = %s AND student_id = %s",
                     (course_id, user["id"]))
    return _redirect(msg="已退選")