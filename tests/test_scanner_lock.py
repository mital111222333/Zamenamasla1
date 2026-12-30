"""Сканер у въезда (/scanner): прочитал номер один раз — фиксирует его,
пока машина не уедет из кадра. Включается переключателем scanner_lock
(сначала только пробные точки)."""
import json
import re
import shutil
import subprocess

import pytest

import database as db
import display
import features
import webapp


def _page(beta: bool, name: str) -> str:
    db.init_db()
    shop = db.create_shop(name, "pass12345", shop_name="Тест")
    db.set_shop_beta(shop["id"], beta)
    c = webapp.app.test_client()
    r = c.get("/scanner/" + shop["anpr_token"])
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_flag_on_for_all():
    assert features.FEATURES["scanner_lock"]["default"] == "all"


def test_lock_mode_respected():
    db.init_db()
    db.set_feature_mode("scanner_lock", "beta")
    on = _page(True, "scnlock_beta")
    off = _page(False, "scnlock_plain")
    db.set_feature_mode("scanner_lock", "all")
    assert "const LOCK_ON = true;" in _page(False, "scnlock_all")
    assert "const LOCK_ON = true;" in on
    assert "const LOCK_ON = false;" in off
    for page in (on, off):
        assert 'id="nextBtn"' in page and "function lockedTick" in page


def test_texts_both_languages():
    import i18n
    for lang in ("ru", "uz"):
        T = i18n.get_texts(lang)
        assert T["scn_locked"] and T["scn_next_btn"]


@pytest.mark.skipif(not shutil.which("node"), reason="нужен node")
def test_scanner_js_syntax(tmp_path):
    page = _page(True, "scnlock_js")
    scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
    f = tmp_path / "s.js"
    f.write_text("\n".join(scripts))
    subprocess.run(["node", "--check", str(f)], check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="нужен node")
def test_lock_logic_simulation(tmp_path):
    """Прогон логики фиксации в node с подставными прочтениями."""
    src = display.SCANNER_PAGE
    js = src[src.index("<script>") + 8: src.index("</script>")]
    js = js.replace("{{ t_json|safe }}", json.dumps({"scn_locked": "L", "scn_next_btn": "N", "scn_seeing": "S", "scn_nothing": "-"}))
    js = js.replace("{{ anpr_token|tojson }}", '"tok12345"')
    js = js.replace("{{ 'true' if lock_on else 'false' }}", "true")
    js = js.replace("{{ 'true' if kiosk else 'false' }}", "false")
    js = js.replace("/*__PLATE_DECODE_JS__*/", "")
    js = js[: js.index("(async function init()")]
    harness = """
const els = {};
function mk() { return { classList: { add(){}, remove(){}, toggle(){} }, style: {}, hidden: true, textContent: '', className: '' }; }
global.document = { getElementById: id => (els[id] = els[id] || mk()) };
global.localStorage = { getItem: () => null, setItem(){} };
let sent = [];
global.fetch = async (u, o) => { sent.push(JSON.parse(o.body).plate); return { ok: true }; };
function platePretty(p) { return p; }
function plateDecode() { return null; }
""" + js + """
const rd = (plate, conf) => ({ plate, conf, fmt: true });
let t = 1000;
function frame(reads) {
  const r = reads.length ? Object.assign({}, reads[0], { reads }) : null;
  if (S.locked) { lockedTick(r, t); return; }
  const p = instantPlate(r, t);
  if (p) { lockOn(p, t); send(p, [p]); }
}
const step = (n, reads) => { for (let i = 0; i < n; i++) { t += 60; frame(typeof reads === 'function' ? reads(i) : reads); } };
// 1) одно прочтение — ещё не отправляем; две рамки одного кадра согласны — сразу
frame([rd('40D303FA', 0.99)]);
if (sent.length !== 0 || S.locked) throw 'sent too early';
t += 60; frame([rd('40D303FA', 0.93), rd('40D303FA', 0.91)]);
if (!S.locked || S.locked.plate !== '40D303FA') throw 'not locked';
// 2) машина стоит, проценты прыгают, бывают ошибки в 1 символ — ничего не уходит
step(300, i => [rd(i % 7 ? '40D303FA' : '40D308FA', 0.4 + (i % 5) / 10)]);
if (!S.locked || S.locked.plate !== '40D303FA') throw 'lock lost';
// 3) машина уехала: мусор в кадре держать не должен; через 10 с ещё держим, через 15 с — отпускаем
step(170, [{ plate: 'XX', conf: 0.25, fmt: false }]);
if (!S.locked) throw 'unlocked before 15s';
step(90, []);
if (S.locked) throw 'not unlocked after 15s';
// 4) другая машина сразу за первой — принимается, не дожидаясь 15 с
t += 60; frame([rd('01A123BC', 0.99), rd('01A123BC', 0.97)]);
if (!S.locked || S.locked.plate !== '01A123BC') throw 'second not locked';
step(20, [rd('01A123BC', 0.8)]);
step(60, [rd('30B777CC', 0.95)]);
if (!S.locked || S.locked.plate !== '30B777CC') throw 'next car not taken';
// 5) кнопка «Следующая машина»
unlock();
if (S.locked || els.nextBtn.hidden !== true) throw 'button unlock';
setTimeout(() => { console.log(JSON.stringify(sent)); }, 10);
"""
    f = tmp_path / "sim.js"
    f.write_text(harness)
    out = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip()) == ["40D303FA", "01A123BC", "30B777CC"]
