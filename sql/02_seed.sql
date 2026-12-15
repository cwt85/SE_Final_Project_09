-- =========================================================
-- 02_seed.sql：測試資料
-- 必須在 01_schema.sql 之後執行（資料表剛建好，id 會從 1 開始）
--
-- 日期都用「本週一」往後推算，所以不管哪天啟動，週曆上都看得到資料：
--   date_trunc('week', CURRENT_DATE)::date  → 本週一
--   ... + 1 → 週二，+ 2 → 週三 ...
--
-- 教室是管院的真實教室；帳號、借用單、課程是測試資料。
-- 教室資料參考 https://www.ibs.ncnu.edu.tw/index.php/resources/space-classroom
-- =========================================================

-- ---------- 帳號 ----------
-- crypt(明碼, gen_salt('bf')) 會產生 bcrypt 雜湊（$2a$...），
-- Python 端用 bcrypt.checkpw() 就能驗證
-- 測試帳號的密碼都是「帳號 + 123」，例如 admin / admin123
INSERT INTO users (username, password_hash, full_name, email, role, status) VALUES
('admin',    crypt('admin123',    gen_salt('bf')), '系統管理員', 'admin@example.com',    'admin',   'active'),   -- id 1
('teacher1', crypt('teacher1123', gen_salt('bf')), '王老師',     'teacher1@example.com', 'teacher', 'active'),   -- id 2
('teacher2', crypt('teacher2123', gen_salt('bf')), '李老師',     'teacher2@example.com', 'teacher', 'active'),   -- id 3
('student1', crypt('student1123', gen_salt('bf')), '陳同學',     'student1@example.com', 'user',    'active'),   -- id 4
('student2', crypt('student2123', gen_salt('bf')), '林同學',     'student2@example.com', 'user',    'active'),   -- id 5
('newbie',   crypt('newbie123',   gen_salt('bf')), '待審核同學', 'newbie@example.com',   'user',    'pending');  -- id 6：測試帳號審核

-- 已啟用的帳號補上「由 admin 審核」
UPDATE users SET approved_by = 1, approved_at = now() WHERE status = 'active';

-- ---------- 平面圖 ----------
INSERT INTO floor_plans (floor, image_url) VALUES
(1, '/static/space_query/floorplans/1F.png'),   -- id 1
(2, '/static/space_query/floorplans/2F.png'),   -- id 2
(3, '/static/space_query/floorplans/3F.png'),   -- id 3
(4, '/static/space_query/floorplans/4F.png');   -- id 4

-- ---------- 空間 ----------
INSERT INTO rooms (room_code, name, room_type, capacity, equipment, floor_plan_id, map_x, map_y, is_bookable) VALUES
-- 3F、4F：編號、名稱、位置依樓層導覽圖；查得到的容量與設備在後面「管院實際教室」補上
('M312', '一般教室 312',           'classroom', NULL, NULL,            3, 65.6, 39.3, TRUE),
('M328', '一般教室 328（觀餐系）', 'classroom', NULL, NULL,            3, 58.8, 89.2, TRUE),
('M329', '一般教室 329（經濟系）', 'classroom', NULL, NULL,            3, 54.3, 89.2, TRUE),
('M331', '一般教室 331（觀餐系）', 'classroom', NULL, NULL,            3, 49.8, 89.2, TRUE),
('M332', '一般教室 332（觀餐系）', 'classroom', NULL, NULL,            3, 45.3, 89.2, TRUE),
('M338', '觀餐系系辦公室',         'other',     NULL, NULL,            3, 26.4, 89.2, FALSE),  -- 不開放借用
('M339', '觀餐系會議室 339',       'meeting',   NULL, NULL,            3, 21.9, 89.2, TRUE),
('M371', '會議廳 371',             'meeting',   NULL, NULL,            3, 20.6, 34.2, TRUE),
('M427', '一般教室 427',           'classroom', NULL, NULL,            4, 58.8, 89.2, TRUE),
('M439', '資管系系辦',             'other',     NULL, NULL,            4, 23.1, 89.2, FALSE),  -- 不開放借用
('M441', '研討室 441（資管系）',   'meeting',   NULL, NULL,            4, 17.4, 85.8, TRUE),
('M443', '一般教室 443',           'classroom', NULL, NULL,            4, 13.0, 89.2, TRUE),
('M452', '會議室 452（財金系）',   'meeting',   NULL, NULL,            4,  6.3, 76.6, TRUE),
('M457', '一般教室 457',           'classroom', NULL, NULL,            4,  6.3, 50.5, TRUE);

-- ---------- 管院實際教室 ----------
-- 編號、人數、設備、管理單位取自國企系網站：https://www.ibs.ncnu.edu.tw/index.php/resources/space-classroom
-- 編號第一碼就是樓層（226 在 2 樓）；位置依樓層導覽圖。辦公室、研究室、默契咖啡不開放借用
INSERT INTO rooms (room_code, name, room_type, capacity, equipment, description,
  floor_plan_id, map_x, map_y, is_bookable) VALUES
('M112', '一般教室 112', 'classroom', 50, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管理學院辦公室',
  1, 65.6, 50.5, TRUE),
('M113', '一般教室 113（觀餐系）', 'classroom', 50, '黑板、冷氣、電扇、無線網路、投影機、布幕、智慧講桌', '管理單位：觀餐系辦公室',
  1, 65.6, 58.5, TRUE),
('M115', '一般教室 115', 'classroom', 50, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管理學院辦公室',
  1, 65.6, 66.5, TRUE),
('M203', '一般教室 203（資管系）', 'classroom', 40, '白板、冷氣、電扇、無線網路、投影機、布幕、智慧講桌', '管理單位：資管系辦公室',
  2, 55.9, 50.5, TRUE),
('M204', '一般教室 204（資管系）', 'classroom', 40, '白板、冷氣、電扇、無線網路、投影機、布幕、智慧講桌', '管理單位：資管系辦公室',
  2, 51.0, 50.5, TRUE),
('M206', '一般教室 206（國企系）', 'classroom', 40, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：國企系辦公室',
  2, 51.0, 39.7, TRUE),
('M207', '一般教室 207（國企系）', 'classroom', 40, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：國企系辦公室',
  2, 55.9, 39.7, TRUE),
('M210', '一般教室 210（經濟系）', 'classroom', 40, '黑板、冷氣、電扇、無線網路、投影機、布幕、智慧講桌', '管理單位：經濟系辦公室',
  2, 65.6, 39.3, TRUE),
('M212', '一般教室 212（財金系）', 'classroom', 40, '投影機、投影螢幕、無線麥克風、數位講桌', '管理單位：財金系辦公室',
  2, 65.6, 50.5, TRUE),
('M213', '個案教室 213', 'classroom', 50, '投影機、布幕、無線麥克風1支、擴大機', '管理單位：管理學院辦公室',
  2, 65.6, 58.5, TRUE),
('M215', '個案階梯教室 215', 'classroom', 100, '投影機、布幕2個、資訊講桌、無線麥克風2支', '管理單位：管理學院辦公室',
  2, 65.6, 70.5, TRUE),
('M217', '研討室 217（財金系）', 'meeting', 20, '投影機、移動式白板', '管理單位：財金系辦公室',
  2, 65.6, 81.2, TRUE),
('M226', '個案階梯教室 226', 'classroom', 80, '投影機、布幕、資訊講桌、無線麥克風1支、冷氣', '管理單位：管理學院辦公室',
  2, 55.3, 89.2, TRUE),
('M228', '個案階梯教室 228', 'classroom', 80, '投影機、布幕、資訊講桌、無線麥克風1支、冷氣、擴大機', '管理單位：管理學院辦公室',
  2, 48.9, 89.2, TRUE),
('M241', '個案階梯教室 241', 'classroom', 100, '投影機、布幕、資訊講桌、無線麥克風1支、冷氣', '管理單位：管理學院辦公室',
  2, 15.2, 89.2, TRUE),
('M255', '會議室 255', 'meeting', 30, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管院祕書',
  2, 6.3, 58.5, TRUE),
('M260', '會議廳 260', 'meeting', 120, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管理學院辦公室',
  2, 6.3, 31.1, TRUE),
('M268', '會議廳 268', 'meeting', 270, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管理學院辦公室',
  2, 20.6, 34.2, TRUE),
('M305', '一般教室 305', 'classroom', 30, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管理學院辦公室',
  3, 50.3, 50.5, TRUE),
('M316', '會議室 316（經濟系）', 'meeting', 10, '白板、冷氣、電扇、無線網路', '管理單位：經濟系辦公室',
  3, 65.6, 56.0, TRUE),
('M320', '研討室 320（經濟系）', 'meeting', 15, '黑板、冷氣、電扇、無線網路、投影機、布幕', '管理單位：經濟系辦公室',
  3, 65.6, 81.2, TRUE),
('M350', '國企系研討室 350', 'meeting', 20, '投影機、投影螢幕、無線網路、有線網路、玻璃白板、冷氣、電扇', '國企系使用，入內需脫鞋',
  3, 6.3, 81.2, TRUE),
('M352', '默契咖啡', 'other', 42, '咖啡機、冰箱、沙發', '管理單位：管院祕書',
  3, 6.3, 68.6, FALSE),
('M405', '國企系碩士生研究室 405', 'other', 12, NULL, '管理單位：國企系辦公室',
  4, 53.6, 37.4, FALSE),
('M406', '國企系碩士生研究室 406', 'other', 12, NULL, '管理單位：國企系辦公室',
  4, 56.6, 42.4, FALSE),
('M428', '國企系系學會辦公室', 'other', 14, NULL, '管理單位：國企系辦公室',
  4, 55.2, 91.8, FALSE),
('M429', '國企系主任辦公室', 'other', NULL, NULL, '管理單位：國企系辦公室',
  4, 53.4, 85.2, FALSE),
('M431', '國企系系辦公室', 'other', NULL, NULL, NULL,
  4, 48.7, 89.2, FALSE),
('M432', '國企系會議室 432', 'meeting', 20, '投影機、投影螢幕、無線網路、有線網路、玻璃白板、冷氣、電扇', '管理單位：國企系辦公室',
  4, 44.2, 89.2, TRUE),
('M451', '研討室 451（資管系）', 'meeting', 20, '移動式白板、冷氣、電扇、無線網路、投影機、布幕、智慧講桌', '管理單位：資管系辦公室',
  4, 8.0, 82.8, TRUE);

-- 上面已經建立的 3F、4F 教室，補上人數、設備、管理單位
UPDATE rooms r SET capacity = v.capacity, equipment = v.equipment, description = v.description
FROM (VALUES
  ('M312', 40, '白板、冷氣、電扇、無線網路、投影機、布幕、智慧講桌', '管理單位：管理學院辦公室'),
  ('M328', 20, '黑板、冷氣、電扇、無線網路、投影機、布幕、智慧講桌', '管理單位：觀餐系辦公室'),
  ('M329', 60, '黑板、冷氣、電扇、無線網路、投影機、布幕、智慧講桌', '管理單位：經濟系辦公室'),
  ('M331', 100, '黑板、冷氣、電扇、無線網路、投影機、布幕、智慧講桌', '管理單位：觀餐系辦公室'),
  ('M371', 250, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管理學院辦公室'),
  ('M427', 40, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管理學院辦公室'),
  ('M443', 50, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管理學院辦公室'),
  ('M457', 60, '投影機、投影螢幕、無線網路、白板、冷氣、電扇、有線麥克風', '管理單位：管理學院辦公室')
) AS v (room_code, capacity, equipment, description)
WHERE r.room_code = v.room_code;

-- 教室照片（來源見 space_query/static/photos/CREDITS.md），檔名是小寫的教室編號，例如 m226.jpg
UPDATE rooms SET photo_url = '/static/space_query/photos/' || lower(room_code) || '.jpg'
WHERE room_code IN (
  'M112', 'M113', 'M115', 'M203', 'M204', 'M206', 'M207', 'M210', 'M212', 'M213', 'M215', 
  'M217', 'M226', 'M228', 'M241', 'M255', 'M260', 'M268', 'M305', 'M312', 'M316', 
  'M320', 'M328', 'M329', 'M331', 'M350', 'M352', 'M371', 'M405', 'M406', 'M427', 
  'M428', 'M429', 'M431', 'M432', 'M443', 'M451', 'M457'
);

-- 360° 全景照片：示意圖，不是管院實景（來源見 space_query/static/panoramas/CREDITS.md），依用途共用五張
UPDATE rooms SET panorama_url = '/static/space_query/panoramas/demo-classroom.jpg'  -- 一般教室
WHERE room_code IN ('M112', 'M113', 'M115', 'M203', 'M204', 'M206', 'M207', 'M210', 'M212', 'M305', 'M312', 'M328', 'M329', 'M331', 'M332', 'M427', 'M443', 'M457');
UPDATE rooms SET panorama_url = '/static/space_query/panoramas/demo-lecture.jpg'  -- 階梯教室、會議廳
WHERE room_code IN ('M213', 'M215', 'M226', 'M228', 'M241', 'M260', 'M268', 'M371');
UPDATE rooms SET panorama_url = '/static/space_query/panoramas/demo-computer.jpg'  -- 有電腦的研究室
WHERE room_code IN ('M405', 'M406');
UPDATE rooms SET panorama_url = '/static/space_query/panoramas/demo-meeting.jpg'  -- 會議室、研討室
WHERE room_code IN ('M217', 'M255', 'M316', 'M320', 'M339', 'M350', 'M432', 'M441', 'M451', 'M452');
UPDATE rooms SET panorama_url = '/static/space_query/panoramas/demo-office.jpg'  -- 辦公室、休息室
WHERE room_code IN ('M338', 'M352', 'M428', 'M429', 'M431', 'M439');

-- ---------- 物品 ----------
INSERT INTO items (name, category, total_quantity, room_id) VALUES
('投影筆', 'device', 5, NULL),
('筆電',   'device', 3, NULL),
('延長線', 'other',  4, NULL);

-- 開放借用的教室各有一把鑰匙，例如「M112 鑰匙」
INSERT INTO items (name, category, total_quantity, room_id)
SELECT room_code || ' 鑰匙', 'key', 1, id FROM rooms WHERE is_bookable ORDER BY room_code;

-- ---------- 借用單：涵蓋每一種狀態 ----------
INSERT INTO bookings (user_id, room_id, booking_date, start_time, end_time, purpose, status,
                      review_comment, reviewed_by, reviewed_at,
                      checked_out_by, checked_out_at, returned_by, returned_at) VALUES
-- id 1：已核准（週一上午）
(4, (SELECT id FROM rooms WHERE room_code = 'M112'), date_trunc('week', CURRENT_DATE)::date + 0, '10:00', '12:00', '讀書會', 'approved',
 '請準時歸還鑰匙', 1, now(), NULL, NULL, NULL, NULL),
-- id 2：待審核（週二下午）
(4, (SELECT id FROM rooms WHERE room_code = 'M115'), date_trunc('week', CURRENT_DATE)::date + 1, '13:00', '15:00', '專題討論', 'pending',
 NULL, NULL, NULL, NULL, NULL, NULL, NULL),
-- id 3：已借出（週三晚上）
(5, (SELECT id FROM rooms WHERE room_code = 'M112'), date_trunc('week', CURRENT_DATE)::date + 2, '18:00', '20:00', '系學會會議', 'checked_out',
 NULL, 1, now(), 1, now(), NULL, NULL),
-- id 4：已歸還（上週）
(5, (SELECT id FROM rooms WHERE room_code = 'M226'), date_trunc('week', CURRENT_DATE)::date - 5, '09:00', '12:00', '程式工作坊', 'returned',
 NULL, 1, now(), 1, now(), 1, now()),
-- id 5：被退件（週四）
(4, (SELECT id FROM rooms WHERE room_code = 'M255'), date_trunc('week', CURRENT_DATE)::date + 3, '14:00', '16:00', '社團聚餐', 'rejected',
 '會議室不開放用餐活動', 1, now(), NULL, NULL, NULL, NULL);

-- 借用物品（一張單可以借多項）
INSERT INTO booking_items (booking_id, item_id, quantity)
SELECT v.booking_id, i.id, v.quantity
FROM (VALUES
  (1, 'M112 鑰匙', 1),   -- 讀書會
  (1, '投影筆',    1),
  (3, 'M112 鑰匙', 1),   -- 系學會會議
  (3, '筆電',      1),
  (3, '延長線',    2),
  (4, 'M226 鑰匙', 1)    -- 程式工作坊
) AS v (booking_id, item_name, quantity)
JOIN items i ON i.name = v.item_name;

-- ---------- 課程 ----------
INSERT INTO courses (course_code, name, teacher_id, created_by) VALUES
('IM301', '管理資訊系統', 2, 2),   -- id 1：王老師自己建立
('IM302', '資料庫系統',   3, 3),   -- id 2：李老師自己建立
('IM201', '程式設計',     3, 1),   -- id 3：管理員建立後指派給李老師
('IM202', '統計學',       2, 1);   -- id 4：管理員建立後指派給王老師

-- 上課時段：generate_series(0, 3) 產生 0,1,2,3 → 從本週起連續 4 週
-- 管理資訊系統：每週一 13:10-16:00 @ M112
INSERT INTO course_sessions (course_id, room_id, session_date, start_time, end_time)
SELECT 1, (SELECT id FROM rooms WHERE room_code = 'M112'), date_trunc('week', CURRENT_DATE)::date + 7 * w, '13:10', '16:00'
FROM generate_series(0, 3) AS w;

-- 資料庫系統：每週二 09:10-12:00 @ M226
INSERT INTO course_sessions (course_id, room_id, session_date, start_time, end_time)
SELECT 2, (SELECT id FROM rooms WHERE room_code = 'M226'), date_trunc('week', CURRENT_DATE)::date + 1 + 7 * w, '09:10', '12:00'
FROM generate_series(0, 3) AS w;

-- 刻意製造的衝突（給「衝突清單」功能測試用）：
-- 程式設計：本週一 14:10-17:00 @ M112 → 和「管理資訊系統」搶同一間教室（教室衝突）
INSERT INTO course_sessions (course_id, room_id, session_date, start_time, end_time) VALUES
(3, (SELECT id FROM rooms WHERE room_code = 'M112'), date_trunc('week', CURRENT_DATE)::date + 0, '14:10', '17:00');

-- 統計學：本週一 15:10-17:00 @ M115 → 王老師同時要上「管理資訊系統」（老師衝堂）
INSERT INTO course_sessions (course_id, room_id, session_date, start_time, end_time) VALUES
(4, (SELECT id FROM rooms WHERE room_code = 'M115'), date_trunc('week', CURRENT_DATE)::date + 0, '15:10', '17:00');
