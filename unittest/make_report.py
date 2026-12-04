# make_report.py：把 pytest 的結果（JUnit XML）轉成視覺化的 report.html
#
# 用法（在專案根目錄）：
#   uv run --with pytest pytest unittest -p no:cacheprovider --junitxml=unittest/test_results.xml
#   uv run python unittest/make_report.py
#
# 只用 Python 內建模組；產生的 HTML 不連外部網站，離線也能打開。
import ast
import html
import subprocess
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
XML_PATH = HERE / "test_results.xml"
OUT_PATH = HERE / "report.html"

# 測試檔 → 顯示名稱（照投影片的模組順序）
MODULES = {
	"test_1_space_query": "① 空間查詢",
	"test_2_space_booking": "② 預約借用",
	"test_3_course_schedule": "③ 課程排課",
	"test_4_integration": "模組整合",
	"test_0_unit": "單元測試（純函式）",
}

# 已知失敗的說明：嚴重度、原因、修法（沒列到的失敗只顯示錯誤訊息）
# severity：critical = 必修（一般操作就會遇到）、warning = 建議修、
#           low = 低優先（瀏覽器表單已經擋住，只有繞過表單直接送請求才會發生）
BROWSER_BLOCKS = "瀏覽器表單（type=number、min、max）已經擋住，正常操作送不出這個值；只有繞過表單直接送請求才會發生，不影響功能與 demo。"
KNOWN_ISSUES = {
	"test_duplicate_code_rejected": ("critical", "新增教室時代號重複 → 500",
		"UniqueViolation 之後交易已失敗，又在同一個交易查 floor_plans → InFailedSqlTransaction。"
		"在 except 裡先 await db.rollback() 再查詢。"),
	"test_edit_to_duplicate_code_rejected": ("critical", "修改教室時代號重複 → 500",
		"同上，room_edit 的 except UniqueViolation 也要先 await db.rollback()。"),
	"test_negative_capacity": ("low", "容量 -1 → 500", BROWSER_BLOCKS),
	"test_map_x_out_of_range": ("low", "座標 150 → 500", BROWSER_BLOCKS),
	"test_map_x_not_number": ("low", "座標 abc → 500", BROWSER_BLOCKS),
	"test_some_room_has_panorama": ("warning", "沒有教室設定 360° 全景照片",
		"資料問題，不用改程式：管理員編輯 M101，全景照片網址填 /static/space_query/panoramas/m101.jpg（M102 同理）。"),
}
SEVERITY_LABEL = {"critical": "必修", "warning": "建議修", "low": "低優先"}
SEVERITY_ORDER = {"critical": 0, "warning": 1, "low": 2}
SEVERITY_ICON = {"critical": "⛔", "warning": "⚠", "low": "ℹ"}


def read_docstrings() -> dict[str, str]:
	"""用 ast 讀測試檔（不執行），取出 class 與函式的 docstring 當作「這個測試在驗證什麼」。"""
	docs = {}
	for path in HERE.glob("test_*.py"):
		tree = ast.parse(path.read_text(encoding="utf-8"))
		for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
			docs[f"{path.stem}.{cls.name}"] = ast.get_docstring(cls) or ""
			for fn in (n for n in cls.body if isinstance(n, ast.FunctionDef)):
				docs[f"{path.stem}.{cls.name}.{fn.name}"] = ast.get_docstring(fn) or ""
	return docs


def read_results():
	"""讀 JUnit XML，回傳每個測試的 (檔名, class, 函式, 狀態, 錯誤訊息, 詳細)。"""
	root = ET.parse(XML_PATH).getroot()
	suite = root if root.tag == "testsuite" else root.find("testsuite")
	cases = []
	for tc in suite.iter("testcase"):
		# classname 例如 "unittest.test_1_space_query.TestAdminCRUD"
		parts = tc.get("classname", "").split(".")
		file_stem, cls = parts[-2], parts[-1]
		status, message, detail = "passed", "", ""
		for tag in ("failure", "error"):
			node = tc.find(tag)
			if node is not None:
				status = "failed"
				message = node.get("message", "")
				detail = node.text or ""
		if tc.find("skipped") is not None:
			status = "skipped"
		cases.append({"file": file_stem, "cls": cls, "name": tc.get("name"),
		              "status": status, "message": message, "detail": detail,
		              "time": float(tc.get("time", 0))})
	return suite, cases


def git_commit() -> str:
	try:
		return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE.parent,
		                      capture_output=True, text=True).stdout.strip()
	except OSError:
		return "?"


def esc(s) -> str:
	return html.escape(str(s))


def status_badge(status: str) -> str:
	# 圖示 + 文字：狀態不只靠顏色表達（色盲、黑白列印也看得懂）
	icon, label = {"passed": ("✓", "通過"), "failed": ("✕", "失敗"), "skipped": ("–", "略過")}[status]
	return f'<span class="badge {status}"><span aria-hidden="true">{icon}</span> {label}</span>'


def build_html(suite, cases, docs) -> str:
	total = len(cases)
	passed = sum(c["status"] == "passed" for c in cases)
	failed = sum(c["status"] == "failed" for c in cases)
	rate = passed / total * 100 if total else 0

	# ---- 依模組 → class 分組 ----
	by_module = defaultdict(lambda: defaultdict(list))
	for c in cases:
		by_module[c["file"]][c["cls"]].append(c)
	order = [m for m in MODULES if m in by_module] + [m for m in by_module if m not in MODULES]

	# ---- KPI 列 ----
	kpis = f"""
	<div class="kpis">
	  <div class="tile"><div class="tile-label">測試總數</div><div class="tile-value">{total}</div></div>
	  <div class="tile"><div class="tile-label">通過</div><div class="tile-value">{passed}</div>
	    <div class="tile-note">{status_badge("passed")}</div></div>
	  <div class="tile"><div class="tile-label">失敗</div><div class="tile-value">{failed}</div>
	    <div class="tile-note">{status_badge("failed") if failed else status_badge("passed")}</div></div>
	  <div class="tile"><div class="tile-label">通過率</div><div class="tile-value">{rate:.1f}<span class="unit">%</span></div>
	    <div class="meter" role="img" aria-label="通過率 {rate:.1f}%"><div class="meter-fill" style="width:{rate:.2f}%"></div></div></div>
	</div>"""

	# ---- 各模組通過比例（meter list）----
	rows = []
	for m in order:
		ms = [c for group in by_module[m].values() for c in group]
		p = sum(c["status"] == "passed" for c in ms)
		f = sum(c["status"] == "failed" for c in ms)
		pct = p / len(ms) * 100
		fail_txt = f'<span class="fail-count">{status_badge("failed")} {f}</span>' if f else status_badge("passed")
		rows.append(f"""
		<a class="meter-row" href="#mod-{m}" data-tip="{esc(MODULES.get(m, m))}：通過 {p} / {len(ms)}（{pct:.0f}%），失敗 {f}">
		  <span class="meter-name">{esc(MODULES.get(m, m))}</span>
		  <span class="meter"><span class="meter-fill" style="width:{pct:.2f}%"></span></span>
		  <span class="meter-figure">{p} / {len(ms)}</span>
		  <span class="meter-status">{fail_txt}</span>
		</a>""")
	meters = f'<section><h2>各模組通過比例</h2><div class="meter-list">{"".join(rows)}</div></section>'

	# ---- 待修清單 ----
	def severity(c):
		return KNOWN_ISSUES.get(c["name"], ("warning",))[0]

	def todo_item(c):
		sev, title, fix = KNOWN_ISSUES.get(c["name"], ("warning", c["name"], ""))
		return f"""
		<li class="todo {sev}">
		  <div class="todo-head"><span class="sev {sev}"><span aria-hidden="true">{SEVERITY_ICON[sev]}</span> {SEVERITY_LABEL[sev]}</span>
		    <strong>{esc(title)}</strong><span class="where">{esc(MODULES.get(c["file"], c["file"]))}</span></div>
		  <div class="todo-test"><code>{esc(c["cls"])}.{esc(c["name"])}</code></div>
		  {f'<p class="todo-fix">{esc(fix)}</p>' if fix else ''}
		  <p class="todo-msg">{esc(c["message"].splitlines()[0] if c["message"] else "")}</p>
		</li>"""

	fails = sorted((c for c in cases if c["status"] == "failed"), key=lambda c: (SEVERITY_ORDER[severity(c)], c["file"]))
	must = [c for c in fails if severity(c) != "low"]   # 要修的
	low = [c for c in fails if severity(c) == "low"]     # 瀏覽器已擋，低優先
	if must:
		todo = f'<section><h2>待修正（{len(must)}）</h2><ol class="todo-list">{"".join(map(todo_item, must))}</ol></section>'
	else:
		todo = '<section><h2>待修正</h2><p class="all-good">' + status_badge("passed") + ' 沒有需要修正的問題</p></section>'
	if low:
		todo += (f'<section><h2>低優先（{len(low)}）</h2>'
		         '<p class="muted">測試失敗，但正常使用時瀏覽器已經擋下，不影響功能與 demo，可以不修。</p>'
		         f'<ol class="todo-list">{"".join(map(todo_item, low))}</ol></section>')

	# ---- 詳細結果（表格，可篩選）----
	blocks = []
	for m in order:
		groups = []
		for cls, items in by_module[m].items():
			trs = []
			for c in items:
				doc = docs.get(f'{c["file"]}.{cls}.{c["name"]}', "")
				detail = ""
				if c["status"] == "failed":
					detail = (f'<details><summary>錯誤內容</summary>'
					          f'<pre>{esc(c["detail"].strip()[-2500:])}</pre></details>')
				trs.append(f"""
				<tr class="case {c["status"]}" data-search="{esc((c["name"] + " " + doc + " " + cls).lower())}">
				  <td class="col-status">{status_badge(c["status"])}</td>
				  <td><code>{esc(c["name"])}</code>{f'<div class="doc">{esc(doc)}</div>' if doc else ''}{detail}</td>
				  <td class="col-time">{c["time"] * 1000:.0f} ms</td>
				</tr>""")
			cls_doc = docs.get(f'{m}.{cls}', "")
			n_fail = sum(c["status"] == "failed" for c in items)
			groups.append(f"""
			<div class="group">
			  <h4><code>{esc(cls)}</code>{f' <span class="req">{esc(cls_doc)}</span>' if cls_doc else ''}
			    <span class="group-count">{len(items) - n_fail}/{len(items)}</span></h4>
			  <table><thead><tr><th class="col-status">狀態</th><th>測試（驗證什麼）</th><th class="col-time">耗時</th></tr></thead>
			  <tbody>{"".join(trs)}</tbody></table>
			</div>""")
		blocks.append(f'<section class="module" id="mod-{m}"><h3>{esc(MODULES.get(m, m))}</h3>{"".join(groups)}</section>')

	filters = """
	<div class="filters" role="toolbar" aria-label="篩選">
	  <div class="seg" role="radiogroup">
	    <button type="button" data-filter="all" aria-pressed="true">全部</button>
	    <button type="button" data-filter="failed" aria-pressed="false">只看失敗</button>
	    <button type="button" data-filter="passed" aria-pressed="false">只看通過</button>
	  </div>
	  <input type="search" id="q" placeholder="搜尋測試名稱或說明…" aria-label="搜尋測試">
	  <span id="shown" class="muted"></span>
	</div>"""

	when = suite.get("timestamp", "")
	try:
		when = datetime.fromisoformat(when).strftime("%Y-%m-%d %H:%M")
	except ValueError:
		pass

	return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>需求測試報告</title>
<style>{CSS}</style>
</head>
<body>
<main class="viz-root">
  <header>
    <h1>需求測試報告</h1>
    <p class="muted">管院空間系統・依課程投影片需求逐項測試・執行時間 {esc(when)}・commit <code>{esc(git_commit())}</code>・耗時 {float(suite.get("time", 0)):.1f} 秒</p>
  </header>
  {kpis}
  {meters}
  {todo}
  <section>
    <h2>詳細結果</h2>
    {filters}
    {"".join(blocks)}
  </section>
  <footer class="muted">由 <code>unittest/make_report.py</code> 從 <code>test_results.xml</code> 產生。重新產生方式見 <code>unittest/README.md</code>。</footer>
</main>
<div id="tip" role="tooltip" hidden></div>
<script>{JS}</script>
</body>
</html>"""


CSS = """
.viz-root{color-scheme:light;
  --surface-0:#f6f6f4;--surface-1:#ffffff;--border:#e3e3e0;--grid:#ececea;
  --text-primary:#191919;--text-secondary:#666666;
  --series-1:#257de0;--track:#e6e6e3;
  --good:#0aac23;--good-ink:#0b7a1f;--critical:#dc3c3d;--critical-ink:#b42324;
  --warning:#fbb315;--warning-ink:#8a5a00;--critical-bg:#fdf0f0;--warning-bg:#fff7e3;--good-bg:#ecf8ee}
@media (prefers-color-scheme:dark){
  :root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;
  --surface-0:#111111;--surface-1:#191919;--border:#2e2e2e;--grid:#262626;
  --text-primary:#efefef;--text-secondary:#9c9c9c;
  --series-1:#338ced;--track:#2c2c2c;
  --good:#0aac23;--good-ink:#3fcf58;--critical:#dc3c3d;--critical-ink:#ff7b7b;
  --warning:#fbb315;--warning-ink:#fbb315;--critical-bg:#2a1616;--warning-bg:#2a2310;--good-bg:#12261a}}
*{box-sizing:border-box}
html,body{margin:0}
body{background:var(--surface-0)}
.viz-root{max-width:1100px;margin:0 auto;padding:28px 20px 60px;color:var(--text-primary);background:var(--surface-0);
  font:15px/1.6 system-ui,-apple-system,"Segoe UI","Microsoft JhengHei","PingFang TC","Noto Sans TC",sans-serif}
h1{font-size:26px;margin:0 0 4px}
h2{font-size:18px;margin:32px 0 12px}
h3{font-size:17px;margin:24px 0 8px;padding-top:8px;border-top:1px solid var(--border)}
h4{font-size:14px;margin:14px 0 6px;font-weight:600;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
code{font-family:ui-monospace,Consolas,monospace;font-size:.9em}
.muted{color:var(--text-secondary)}
/* KPI */
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-top:20px}
@media (max-width:720px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}}
.tile{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:14px 16px}
.tile-label{font-size:13px;color:var(--text-secondary)}
.tile-value{font-size:34px;font-weight:600;line-height:1.2;font-variant-numeric:tabular-nums}
.unit{font-size:18px;margin-left:2px;color:var(--text-secondary)}
.tile-note{margin-top:4px}
/* meter */
.meter{display:block;height:8px;background:var(--track);border-radius:4px;overflow:hidden;margin-top:8px}
.meter-fill{display:block;height:100%;background:var(--series-1);border-radius:4px}
.meter-list{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:6px 16px}
.meter-row{display:grid;grid-template-columns:170px 1fr 70px 110px;gap:14px;align-items:center;padding:10px 0;
  color:inherit;text-decoration:none;border-bottom:1px solid var(--grid)}
.meter-row:last-child{border-bottom:0}
.meter-row:hover .meter-name{text-decoration:underline}
.meter-row .meter{margin:0;height:10px}
.meter-figure{text-align:right;font-variant-numeric:tabular-nums}
@media (max-width:640px){.meter-row{grid-template-columns:1fr auto;}.meter-row .meter{grid-column:1/-1;order:3}}
/* badges：圖示 + 文字 */
.badge{display:inline-flex;align-items:center;gap:4px;font-size:12px;font-weight:600;padding:1px 8px;border-radius:999px;white-space:nowrap}
.badge.passed{color:var(--good-ink);background:var(--good-bg)}
.badge.failed{color:var(--critical-ink);background:var(--critical-bg)}
.badge.skipped{color:var(--text-secondary);background:var(--track)}
.fail-count{display:inline-flex;gap:4px;align-items:center;font-weight:600;color:var(--critical-ink)}
/* 待修 */
.todo-list{list-style:none;padding:0;margin:0;display:grid;gap:10px}
.todo{background:var(--surface-1);border:1px solid var(--border);border-left:4px solid var(--warning);border-radius:8px;padding:12px 16px}
.todo.critical{border-left-color:var(--critical)}
.todo-head{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.sev{font-size:12px;font-weight:700;padding:1px 8px;border-radius:999px}
.sev.critical{color:var(--critical-ink);background:var(--critical-bg)}
.sev.warning{color:var(--warning-ink);background:var(--warning-bg)}
.sev.low{color:var(--text-secondary);background:var(--track)}
.todo.low{border-left-color:var(--border)}
.where{margin-left:auto;font-size:13px;color:var(--text-secondary)}
.todo-test{font-size:13px;color:var(--text-secondary);margin-top:2px}
.todo-fix{margin:6px 0 0}
.todo-msg{margin:4px 0 0;font-size:13px;color:var(--text-secondary);font-family:ui-monospace,Consolas,monospace}
.all-good{font-size:16px}
/* 篩選 */
.filters{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:8px;position:sticky;top:0;
  background:var(--surface-0);padding:10px 0;z-index:2}
.seg{display:inline-flex;border:1px solid var(--border);border-radius:8px;overflow:hidden}
.seg button{border:0;background:var(--surface-1);color:var(--text-primary);padding:6px 14px;font:inherit;font-size:14px;cursor:pointer}
.seg button+button{border-left:1px solid var(--border)}
.seg button[aria-pressed="true"]{background:var(--series-1);color:#fff}
#q{flex:1;min-width:200px;padding:7px 12px;border:1px solid var(--border);border-radius:8px;background:var(--surface-1);color:var(--text-primary);font:inherit;font-size:14px}
/* 表格 */
.group{margin-bottom:14px}
.req{font-weight:400;color:var(--text-secondary)}
.group-count{margin-left:auto;font-weight:400;font-size:13px;color:var(--text-secondary);font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse;background:var(--surface-1);border:1px solid var(--border);border-radius:8px;overflow:hidden}
th,td{text-align:left;padding:8px 12px;border-bottom:1px solid var(--grid);vertical-align:top;font-size:14px}
th{font-size:12px;font-weight:600;color:var(--text-secondary);background:var(--surface-1)}
tr:last-child td{border-bottom:0}
tr.failed td{background:var(--critical-bg)}
.col-status{width:84px}
.col-time{width:80px;text-align:right;color:var(--text-secondary);font-variant-numeric:tabular-nums}
.doc{color:var(--text-secondary);font-size:13px;margin-top:2px}
details{margin-top:6px}
summary{cursor:pointer;font-size:13px;color:var(--critical-ink)}
pre{white-space:pre-wrap;word-break:break-all;font-size:12px;background:var(--surface-0);border:1px solid var(--border);border-radius:6px;padding:10px;max-height:320px;overflow:auto}
.hidden{display:none}
footer{margin-top:40px;font-size:13px}
/* tooltip */
#tip{position:fixed;pointer-events:none;background:var(--text-primary);color:var(--surface-1);font-size:13px;padding:6px 10px;border-radius:6px;z-index:10;max-width:320px}
@media (forced-colors:active){.meter-fill{background:Highlight}.badge,.sev{border:1px solid}}
@media print{.filters{display:none}details{display:block}}
"""

JS = """
// 篩選：全部／只看失敗／只看通過 ＋ 關鍵字
const rows = [...document.querySelectorAll('tr.case')];
const buttons = [...document.querySelectorAll('.seg button')];
const q = document.getElementById('q');
let mode = 'all';
function apply() {
  const kw = q.value.trim().toLowerCase();
  let shown = 0;
  for (const r of rows) {
    const ok = (mode === 'all' || r.classList.contains(mode)) && (!kw || r.dataset.search.includes(kw));
    r.classList.toggle('hidden', !ok);
    if (ok) shown++;
  }
  // 整組都被篩掉就把組標題也藏起來
  for (const g of document.querySelectorAll('.group')) {
    g.classList.toggle('hidden', !g.querySelector('tr.case:not(.hidden)'));
  }
  for (const m of document.querySelectorAll('.module')) {
    m.classList.toggle('hidden', !m.querySelector('.group:not(.hidden)'));
  }
  document.getElementById('shown').textContent = `顯示 ${shown} / ${rows.length} 個測試`;
}
buttons.forEach(b => b.addEventListener('click', () => {
  mode = b.dataset.filter;
  buttons.forEach(x => x.setAttribute('aria-pressed', String(x === b)));
  apply();
}));
q.addEventListener('input', apply);
apply();

// 模組通過比例的滑鼠提示
const tip = document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(el => {
  el.addEventListener('mousemove', e => {
    tip.textContent = el.dataset.tip;
    tip.hidden = false;
    tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + 'px';
    tip.style.top = (e.clientY + 16) + 'px';
  });
  el.addEventListener('mouseleave', () => { tip.hidden = true; });
});
"""


if __name__ == "__main__":
	suite, cases = read_results()
	OUT_PATH.write_text(build_html(suite, cases, read_docstrings()), encoding="utf-8")
	print(f"已產生 {OUT_PATH.name}：{len(cases)} 個測試")
