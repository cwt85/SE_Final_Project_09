# 需求測試（unittest）

依照課程投影片的需求，逐項檢查三個模組與模組整合是否做到。

- 測試日期：2026-12-07（`unittest-rerun` 分支，commit `8da99e5`）
- 結果：**90 個測試，89 通過、1 失敗**
  - 唯一的失敗是資料問題（沒有教室設定全景照片），不用改程式，見下方「待修正」
- **視覺化報告：[report.html](report.html)**（用瀏覽器直接打開，可篩選「只看失敗」、搜尋、展開錯誤內容）
- 完整輸出：[test_results.txt](test_results.txt)（文字）、[test_results.xml](test_results.xml)（JUnit 格式，報告的資料來源）

### 和上一次（2026-12-04，commit `d312e76`，84 通過、6 失敗）比較

| 測試 | 上次 | 這次 | 說明 |
|---|---|---|---|
| `test_duplicate_code_rejected` | ❌ 500 | ✅ 通過 | commit `ebe0cd2` 在 `room_new` 的 `except UniqueViolation` 裡加上 `await db.rollback()` |
| `test_edit_to_duplicate_code_rejected` | ❌ 500 | ✅ 通過 | 同上，`room_edit` 也加上 `await db.rollback()` |
| `test_negative_capacity` | ❌ 500 | ✅ 通過 | commit `8da99e5` 後端檢查容量 ≥ 0 |
| `test_map_x_out_of_range` | ❌ 500 | ✅ 通過 | 同上，檢查座標在 0～100 |
| `test_map_x_not_number` | ❌ 500 | ✅ 通過 | 同上，座標不是數字時回表單錯誤 |
| `test_some_room_has_panorama` | ❌ | ❌ | 本地資料庫的 `panorama_url` 還是全部空的（見下方） |

## 已修正

### 1. 教室代號重複時出現 500 錯誤頁（commit `ebe0cd2`）

**原因**：`room_new`、`room_edit` 的 `INSERT`／`UPDATE` 撞到 UNIQUE 限制後，
PostgreSQL 會把整個交易標成「失敗」，之後在同一個交易裡的任何 SQL 都會被拒絕。
程式 `except UniqueViolation` 接住錯誤後，又執行 `SELECT ... FROM floor_plans` 來畫錯誤頁，
這一句就會丟出 `InFailedSqlTransaction` → 500。

**修法**：在 `except` 裡先 `await db.rollback()`，讓交易回到可用的狀態，再查平面圖。

```python
except UniqueViolation:
    await db.rollback()  # 交易已失敗，先復原才能繼續查詢
    error = f"空間代號「{form_data['room_code']}」已經存在，請使用其他代號！"
```

現在重複代號會回到表單，顯示 400 與「已經存在」／「已經有人使用」。

### 2. 容量、座標超出範圍時出現 500 錯誤頁（commit `8da99e5`）

| 測試 | 送出的值 | 修正前 | 修正後 |
|---|---|---|---|
| `test_negative_capacity` | `capacity=-1` | 500 | 400，「容納人數不可小於 0！」 |
| `test_map_x_out_of_range` | `map_x=150` | 500 | 400，「平面圖 X 座標必須介於 0 到 100 之間！」 |
| `test_map_x_not_number` | `map_x=abc` | 500 | 400，「平面圖 X 座標必須是數字！」 |

**原因**：瀏覽器表單有 `min`、`max`、`type="number"` 會先擋，但請求可以繞過瀏覽器直接送（開發者工具、程式）。
後端沒有檢查，就把值交給資料庫，撞到 `rooms` 的 CHECK 限制（`capacity >= 0`、`map_x BETWEEN 0 AND 100`）
或 `float("abc")` 直接出錯 → 500。

**修法**：新增 `_parse_room_numbers()`，`room_new` 和 `room_edit` 共用，在寫入資料庫之前檢查：

- 容量：可以不填；有填必須是 ≥ 0 的整數（參數改用字串接收，打錯字不會變成 FastAPI 的 422 JSON）
- X／Y 座標：可以不填；有填必須是 0～100 的數字（也排除 `nan`、`inf`）
- 平面圖 id：不是數字時回表單錯誤

不符合就回到表單、顯示錯誤訊息（400）。另外補測過：修改頁的同樣情況、容量 `1.5`、座標 `nan`／`inf`／`-0.01`／`101`，
以及邊界值（容量 0、座標 0 和 100 可以正常存檔），全部符合預期。

## 待修正（模組① 空間查詢）

### 🟡 沒有任何教室設定 360° 全景照片（資料，不用改程式）

| 測試 | 結果 |
|---|---|
| `test_some_room_has_panorama` | 本地資料庫的教室 `panorama_url` 全是空的（M101～M203 都是空值） |

`space_query/static/panoramas/` 裡已經有 `m101.jpg`、`m102.jpg`，但沒有教室指向它們，
**demo 時永遠看不到 360° 瀏覽**。用管理員登入 → 空間管理 → 編輯 M101，
全景照片網址填 `/static/space_query/panoramas/m101.jpg`（M102 同理）即可。
本地和雲端（Neon）是兩個不同的資料庫，**兩邊都要各設定一次**（測試只檢查本地）。

## 通過的需求

| 投影片需求 | 測試 |
|---|---|
| ① 管理員增刪修改教室；非管理員 403 | `test_1` `TestAdminCRUD`、`TestAdminPermission` |
| ① 不登入可瀏覽列表、詳細頁 | `test_1` `TestBrowseWithoutLogin` |
| ① 360° 全景（Pannellum）、平面圖標示位置 | `test_1` `test_pannellum_loaded`、`test_detail_shows_floor_plan_with_pin` |
| ② 登入才能使用；以週為單位列出借用狀況 | `test_2` `TestSeedAndLogin`、`TestWeeklyCalendar` |
| ② 預約：空間、日期、時段、多項物品；各種錯誤輸入被擋 | `test_2` `TestCreateBooking` |
| ② 時段衝突、物品數量不足 | `test_2` `TestConflicts` |
| ② 管理員審核通過／退件＋意見；同時核准只會成功一張 | `test_2` `TestReview` |
| ② 管理員登記借出、歸還 | `test_2` `TestCheckoutReturn` |
| ② 瀏覽借用紀錄 | `test_2` `TestRecords` |
| ③ 老師增刪改自己的課、只看到自己的課、不能動別人的課 | `test_3` `TestTeacherCourses` |
| ③ 管理員管理所有課程、指派老師 | `test_3` `TestAdminCourses` |
| ③ 週曆檢視、只有管理員能拖曳 | `test_3` `TestCalendar` |
| ③ 時間衝突清單（教室衝突／老師衝堂） | `test_3` `TestConflicts` |
| ③ 拖曳修改日期時間 | `test_3` `TestDragDrop` |
| 整合：登入統一、共用 DB、每人有 commit | `test_4` `TestUnifiedLogin`、`TestSharedDBAndRepo` |
| 整合：空間查詢 → 預約 | `test_4` `TestQueryBookingIntegration` |
| 整合：排課 ↔ 空間借用 | `test_4` `TestScheduleBookingIntegration` |

`test_0_unit.py` 是純函式的單元測試（時間解析、週範圍、週曆排版、排課表單檢查），不需要網站和資料庫。

## 怎麼執行

**只能用本地模式測試**：測試會真的新增、修改資料，`conftest.py` 會檢查資料庫是本地 Docker（port 5433），連到雲端會直接停止。

```bash
# 1. 啟動本地資料庫
docker compose up -d

# 2. （建議）先備份本地資料庫，測完可以完整還原
docker compose exec -T db pg_dump -U postgres -d ims -Fc > ../ims_before.dump   # 存到專案外，避免被 commit

# 3. 另開一個終端機啟動網站（port 8765），保持開著
uv run fastapi dev main.py --port 8765

# 4. 在專案根目錄執行測試（--with pytest：臨時加上 pytest，不會改到 pyproject.toml）
#    --junitxml 會把結果存成 XML，給下一步產生報告用
uv run --with pytest pytest unittest -v -p no:cacheprovider --junitxml=unittest/test_results.xml

# 5. 產生視覺化報告 unittest/report.html
uv run python unittest/make_report.py

# 只跑某個模組，例如空間查詢
uv run --with pytest pytest unittest/test_1_space_query.py -v -p no:cacheprovider
```

- 測試資料的事由、課名以「E2E測試」開頭，教室代號以「E2E-」開頭，**全部測完會自動刪除**。
- 排課模組在第一次開啟課程頁時會自動建立 `course_enrollments` 表，測試後會留著；
  要完全還原就執行：

  ```bash
  docker compose exec -T db psql -U postgres -d ims -c "DROP TABLE IF EXISTS course_enrollments"
  docker compose exec -T db pg_restore -U postgres -d ims --clean --if-exists --single-transaction < ../ims_before.dump
  ```

- 測試用的日期是「今天 + 200 天」之後的週一起算，不會和種子資料撞在一起。
- 在本地資料庫設定好全景照片後，重跑第 4、5 步，`test_some_room_has_panorama` 應該會變成通過，報告也會跟著更新。- **不要把 pytest 的輸出直接存成 `unittest/test_results.txt`**：pytest 預設會把 `test*.txt` 當成 doctest 測試檔來讀，
  一邊寫一邊被讀就會出現 `UnicodeDecodeError`。要存文字輸出，就先存到專案外面再複製進來。
- **網站每頁都 503、`docker compose up` 出現 `Ports are not available ... 5433 ... forbidden by its access permissions`**：
  Windows 開機時把 5433 附近的 port 保留給了 WinNAT（用 `netsh interface ipv4 show excludedportrange protocol=tcp` 可以看到，
  例如 `5433 5532`）。有兩種解法：
  1. 用系統管理員身分執行 `net stop winnat` 再 `net start winnat`，就會釋放保留的 port（Docker／WSL 網路會中斷幾秒）。
  2. 不想動系統設定的話，可以暫時換一個 port（`docker-compose.yml` 本來就支援 `DB_PORT`，`.env` 的設定也不會蓋掉環境變數）：

     ```bash
     DB_PORT=15433 docker compose up -d db
     # 網站和 pytest 的終端機都要先設定這個環境變數（把 .env 的 DATABASE_URL 的 5433 換成 15433）
     export DATABASE_URL=postgresql://postgres:<密碼>@localhost:15433/ims
     ```

     2026-12-07 這次測試就是用這個方法跑的（一樣是本地 Docker 資料庫）。測完執行 `docker compose up -d db`（不加 `DB_PORT`），就會換回 5433。
- 報告裡「待修正」的原因與修法寫在 `make_report.py` 的 `KNOWN_ISSUES`；之後有新的失敗沒列在裡面，報告只會顯示錯誤訊息。
