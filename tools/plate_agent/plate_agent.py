"""OilBook — распознавание госномера с IP-камеры для табло у входа.

Работает на компьютере точки: берёт видео с IP-камеры (Hikvision, Dahua и
любой другой с RTSP) по локальной сети, вырезает «зону номера», распознаёт
номер той же моделью, что и сканер в браузере, и отправляет его на табло
(/api/anpr/<токен>). Дальше — как со сканером на телефоне: приветствие на
телевизоре и карточка мастеру в панели. Видео никуда не отправляется, на
сервер уходит только текст номера.

Владельцу ничего не нужно знать про Python: OilBook-kamera.bat сам скачивает
маленький Python в эту папку, ставит компоненты и запускает программу. При
первом запуске программа сама ищет камеры в сети и спрашивает только пароль
камеры (адрес сайта и токен точки уже лежат в config.json из панели).

    python plate_agent.py setup   — настройка заново (Sozlash.bat)
    python plate_agent.py         — работа (OilBook-kamera.bat)
"""
import json
import math
import os
import re
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
MODEL_PATH = os.path.join(HERE, "plate_ocr_uz.onnx")
DET_PATH = os.path.join(HERE, "plate_det_s256.onnx")   # «искатель» номера во всём кадре
DET = 256
DET_MIN = 0.4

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


MIN_CONF = 0.6        # кадр учитываем при такой уверенности
NEED_HITS = 2         # два одинаковых прочтения подряд — и номер на табло
INSTANT_CONF = 0.95   # при такой уверенности хватает одного кадра
HIT_WINDOW = 2.0      # секунды: прочтения должны идти подряд
RESEND = 90           # секунды: тот же номер повторно на табло не шлём
FRAME_PAUSE = 0.1     # секунды между кадрами
# Окна поиска номера вокруг зоны — как рамка сканера в панели: ширина = ширина
# номера, высота = ширина / 3.2 (запас сверху и снизу). Плюс рамки крупнее,
# мельче и со сдвигом — машина не всегда встаёт точно в одно место.
WIN_SCALES = (1.0, 1.3, 0.8)
WIN_SHIFTS = (0.0, -0.25, 0.25)
WIN_INSETS = ((0.0, 0.0), (0.06, 0.14))
LOCK_MISSES = 15      # столько кадров подряд без номера — отпускаем «удачную» рамку


HEARTBEAT = 60        # секунды: «я работаю» на сайт — владелец видит в панели, что камера жива


def parse_scanner_link(link):
    """Любая ссылка табло из «Моя точка» (/scanner/, /display/, /kiosk/) →
    (адрес сайта, токен табло)."""
    m = re.match(r"^\s*(https?://[^/\s]+)/(?:scanner|display|kiosk)/([A-Za-z0-9_\-]+)/?\s*$", link or "")
    return (m.group(1), m.group(2)) if m else (None, None)


def hikvision_rtsp(ip, user, password, channel="101"):
    return f"rtsp://{quote(user, safe='')}:{quote(password, safe='')}@{ip}:554/Streaming/Channels/{channel}"


def dahua_rtsp(ip, user, password, channel=1):
    return f"rtsp://{quote(user, safe='')}:{quote(password, safe='')}@{ip}:554/cam/realmonitor?channel={channel}&subtype=0"


HIK_MARKERS = ("hikvision", "hiwatch", "app-webs", "dnvrs-webs", "doc/page/login.asp", "/doc/index.html", "/isapi/")
DAHUA_MARKERS = ("dahua", "rpc2_login", "web service", "imou", "/rpc2")


def camera_brand(ip):
    """Фирма камеры по её веб-странице (без пароля): "hik", "dahua" или None.
    Нужна, чтобы с неверным паролем не перебирать много адресов: Hikvision
    после нескольких неверных паролей блокирует вход на 30 минут."""
    import requests
    try:
        r = requests.get(f"http://{ip}/", timeout=3, allow_redirects=True)
        text = (" ".join(f"{k}: {v}" for k, v in r.headers.items()) + " " + r.url + " " + r.text[:20000]).lower()
    except Exception:
        return None
    if any(m in text for m in HIK_MARKERS):
        return "hik"
    if any(m in text for m in DAHUA_MARKERS):
        return "dahua"
    return None


BRAND_NAMES = {"hik": "Hikvision / HiWatch", "dahua": "Dahua / Imou"}


def rtsp_candidates(ip, user, password, channel=1, brand=None):
    """Какой фирмы камера — не спрашиваем. Фирма известна — один-два адреса
    её видео; неизвестна — пробуем адреса самых частых фирм по очереди
    (Hikvision/HiWatch, Dahua/Imou, старые Hikvision, общие варианты)."""
    u, pw = quote(user, safe=""), quote(password, safe="")
    base = f"rtsp://{u}:{pw}@{ip}:554"
    if brand == "hik":
        return [hikvision_rtsp(ip, user, password, f"{channel}01"), f"{base}/h264/ch{channel}/main/av_stream"]
    if brand == "dahua":
        return [dahua_rtsp(ip, user, password, channel)]
    return [
        hikvision_rtsp(ip, user, password, f"{channel}01"),
        dahua_rtsp(ip, user, password, channel),
        f"{base}/h264/ch{channel}/main/av_stream",
        f"{base}/Streaming/Channels/{channel}",
        f"{base}/live/ch{channel - 1}",
        f"{base}/stream1",
        f"{base}/11",
        f"{base}/",
    ]


def local_networks():
    """Сети, в которых этот компьютер (192.168.1.x и т.п.) — там и ищем камеры."""
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))   # пакет не отправляется — только узнаём свой адрес
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            ips.add(ip)
    except OSError:
        pass
    nets = []
    for ip in sorted(ips):
        if ip.startswith(("127.", "169.254.")):
            continue
        net = ip.rsplit(".", 1)[0]
        if net not in nets:
            nets.append(net)
    return nets


def find_cameras():
    """Адреса в локальной сети, где открыт порт видео 554 (RTSP), — это
    камеры и видеорегистраторы. Занимает несколько секунд."""
    def probe(ip):
        try:
            with socket.create_connection((ip, 554), timeout=0.6):
                return ip
        except OSError:
            return None
    targets = [f"{net}.{i}" for net in local_networks() for i in range(1, 255)]
    if not targets:
        return []
    with ThreadPoolExecutor(max_workers=128) as pool:
        found = [ip for ip in pool.map(probe, targets) if ip]
    return sorted(found, key=lambda a: tuple(int(x) for x in a.split(".")))


def hide_password(url):
    return re.sub(r"(rtsp://[^:/@]+:)[^@]*@", r"\1***@", url)


def log(text):
    print(time.strftime("%H:%M:%S"), text, flush=True)


# --- конфигурация ---
def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_config(cfg):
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
    """«Искатель»: весь кадр вписан в квадрат 256×256 с серыми полями →
    самый уверенный и крупный номер в пикселях кадра (x1, y1, x2, y2) или None."""
    import cv2
    import numpy as np
    h, w = frame.shape[:2]
    r = min(DET / w, DET / h)
    nw, nh = int(round(w * r)), int(round(h * r))
    dx, dy = (DET - nw) // 2, (DET - nh) // 2
    canvas = np.full((DET, DET, 3), 114, dtype=np.uint8)
    canvas[dy:dy + nh, dx:dx + nw] = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)
    x = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32).transpose(2, 0, 1)[None] / 255.0
    rows = det.run(None, {det.get_inputs()[0].name: x})[0].reshape(-1, 7)
    best, best_rank = None, 0.0
    for row in rows:
        score = float(row[6])
        if score < DET_MIN:
            continue
        x1, y1 = (row[1] - dx) / r, (row[2] - dy) / r
        x2, y2 = (row[3] - dx) / r, (row[4] - dy) / r
        if x2 - x1 < 12 or y2 - y1 < 5:
            continue
        rank = score + min((x2 - x1) * (y2 - y1) / (w * h) * 4, 0.15)
        if rank > best_rank:
            best, best_rank = (x1, y1, x2, y2), rank
    return best


def box_window(box, pad):
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    return (x1 - bw * pad[0], y1 - bh * pad[1], bw * (1 + 2 * pad[0]), bh * (1 + 2 * pad[1]))


# --- камера: отдельный поток всегда держит самый свежий кадр ---
class FrameReader(threading.Thread):
    """RTSP-поток буферизуется: если читать медленнее, чем камера отдаёт,
    кадры начинают отставать на секунды. Поэтому читаем без остановки в
    отдельном потоке и отдаём распознаванию только последний кадр."""

    def __init__(self, url):
        super().__init__(daemon=True)
        self.url = url
        self.frame = None
        self.frame_no = 0
        self.lock = threading.Lock()
        self.connected = False

    def run(self):
        import cv2
        while True:
            cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                self.connected = False
                log("Kamera javob bermayapti — quvvat va kabelni tekshiring, 10 soniyadan keyin qayta… / Камера не отвечает, повтор через 10 с")
                time.sleep(10)
                continue
            self.connected = True
            log("Kamera ulandi / Камера подключена: " + hide_password(self.url))
            fails = 0
            while fails < 50:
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
            log("Kamera bilan aloqa uzildi — qayta ulanmoqda… / Связь с камерой потеряна — переподключаюсь…")
            time.sleep(3)

    def latest(self):
        with self.lock:
            return self.frame, self.frame_no


def grab_one_frame(url, timeout=10):
    """Один кадр с камеры или None (неверный пароль/адрес, RTSP выключен)."""
    import cv2
    params = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout * 1000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout * 1000]
    try:
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, params)
    except (TypeError, cv2.error):   # старый OpenCV без параметров
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
    try:
        if not cap.isOpened():
            return None
        end = time.time() + timeout
        while time.time() < end:
            ok, frame = cap.read()
            if ok and frame is not None:
                return frame
        return None
    finally:
        cap.release()


def show_preview(frame, box):
    """Окно «что видит камера» — владелец сразу видит, туда ли она смотрит.
    Номер, если он есть в кадре, обведён зелёной рамкой."""
    try:
        import cv2
        img = frame.copy()
        if box:
            x1, y1, x2, y2 = (int(v) for v in box)
            cv2.rectangle(img, (x1, y1), (x2, y2), (0, 220, 0), 3)
        h, w = img.shape[:2]
        k = min(1.0, 1000 / max(w, 1))
        if k < 1:
            img = cv2.resize(img, (int(w * k), int(h * k)))
        title = "OilBook - kamera (oynani yoping / any key)"
        cv2.imshow(title, img)
        cv2.waitKey(12000)
        cv2.destroyAllWindows()
    except Exception:
        pass


def install_autostart():
    """Программа запускается сама при включении компьютера: в папку
    «Автозагрузка» Windows кладём маленький .bat, который открывает
    OilBook-kamera.bat свёрнутым."""
    if os.name != "nt":
        return False
    startup = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu",
                           "Programs", "Startup")
    main_bat = os.path.join(HERE, "OilBook-kamera.bat")
    if not os.path.isdir(startup) or not os.path.exists(main_bat):
        return False
    try:
        with open(os.path.join(startup, "OilBook-kamera.bat"), "w", encoding="utf-8", newline="") as f:
            f.write(f'@echo off\r\nstart "OilBook kamera" /min "{main_bat}"\r\n')
        return True
    except OSError:
        return False


def heartbeat(cfg, reader):
    """Раз в минуту «я работаю» — в «Моя точка» видно, что камера на связи."""
    import requests
    for _ in range(30):   # сначала даём камере подключиться (до 30 с), иначе первый сигнал — «камера не отвечает»
        if reader.connected:
            break
        time.sleep(1)
    while True:
        try:
            requests.post(f"{cfg['server']}/api/anpr/{cfg['token']}/ping",
                          json={"source": "ipcam", "camera": bool(reader.connected)}, timeout=10)
        except Exception:
            pass
        time.sleep(HEARTBEAT)


# --- первая настройка ---
def ask(prompt, default=None):
    suffix = f" [{default}]" if default else ""
    value = input(f"{prompt}{suffix}: ").strip()
    return value or (default or "")


def setup():
    cfg = load_config() or {}
    print()
    print("=" * 64)
    print("  OilBook — kamerani tabloga ulash / подключение камеры к табло")
    print("=" * 64)
    server, token = cfg.get("server"), cfg.get("token")
    if not (server and token):
        # архив скачан не из панели (или старый) — нужна ссылка табло
        print("Panel → «Mening nuqtam» → «Kirishdagi tablo»: istalgan havolani nusxalang.")
        print("Панель → «Моя точка» → «Табло у входа»: скопируйте любую ссылку.")
        while True:
            server, token = parse_scanner_link(ask("Havola / Ссылка"))
            if server:
                break
            print("   Masalan / Например: https://oilbook.uz/scanner/AbC123…")
        cfg.update({"server": server, "token": token})
        save_config(cfg)

    url, frame = None, None
    while frame is None:
        print()
        log("Tarmoqda kameralar qidirilmoqda… / Ищу камеры в сети…")
        cams = find_cameras()
        brands = {}
        if cams:
            with ThreadPoolExecutor(max_workers=16) as pool:
                brands = dict(zip(cams, pool.map(camera_brand, cams)))
            print("Topilgan kameralar / Найдены камеры:")
            for n, ip in enumerate(cams, 1):
                name = BRAND_NAMES.get(brands.get(ip), "")
                print(f"   {n}) {ip}" + (f"  — {name}" if name else ""))
            print("Kerakli kamera raqamini yoki IP manzilini yozing (Enter — 1).")
            print("Введите номер камеры из списка или её IP (Enter — 1).")
            pick = ask("Kamera / Камера", "1")
            ip = cams[int(pick) - 1] if pick.isdigit() and 1 <= int(pick) <= len(cams) else pick
        else:
            print("Kamera topilmadi. Kamera va kompyuter bitta routerga ulanganini tekshiring.")
            print("Камера не найдена. Проверьте, что камера и компьютер подключены к одному роутеру.")
            print("IP manzilni bilsangiz, yozing (masalan 192.168.1.64) yoki Enter — qayta qidirish.")
            ip = ask("IP")
            if not ip:
                continue
        if ip.lower().startswith("rtsp://"):
            candidates = [ip]
        else:
            user = ask("Login", "admin")
            password = ask("Kamera paroli / Пароль камеры")
            ch = ask("Kanal (registrator bo'lsa; kamera — Enter) / Канал (для регистратора)", "1")
            ch = int(ch) if ch.isdigit() and int(ch) > 0 else 1
            ip = ip.strip()
            brand = brands.get(ip) if ip in brands else camera_brand(ip)
            candidates = rtsp_candidates(ip, user, password, ch, brand)
        log("Kameraga ulanmoqda… / Подключаюсь к камере…")
        for cand in candidates:
            frame = grab_one_frame(cand, timeout=8)
            if frame is not None:
                url = cand
                break
        if frame is None:
            print()
            print("Kameradan video olib bo'lmadi. Ko'pincha sabab — parol noto'g'ri.")
            print("Parolni tekshiring: kompyuter brauzerida kamera IP manzilini oching va shu login/parol bilan kiring.")
            print("Видео с камеры не получено. Чаще всего — неверный пароль: откройте IP камеры")
            print("в браузере и войдите тем же логином/паролем. Пробуем ещё раз.")

    cfg.update({"rtsp": url})
    cfg.pop("zone", None)   # рамку не рисуем: номер находит «искатель» сам
    save_config(cfg)
    log("Kamera ulandi / Камера подключена: " + hide_password(url))
    ensure_model(cfg["server"])
    import onnxruntime as ort
    det = ort.InferenceSession(DET_PATH, providers=["CPUExecutionProvider"])
    box = detect_plate(det, frame)
    print()
    if box:
        plate_px = int(box[2] - box[0])
        print(f"Raqam kadrda topildi (~{plate_px} piksel). / Номер в кадре найден (~{plate_px} пикс.).")
        if plate_px < 120:
            print("Raqam kichik — kamerani yaqinroq qo'ying yoki zum qiling. / Номер мелкий — поставьте камеру ближе.")
    else:
        print("Hozir kadrda raqam yo'q — mashina bo'lmasa, bu normal. Raqamni dastur o'zi topadi.")
        print("Сейчас номера в кадре нет — это нормально, если машины нет. Номер найдётся сам.")
    print("Kamera ko'rinishi oynada ochiladi (12 soniya). / Открываю окно с видом камеры.")
    show_preview(frame, box)
    if install_autostart():
        print("Avtoyuklash yoqildi: kompyuter yonganda dastur o'zi ishga tushadi.")
        print("Автозапуск включён: программа сама запустится при включении компьютера.")
    print()
    print("TAYYOR! / ГОТОВО! Bu oynani yopmang — dastur ishlayapti. / Не закрывайте это окно.")


# --- работа ---
def search_windows(frame_w, frame_h, zone):
    """Список окон (x, y, w, h) в пикселях кадра; [0] — основная рамка по центру зоны."""
    zw = zone[2] * frame_w
    cx = (zone[0] + zone[2] / 2) * frame_w
    cy = (zone[1] + zone[3] / 2) * frame_h
    wins = []
    for s in WIN_SCALES:
        for dx in WIN_SHIFTS:
            for ix, iy in WIN_INSETS:
                w = zw * s
                h = w / 3.2
                x = cx - w / 2 + dx * zw
                y = cy - h / 2
                x += w * ix
                w *= 1 - 2 * ix
                y += h * iy
                h *= 1 - 2 * iy
                # окно, вылезающее за кадр, прижимаем к краю (размер не меняем)
                x = min(max(0.0, x), max(0.0, frame_w - w))
                y = min(max(0.0, y), max(0.0, frame_h - h))
                wins.append((x, y, min(w, frame_w), min(h, frame_h)))
    return wins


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


def send_plate(cfg, plate):
    import requests
    r = requests.post(f"{cfg['server']}/api/anpr/{cfg['token']}", json={"plate": plate}, timeout=10)
    r.raise_for_status()


def run():
    cfg = load_config()
    if not cfg or not all(cfg.get(k) for k in ("server", "token", "rtsp")):
        setup()   # первый запуск — сразу настройка, отдельный файл запускать не нужно
        cfg = load_config()
    import onnxruntime as ort
    ensure_model(cfg["server"])
    sess = ort.InferenceSession(MODEL_PATH, providers=["CPUExecutionProvider"])
    inp, out = sess.get_inputs()[0].name, sess.get_outputs()[0].name
    det = None
    try:
        det = ort.InferenceSession(DET_PATH, providers=["CPUExecutionProvider"])
    except Exception as e:
        log(f"«Искатель» номера не загрузился ({e}) — работаю по зоне из настройки")
        if not cfg.get("zone"):
            print("Sozlash.bat ni ishga tushiring. / Запустите Sozlash.bat.")
            sys.exit(1)

    reader = FrameReader(cfg["rtsp"])
    reader.start()
    threading.Thread(target=heartbeat, args=(cfg, reader), daemon=True).start()
    log("Mashina kutilmoqda… / Жду машину… (to'xtatish uchun oynani yoping)")
    hits, last_hit, last_sent, last_no, tick = {}, 0.0, {}, 0, 0
    lock_idx, lock_miss = 0, 0
    while True:
        frame, no = reader.latest()
        if frame is None or no == last_no:
            time.sleep(FRAME_PAUSE)
            continue
        last_no = no
        tick += 1
        plate, conf, best_idx = None, 0.0, 0
        if det is not None:
            # «искатель» находит номер во всём кадре — читаем его место
            # (два варианта запаса вокруг), как сканер в панели
            box = detect_plate(det, frame)
            if box is None:
                time.sleep(FRAME_PAUSE)
                continue
            wins = [box_window(box, (0.08, 0.2)), box_window(box, (0.03, 0.1))]
            candidates = (0, 1)
        else:
            wins = search_windows(frame.shape[1], frame.shape[0], cfg["zone"])
            # за кадр — «удачная» рамка и следующая по очереди; берём лучшее прочтение
            lock = lock_idx if lock_idx < len(wins) else 0
            rot = tick % len(wins)
            if rot == lock:
                rot = (rot + 1) % len(wins)
            candidates, best_idx = (lock, rot), lock
        for idx in candidates:
            tensor = crop_tensor(frame, wins[idx])
            if tensor is None:
                continue
            probs = sess.run([out], {inp: tensor})[0].reshape(-1).tolist()
            p, c = decode(probs)
            if plate is None or c > conf:
                plate, conf, best_idx = p, c, idx
        if plate is None:
            time.sleep(FRAME_PAUSE)
            continue
        if conf >= MIN_CONF:
            lock_idx, lock_miss = best_idx, 0
        else:
            lock_miss += 1
            if lock_miss > LOCK_MISSES:
                lock_idx, lock_miss = 0, 0
        now = time.time()
        if now - last_hit > HIT_WINDOW:
            hits = {}
        if conf >= MIN_CONF:
            last_hit = now
            hits[plate] = hits.get(plate, 0) + 1
            if (hits[plate] >= NEED_HITS or conf >= INSTANT_CONF) and now - last_sent.get(plate, 0) > RESEND:
                hits = {}
                try:
                    send_plate(cfg, plate)
                    last_sent[plate] = now
                    log(f"На табло / Tabloda: {pretty(plate)}  ({round(conf * 100)}%)")
                except Exception as e:
                    log(f"Raqamni yuborib bo'lmadi — internetni tekshiring / Нет интернета ({e})")
        time.sleep(FRAME_PAUSE)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    # RTSP по TCP: стабильнее по Wi-Fi и через роутеры, меньше «рассыпанных» кадров
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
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
