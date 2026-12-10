"""Движок камеры (tools/plate_agent/plate_engine.py) на синтетическом видео:
номер машины, которая въезжает, читается издалека и до остановки; стоящая
машина не шлётся повторно и не грузит ноутбук; без номера — тишина.
Нужны opencv и onnxruntime (есть в сборке OilBookCamera.exe); без них тест
пропускается."""
import os
import sys

import pytest

cv2 = pytest.importorskip("cv2")
ort = pytest.importorskip("onnxruntime")
np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
from PIL import ImageDraw, ImageFont  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "plate_agent"))
OCR = os.path.join(ROOT, "static", "ocr")
FONT = os.path.join(ROOT, "fonts", "DejaVuSans-Bold.ttf")


def plate_img(region, body):
    im = Image.new("RGB", (520, 112), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([2, 2, 517, 109], outline="black", width=5)
    d.line([(100, 6), (100, 106)], fill="black", width=4)
    f = ImageFont.truetype(FONT, 64)
    d.text((12, 20), region, font=f, fill="black")
    d.text((114, 20), body, font=f, fill="black")
    d.rectangle([458, 14, 506, 26], fill=(0, 150, 220))        # флажок UZ
    d.rectangle([458, 39, 506, 50], fill=(30, 160, 60))
    d.text((462, 58), "UZ", font=ImageFont.truetype(FONT, 30), fill=(0, 90, 200))
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)


def background():
    rng = np.random.default_rng(7)
    bg = cv2.GaussianBlur(rng.integers(20, 90, (1080, 1920, 3), dtype=np.uint8), (31, 31), 0)
    cv2.rectangle(bg, (0, 900), (1920, 1080), (70, 70, 75), -1)
    return bg


def scene(bg, plate, cx, cy, pw, blur=0, seed=0):
    f = bg.copy()
    ph = int(pw * 112 / 520)
    cw, ch = int(pw * 4.2), int(pw * 2.6)
    x0, y0 = int(cx - cw / 2), int(cy - ch * 0.55)
    cv2.rectangle(f, (x0, y0), (x0 + cw, y0 + ch), (90, 90, 100), -1)
    cv2.rectangle(f, (x0 + int(cw * .15), y0 + int(ch * .05)), (x0 + int(cw * .85), y0 + int(ch * .35)), (40, 50, 60), -1)
    for fx in (.15, .85):                                       # фары и бампер
        cv2.circle(f, (x0 + int(cw * fx), y0 + int(ch * .62)), int(pw * .28), (230, 230, 200), -1)
    cv2.rectangle(f, (x0 + int(cw * .2), y0 + int(ch * .48)), (x0 + int(cw * .8), y0 + int(ch * .56)), (30, 30, 30), -1)
    if plate is not None:
        p = cv2.resize(plate, (pw, ph), interpolation=cv2.INTER_AREA)
        f[int(cy - ph / 2):int(cy - ph / 2) + ph, int(cx - pw / 2):int(cx - pw / 2) + pw] = p
    if blur:
        k = np.zeros((blur, blur), np.float32)
        k[blur // 2, :] = 1.0 / blur
        f = cv2.filter2D(f, -1, k)
    rng = np.random.default_rng(seed)
    return np.clip(f.astype(np.int16) + rng.normal(0, 4, f.shape), 0, 255).astype(np.uint8)


@pytest.fixture(scope="module")
def engine_factory():
    import plate_agent as pa
    import plate_engine as pe
    det = ort.InferenceSession(os.path.join(OCR, "plate_det_384.onnx"), providers=["CPUExecutionProvider"])
    ocr = ort.InferenceSession(os.path.join(OCR, "plate_ocr_uz.onnx"), providers=["CPUExecutionProvider"])
    return lambda: pe.PlateEngine(det, ocr, pa.decode)


def drive(eng, bg, plate, t0=100.0, frames=24, blur=4):
    for j in range(4):
        eng.step(bg, now=t0 - 1 + j * 0.1)
    for i in range(frames):
        k = i / (frames - 1)
        pw = int(40 + 220 * k)
        f = scene(bg, plate, int(1100 - 200 * k), int(430 + 380 * k), pw, blur=blur if k < 0.9 else 0, seed=i)
        ev = eng.step(f, now=t0 + i * 0.1)
        if ev:
            return ev[0], pw
    return None, None


@pytest.mark.parametrize("region,body", [("01", "A 123 BC"), ("40", "S 450 LB"), ("30", "R 316 UZ")])
def test_moving_car_read_early_from_far(engine_factory, region, body):
    ev, pw = drive(engine_factory(), background(), plate_img(region, body))
    assert ev and ev["plate"] == (region + body).replace(" ", "")
    assert pw <= 130, f"номер прочитан слишком поздно (ширина {pw} px)"
    assert ev["early"] and ev["candidates"][0] == ev["plate"]


def test_parked_car_sent_once_and_light(engine_factory):
    eng, bg = engine_factory(), background()
    ev, _ = drive(eng, bg, plate_img("01", "A 123 BC"))
    assert ev
    parked = scene(bg, plate_img("01", "A 123 BC"), 900, 810, 260, seed=1)
    runs0, sent = eng.stats["det_runs"], []
    for i in range(100):                                 # 10 секунд стоит на яме
        sent += eng.step(parked, now=200.0 + i * 0.1)
    assert sent == []
    assert eng.stats["det_runs"] - runs0 <= 20           # ~раз в секунду, а не каждый кадр
    # отъехала и вернулась через минуту — повторно не шлём (тот же визит)
    for i in range(20):
        sent += eng.step(bg, now=215.0 + i * 0.1)
    ev2, _ = drive(eng, bg, plate_img("01", "A 123 BC"), t0=280.0)
    assert ev2 is None and sent == []


def test_no_plate_no_events(engine_factory):
    eng, bg = engine_factory(), background()
    out = []
    for i in range(30):
        k = i / 29
        out += eng.step(scene(bg, None, int(1100 - 200 * k), int(430 + 380 * k), int(40 + 220 * k), seed=i),
                        now=50.0 + i * 0.1)
    out += eng.step(bg, now=60.0)
    assert out == []


def test_idle_scene_is_cheap(engine_factory):
    eng, bg = engine_factory(), background()
    for i in range(100):                                 # 10 секунд пустого кадра
        eng.step(bg, now=10.0 + i * 0.1)
    assert eng.stats["det_runs"] <= 12 and eng.stats["ocr_runs"] == 0
