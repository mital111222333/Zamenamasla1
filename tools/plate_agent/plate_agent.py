"""OilBook — распознавание госномера с IP-камеры для табло у входа.

Работает на компьютере точки: берёт видео с IP-камеры (Hikvision, Dahua и
любой другой с RTSP) по локальной сети, вырезает «зону номера», распознаёт
номер той же моделью, что и сканер в браузере, и отправляет его на табло
(/api/anpr/<токен>). Дальше — как со сканером на телефоне: приветствие на
телевизоре и карточка мастеру в панели. Видео никуда не отправляется, на
сервер уходит только текст номера.

    python plate_agent.py setup   — первая настройка (ссылка, камера, зона)
    python plate_agent.py         — работа (запускайте start.bat)
"""
import json
import math
import os
import re
import sys
import threading
import time
from urllib.parse import quote

# Два способа запуска: как раньше (python plate_agent.py) и одним файлом
# OilBookCamera.exe (PyInstaller). У exe модели лежат внутри файла, а настройки —
# в %APPDATA%\OilBook-camera, чтобы не зависеть от папки «Загрузки».
FROZEN = bool(getattr(sys, "frozen", False))
HERE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
BUNDLE = getattr(sys, "_MEIPASS", HERE)
DATA_DIR = os.path.join(os.environ.get("APPDATA") or HERE, "OilBook-camera") if FROZEN else HERE
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")


def _model_path(name):
    bundled = os.path.join(BUNDLE, name)
    return bundled if os.path.exists(bundled) else os.path.join(DATA_DIR, name)


MODEL_PATH = _model_path("plate_ocr_uz.onnx")
DET_PATH = _model_path("plate_det_384.onnx")    # «искатель» номера (вход 384, см. plate_engine)

# --- распознавание: то же, что в сканере в браузере (webapp.py, plateDecode) ---
ALPHA = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_"
RU_LET = "ABEKMHOPCTYX"
TEMPLATES = [
    ("DDLDDDLL", 0.0),    # UZ физлица:            01 A 123 BC
    ("DDDDDLLL", 0.0),    # UZ юрлица (и KG):      01 123 ABC
    ("DDLDDDD", 0.4),     # UZ старый 1996–2008:   23 G 8107
    ("DDLDDDDDD", 0.8),   # UZ иностранцы/фирмы:   01 H 123456
    ("RDDDRRDD", 0.6),    # RU:                    A 123 BC 77
    ("RDDDRRDDD", 0.6),   # RU:                    A 123 BC 777
    ("DDDLLLDD", 0.6),    # KZ:                    123 ABC 01
    ("DDDLLDD", 0.8),     # KZ:                    123 AB 01
    ("DDDDLLDD", 0.6),    # TJ:                    1234 AB 01
]
JUNK = 2.0
FREE_MARGIN = 3.0
CLASSES = {"D": list(range(10)), "L": list(range(10, 36)),
           "R": [ALPHA.index(c) for c in RU_LET], "A": list(range(36))}
NEG = -1e18


def decode(probs):
    """probs — 370 чисел (10 позиций × 37) или массив 10×37. Возвращает (номер, уверенность)."""
    flat = [float(x) for x in (probs.reshape(-1) if hasattr(probs, "reshape") else probs)]
    L = [[math.log(flat[k * 37 + j] + 1e-9) for j in range(37)] for k in range(10)]
    best = []
    for row in L:
        o = {}
        for c, idx in CLASSES.items():
            bj = idx[0]
            for j in idx:
                if row[j] > row[bj]:
                    bj = j
            o[c] = bj
        best.append(o)
    cand = None
    for tpl, prior in TEMPLATES:
        n = len(tpl)
        dp = [[NEG] * (n + 1) for _ in range(11)]
        bk = [[None] * (n + 1) for _ in range(11)]
        dp[0][0] = 0.0
        for i in range(10):
            for t in range(n + 1):
                s = dp[i][t]
                if s == NEG:
                    continue
                if t < n:
                    j = best[i][tpl[t]]; v = L[i][j]
                    if s + v > dp[i + 1][t + 1]:
                        dp[i + 1][t + 1] = s + v; bk[i + 1][t + 1] = (t, j, v)
                else:
                    v = L[i][36]
                    if s + v > dp[i + 1][t]:
                        dp[i + 1][t] = s + v; bk[i + 1][t] = (t, -2, v)
                jj = best[i]["A"]; vj = L[i][jj]
                if s + vj - JUNK > dp[i + 1][t]:
                    dp[i + 1][t] = s + vj - JUNK; bk[i + 1][t] = (t, -1, vj)
        sc = dp[10][n]
        if sc == NEG:
            continue
        out, raw, t = "", 0.0, n
        for i in range(10, 0, -1):
            pt, j, v = bk[i][t]
            raw += v
            if j >= 0:
                out = ALPHA[j] + out
            t = pt
        if tpl.startswith("DD") and out.startswith("00"):
            sc -= 4; raw -= 4
        sc -= prior
        if cand is None or sc > cand[0]:
            cand = (sc, raw, out)
    fs, fp = 0.0, ""
    for k in range(10):
        bj = 0
        for j in range(1, 37):
            if L[k][j] > L[k][bj]:
                bj = j
        fs += L[k][bj]
        if bj != 36:
            fp += ALPHA[bj]
    if len(fp) >= 4 and (cand is None or fs - FREE_MARGIN > cand[0]):
        return fp, math.exp(fs / 10)
    return cand[2], math.exp(cand[1] / 10)


_PRETTY = [
    (r"^([0-9]{2})([A-Z])([0-9]{3})([A-Z]{2})$", r"\1 \2 \3 \4"),
    (r"^([0-9]{2})([0-9]{3})([A-Z]{3})$", r"\1 \2 \3"),
    (r"^([0-9]{2})([A-Z])([0-9]{4})$", r"\1 \2 \3"),
    (r"^([0-9]{2})([A-Z])([0-9]{6})$", r"\1 \2 \3"),
    (r"^([A-Z])([0-9]{3})([A-Z]{2})([0-9]{2,3})$", r"\1 \2 \3 \4"),
    (r"^([0-9]{3})([A-Z]{2,3})([0-9]{2})$", r"\1 \2 \3"),
    (r"^([0-9]{4})([A-Z]{2})([0-9]{2})$", r"\1 \2 \3"),
]


def pretty(p):
    p = re.sub(r"[^A-Z0-9]", "", str(p or "").upper())
    for rx, f in _PRETTY:
        if re.match(rx, p):
            return re.sub(rx, f, p)
    return p


# Когда номер уверенный, когда отправлять и сколько не повторять — в plate_engine.py.


def parse_scanner_link(link):
    """Ссылка из «Моя точка» → (адрес сайта, токен табло). Подходит и ссылка
    для телевизора (/display/…): токен у них один и тот же."""
    m = re.match(r"^\s*(https?://[^/\s]+)/(?:scanner|display)/([A-Za-z0-9_\-]+)/?\s*$", link or "")
    return (m.group(1), m.group(2)) if m else (None, None)


def _channel_no(channel):
    try:
        n = int(str(channel).strip() or 1)
    except ValueError:
        n = 1
    return min(max(n, 1), 64)


def hikvision_rtsp(ip, user, password, channel=1):
    """channel — номер камеры (1 — сама камера или 1-й канал регистратора)."""
    ch = f"{_channel_no(channel)}01"
    return f"rtsp://{quote(user, safe='')}:{quote(password, safe='')}@{ip.strip()}:554/Streaming/Channels/{ch}"


def dahua_rtsp(ip, user, password, channel=1):
    return (f"rtsp://{quote(user, safe='')}:{quote(password, safe='')}@{ip.strip()}:554"
            f"/cam/realmonitor?channel={_channel_no(channel)}&subtype=0")


def rtsp_candidates(ip, user, password, channel=1):
    """«Avtomatik»: адреса видео у популярных камер, по очереди. Hikvision и
    HiLook (бюджетная марка Hikvision) — один и тот же адрес."""
    u, p, ip, ch = quote(user, safe=""), quote(password, safe=""), ip.strip(), _channel_no(channel)
    auth = f"{u}:{p}@" if user else ""
    return [
        ("hikvision", hikvision_rtsp(ip, user, password, ch)),
        ("dahua", dahua_rtsp(ip, user, password, ch)),
        ("hikvision-old", f"rtsp://{auth}{ip}:554/h264/ch{ch}/main/av_stream"),
        ("uniview", f"rtsp://{auth}{ip}:554/unicast/c{ch}/s0/live"),
        ("xmeye", f"rtsp://{ip}:554/user={u}&password={p}&channel={ch}&stream=0.sdp"),
        ("tp-link", f"rtsp://{auth}{ip}:554/stream1"),
        ("ezviz", f"rtsp://{auth}{ip}:554/h264/ch1/main/av_stream"),
        ("generic", f"rtsp://{auth}{ip}:554/live/ch00_0"),
    ]


def find_stream(ip, user, password, channel=1, timeout=7, stop=None):
    """Пробует адреса по очереди → (тип, rtsp, кадр) или (None, None, None)."""
    seen = set()
    for kind, url in rtsp_candidates(ip, user, password, channel):
        if url in seen or (stop and stop.is_set()):
            continue
        seen.add(url)
        frame = grab_one_frame(url, timeout=timeout)
        if frame is not None:
            return kind, url, frame
    return None, None, None


def local_subnet():
    """Адрес сети компьютера, например «192.168.1.» (без последнего числа)."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))     # пакеты не уходят — так Windows называет свой адрес
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return ip.rsplit(".", 1)[0] + "."


def _brand(ip):
    """Марка по веб-странице камеры (для подсказки в списке)."""
    import requests
    try:
        r = requests.get(f"http://{ip}/", timeout=1.5, allow_redirects=True)
        text = (r.text[:4000] + " " + " ".join(f"{k}:{v}" for k, v in r.headers.items())).lower()
    except Exception:   # noqa: BLE001
        return ""
    for key, name in (("hilook", "HiLook"), ("hikvision", "Hikvision"), ("doc/page/login", "Hikvision / HiLook"),
                      ("dahua", "Dahua"), ("uniview", "Uniview"), ("xmeye", "XMeye"), ("netsurveillance", "XMeye"),
                      ("tp-link", "TP-Link"), ("ezviz", "EZVIZ")):
        if key in text:
            return name
    return ""


def scan_cameras(subnet=None, port=554, timeout=0.4):
    """Камеры в сети точки: у кого открыт порт видео (RTSP, 554).
    → [(ip, марка)] за 2–5 секунд."""
    import socket
    from concurrent.futures import ThreadPoolExecutor
    subnet = subnet or local_subnet()
    if not subnet:
        return []

    def probe(i):
        ip = f"{subnet}{i}"
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                return ip
        except OSError:
            return None
    with ThreadPoolExecutor(max_workers=64) as ex:
        found = [ip for ip in ex.map(probe, range(1, 255)) if ip]
    with ThreadPoolExecutor(max_workers=8) as ex:
        brands = list(ex.map(_brand, found))
    return list(zip(found, brands))


def plate_size_verdict(px):
    """Подсказка при установке камеры: ширина номера в пикселях → (уровень, текст uz, текст ru)."""
    if not px:
        return ("none", "Raqam ko'rinmayapti — mashina kadrda bo'lsa, kamerani unga to'g'rilang",
                "Номер не виден — если машина в кадре, направьте камеру на неё")
    if px < 60:
        return ("bad", f"Raqam juda kichik ({px} px) — kamerani yaqinroq qo'ying yoki zoom qiling",
                f"Номер слишком мелкий ({px} px) — поставьте камеру ближе или увеличьте зум")
    if px < 90:
        return ("ok", f"Ishlaydi ({px} px). Yaxshiroq: 90 px dan katta",
                f"Работает ({px} px). Лучше — больше 90 px")
    return ("good", f"A'lo! Raqam {px} px — uzoqdan ham o'qiladi",
            f"Отлично! Номер {px} px — читается и издалека")


def hide_password(url):
    return re.sub(r"(rtsp://[^:/@]+:)[^@]*@", r"\1***@", url)


# RTSP по TCP (стабильнее по Wi-Fi), без буфера — кадр с минимальной задержкой
FFMPEG_OPTIONS = "rtsp_transport;tcp|fflags;nobuffer|flags;low_delay"

LOG_HOOK = None       # окно программы подставляет сюда свою функцию
STATE = {"connected": False}   # окно показывает по нему «камера на связи / нет»


def log(text):
    line = time.strftime("%H:%M:%S") + " " + text
    if LOG_HOOK:
        LOG_HOOK(line)
        return
    try:
        print(line, flush=True)
    except (OSError, ValueError, AttributeError):
        pass   # exe без консоли


# --- конфигурация ---
def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_config(cfg):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# --- модель распознавания: скачиваем один раз с сайта точки ---
def ensure_model(server):
    """Две модели, как у сканера в панели: «искатель» находит номер во всём
    кадре, вторая читает найденный номер."""
    import requests
    for path in (MODEL_PATH, DET_PATH):
        if os.path.exists(path) and os.path.getsize(path) > 100_000:
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        name = os.path.basename(path)
        log(f"Скачиваю модель {name}… / {name} modeli yuklanmoqda…")
        r = requests.get(server + "/ocr/v1/" + name, timeout=180)
        r.raise_for_status()
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(r.content)
        os.replace(tmp, path)
        log(f"Готово ({len(r.content) // 1024} КБ) / Tayyor")


def detect_plate(det, frame):
    """Самый уверенный номер во всём кадре (x1, y1, x2, y2) или None — для
    проверки при настройке. det — сессия ONNX «искателя»."""
    from plate_engine import Detector
    found = Detector(det)(frame)
    if not found:
        return None
    return max(found, key=lambda d: d[4])[:4]


def box_window(box, pad):
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    return (x1 - bw * pad[0], y1 - bh * pad[1], bw * (1 + 2 * pad[0]), bh * (1 + 2 * pad[1]))


# --- камера: отдельный поток всегда держит самый свежий кадр ---
class FrameReader(threading.Thread):
    """RTSP-поток буферизуется: если читать медленнее, чем камера отдаёт,
    кадры начинают отставать на секунды. Поэтому читаем без остановки в
    отдельном потоке и отдаём распознаванию только последний кадр."""

    def __init__(self, url, stop=None, quiet=False):
        super().__init__(daemon=True)
        self.url = url
        self.frame = None
        self.frame_no = 0
        self.lock = threading.Lock()
        self.connected = False
        self.stop = stop or threading.Event()
        self.quiet = quiet

    def run(self):
        import cv2
        while not self.stop.is_set():
            cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                self.connected = False
                if not self.quiet:
                    STATE["connected"] = False
                if self.quiet:
                    return
                log("Камера не отвечает — проверьте IP, логин и пароль. Повтор через 10 с… / "
                    "Kamera javob bermayapti — IP, login va parolni tekshiring.")
                self.stop.wait(10)
                continue
            self.connected = True
            if not self.quiet:
                STATE["connected"] = True
                log("Камера подключена / Kamera ulandi: " + hide_password(self.url))
            fails = 0
            while fails < 50 and not self.stop.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    fails += 1
                    time.sleep(0.1)
                    continue
                fails = 0
                with self.lock:
                    self.frame = frame
                    self.frame_no += 1
            cap.release()
            self.connected = False
            if not self.quiet:
                STATE["connected"] = False
            if self.stop.is_set():
                return
            log("Связь с камерой потеряна — переподключаюсь… / Kamera bilan aloqa uzildi — qayta ulanmoqda…")
            self.stop.wait(3)

    def latest(self):
        with self.lock:
            return self.frame, self.frame_no


def grab_one_frame(url, timeout=20):
    stop = threading.Event()
    reader = FrameReader(url, stop=stop, quiet=True)
    reader.start()
    end = time.time() + timeout
    try:
        while time.time() < end:
            frame, _ = reader.latest()
            if frame is not None:
                return frame
            if not reader.is_alive():
                return None
            time.sleep(0.2)
        return None
    finally:
        stop.set()


# --- первая настройка ---
def ask(prompt, default=None):
    suffix = f" [{default}]" if default else ""
    value = input(f"{prompt}{suffix}: ").strip()
    return value or (default or "")


def setup():
    cfg = load_config() or {}
    print()
    print("=== Настройка камеры для табло OilBook / OilBook tablosi uchun kamerani sozlash ===")
    print("1) Панель OilBook → «Моя точка» → «Табло у входа»: скопируйте ссылку для телефона (/scanner/…).")
    print("   OilBook paneli → «Mening nuqtam» → «Kirishdagi tablo»: telefon uchun havolani (/scanner/…) nusxalang.")
    while True:
        link = ask("Вставьте ссылку / Havolani joylang")
        server, token = parse_scanner_link(link)
        if server:
            break
        print("   Нужна ссылка вида / Havola shunday bo'lishi kerak: https://oilbook.uz/scanner/AbC123…")

    print()
    print("2) Какая камера? / Qaysi kamera?   1 — автоматически / avtomatik (Hikvision, HiLook, Dahua…)"
          "   2 — другая / boshqa (RTSP)")
    kind = ask("Номер варианта / Variant raqami", "1")
    if kind != "2":
        found = scan_cameras()
        if found:
            print("   Камеры в сети / Tarmoqdagi kameralar: " + ", ".join(f"{ip} {b}".strip() for ip, b in found))
        ip = ask("IP камеры / Kamera IP manzili", found[0][0] if found else "192.168.1.64")
        user = ask("Логин / Login", "admin")
        password = ask("Пароль / Parol")
        print()
        log("Подключаюсь к камере… / Kameraga ulanmoqda…")
        _, url, frame = find_stream(ip, user, password)
    else:
        url = ask("RTSP-адрес / RTSP manzil (rtsp://…)")
        print()
        log("Подключаюсь к камере (до 20 с)… / Kameraga ulanmoqda (20 soniyagacha)…")
        frame = grab_one_frame(url)
    if frame is None:
        print("Не удалось получить кадр с камеры. Проверьте IP, логин, пароль и что компьютер в той же сети.")
        print("Kameradan kadr olib bo'lmadi. IP, login, parolni va kompyuter shu tarmoqdaligini tekshiring.")
        sys.exit(1)

    # рамку больше не рисуем: номер в кадре находит «искатель» сам
    cfg.update({"server": server, "token": token, "rtsp": url})
    cfg.pop("zone", None)
    save_config(cfg)
    ensure_model(server)
    import onnxruntime as ort
    det = ort.InferenceSession(DET_PATH, providers=["CPUExecutionProvider"])
    box = detect_plate(det, frame)
    print()
    if box:
        plate_px = int(box[2] - box[0])
        _, uz, ru = plate_size_verdict(plate_px)
        print(ru + " / " + uz)
    else:
        print("Сейчас номера в кадре нет — это нормально, если машины нет. Рамку рисовать не нужно, номер найдётся сам.")
        print("Hozir kadrda raqam yo'q — mashina bo'lmasa, bu normal. Ramka chizish shart emas, raqam o'zi topiladi.")
    print()
    print("Готово! Теперь запустите start.bat. / Tayyor! Endi start.bat ni ishga tushiring.")


# --- работа ---
def crop_tensor(frame, win):
    import cv2
    import numpy as np
    h, w = frame.shape[:2]
    x, y, ww, wh = win
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(w, int(x + ww)), min(h, int(y + wh))
    if x1 - x0 < 4 or y1 - y0 < 2:
        return None
    crop = cv2.resize(frame[y0:y1, x0:x1], (128, 64), interpolation=cv2.INTER_LINEAR)
    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    return np.ascontiguousarray(rgb, dtype=np.uint8)[None, ...]


def send_plate(cfg, ev):
    """На сервер уходит номер и 2–3 запасных прочтения: сервер сверяет их с
    базой точки. Ответ: {"found": True/False, "name": "Akmal"}."""
    import requests
    body = {"plate": ev["plate"], "candidates": ev.get("candidates") or [ev["plate"]],
            "conf": ev.get("conf"), "source": "camera"}
    last = None
    for attempt in range(3):
        try:
            r = requests.post(f"{cfg['server']}/api/anpr/{cfg['token']}", json=body, timeout=8)
            r.raise_for_status()
            try:
                return r.json()
            except ValueError:
                return {}
        except Exception as e:   # noqa: BLE001 — интернет пропал: ещё раз чуть позже
            last = e
            time.sleep(1 + attempt * 2)
    raise last


def _sessions():
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2) - 1))
    so.inter_op_num_threads = 1
    ocr = ort.InferenceSession(MODEL_PATH, so, providers=["CPUExecutionProvider"])
    det = ort.InferenceSession(DET_PATH, so, providers=["CPUExecutionProvider"])
    return det, ocr


def keep_awake(on=True):
    """Ноутбук не засыпает, пока программа работает (экран гаснуть может)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:   # noqa: BLE001
        pass


HEARTBEAT = 60   # секунды: «я работаю» на сайт — в «Моя точка» видно, что камера на связи


def heartbeat(cfg, reader, stop):
    """Раз в минуту «я работаю» (/api/anpr/<токен>/ping): владелец в «Моя
    точка» видит «Камера работает» или «программа работает, камера не
    отвечает» — не выезжая на точку."""
    import requests
    for _ in range(30):   # сначала даём камере подключиться, иначе первый сигнал — «не отвечает»
        if reader.connected or stop.is_set():
            break
        time.sleep(1)
    while not stop.is_set():
        try:
            requests.post(f"{cfg['server']}/api/anpr/{cfg['token']}/ping",
                          json={"source": "ipcam", "camera": bool(reader.connected)}, timeout=10)
        except Exception:   # noqa: BLE001 — нет интернета: просто попробуем через минуту
            pass
        stop.wait(HEARTBEAT)


def run(cfg=None, stop=None, on_plate=None, on_frame=None):
    """Основной цикл. stop — threading.Event (окно программы останавливает им
    работу), on_plate(номер, ответ сервера) — после отправки номера на табло,
    on_frame(кадр, движок) — для окна «Проверка камеры»."""
    from plate_engine import PlateEngine
    stop = stop or threading.Event()
    cfg = cfg or load_config()
    if not cfg or not all(cfg.get(k) for k in ("server", "token", "rtsp")):
        print("Сначала настройка: запустите setup.bat / Avval sozlash: setup.bat ni ishga tushiring")
        sys.exit(1)
    ensure_model(cfg["server"])
    det, ocr = _sessions()
    engine = PlateEngine(det, ocr, decode)
    keep_awake(True)

    reader = FrameReader(cfg["rtsp"], stop=stop)
    reader.start()
    threading.Thread(target=heartbeat, args=(cfg, reader, stop), daemon=True).start()
    log("Жду машину… / Mashina kutilmoqda…")

    def deliver(ev):
        try:
            res = send_plate(cfg, ev) or {}
            who = res.get("name") or ("yangi mijoz / новый клиент" if res.get("found") is False else "")
            plate = pretty(res.get("plate") or ev["plate"])
            log(f"На табло / Tabloda: {plate}  ({round(ev['conf'] * 100)}%, "
                f"{ev['reads']} kadr, {ev['ms']} ms){'  — ' + who if who else ''}")
            if on_plate:
                on_plate(plate)
        except Exception as e:   # noqa: BLE001
            log(f"Не удалось отправить номер ({e}) — проверьте интернет / Internetni tekshiring")

    last_no = 0
    try:
        while not stop.is_set():
            frame, no = reader.latest()
            if frame is None or no == last_no:
                time.sleep(0.02)
                continue
            last_no = no
            events = engine.step(frame)
            if on_frame:
                on_frame(frame, engine)
            for ev in events:
                # отправка не задерживает распознавание следующих кадров
                threading.Thread(target=deliver, args=(ev,), daemon=True).start()
            if not engine.tracks:
                time.sleep(0.03)   # в кадре пусто — не грузим ноутбук
    finally:
        keep_awake(False)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    # RTSP по TCP: стабильнее по Wi-Fi и через роутеры, меньше «рассыпанных» кадров
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", FFMPEG_OPTIONS)
    try:
        if len(sys.argv) > 1 and sys.argv[1] == "setup":
            setup()
        else:
            run()
    except KeyboardInterrupt:
        print()
        log("Остановлено.")


if __name__ == "__main__":
    main()
