# 需求測試（unittest）

依照課程投影片的需求，逐項檢查三個模組與模組整合是否做到。

- 測試日期：2026-12-04（`main` 分支，commit `d312e76`）
- 結果：**90 個測試，84 通過、6 失敗**，失敗全部在模組①空間查詢
  - 要修的只有 3 個（下方第 1、2 點）；另外 3 個是瀏覽器已經擋住的情況，列為低優先、可以不修
- **視覺化報告：[report.html](report.html)**（用瀏覽器直接打開，可篩選「只看失敗」、搜尋、展開錯誤內容）
- 完整輸出：[test_results.txt](test_results.txt)（文字）、[test_results.xml](test_results.xml)（JUnit 格式，報告的資料來源）

## 待修正（模組① 空間查詢，`space_query/`）

### 🔴 1. 教室代號重複時出現 500 錯誤頁（必修）

| 測試 | 操作 | 預期 | 實際 |
|---|---|---|---|
| `test_duplicate_code_rejected` | 管理員新增教室，代號填已存在的 `M101` | 400，顯示「已經存在」 | **500 Internal Server Error** |
| `test_edit_to_duplicate_code_rejected` | 管理員把 M102 的代號改成 `M101` | 400，顯示「已經有人使用」 | **500 Internal Server Error** |

**這是一般操作就會遇到的錯誤**（瀏覽器沒辦法事先知道代號重複）。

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

`room_edit` 也要做同樣的修改。

### 🟡 2. 沒有任何教室設定 360° 全景照片（資料，不用改程式）

| 測試 | 結果 |
|---|---|
| `test_some_room_has_panorama` | 本地與雲端（Neon）資料庫的教室 `panorama_url` 全是空的 |

`space_query/static/panoramas/` 裡已經有 `m101.jpg`、`m102.jpg`，但沒有教室指向它們，
**demo 時永遠看不到 360° 瀏覽**。用管理員登入 → 空間管理 → 編輯 M101，
全景照片網址填 `/static/space_query/panoramas/m101.jpg`（M102 同理）即可。

## 低優先（可以不修）

| 測試 | 送出的值 | 結果 | 為什麼不影響使用 |
|---|---|---|---|
| `test_negative_capacity` | `capacity=-1` | 500 | 表單有 `min="0"`，瀏覽器會提示「值必須大於或等於 0」，送不出去 |
| `test_map_x_out_of_range` | `map_x=150` | 500 | 表單有 `max="100"`，瀏覽器會擋下 |
| `test_map_x_not_number` | `map_x=abc` | 500 | 表單是 `type="number"`，打不進英文字 |

實際在瀏覽器測試過，這些值都送不出去。測試會失敗，是因為測試直接送 HTTP 請求、跳過了瀏覽器。
只有刻意繞過表單（開發者工具、程式直接送）才會遇到，而且只有管理員進得了這個頁面，
資料也會被資料庫的 CHECK 限制擋下、不會寫壞，所以不影響功能與 demo。

如果之後想讓後端更完整，再補上檢查：容量 ≥ 0、座標是 0～100 的數字，不符合就回表單顯示錯誤（400）。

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
- 修好第 1、2 點後重跑第 4、5 步，這 3 個失敗應該會變成通過，報告也會跟著更新（第 2 點要在本地資料庫也設定全景照片）。
  低優先的 3 個如果沒修，會維持失敗並列在報告的「低優先」區。
- 報告裡「待修正」的原因與修法寫在 `make_report.py` 的 `KNOWN_ISSUES`；之後有新的失敗沒列在裡面，報告只會顯示錯誤訊息。
