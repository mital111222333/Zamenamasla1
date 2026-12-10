"""OilBookCamera.exe — окно программы камеры для табло (узбекский / русский).

Владелец точки ничего не устанавливает: скачал один файл, открыл, вставил
ссылку и данные камеры, нажал «Ulash». Дальше программа сама:
  * запускается при включении компьютера (галочка, по умолчанию включена);
  * переподключается к камере и к интернету, если связь пропала;
  * не даёт открыть вторую копию (иначе номера уходили бы на табло дважды).

Распознавание — то же, что в plate_agent.py (и в сканере в панели).
Собирается в exe на серверах GitHub: .github/workflows/camera_exe.yml
"""
import os
import queue
import socket
import sys
import threading
import time

import plate_agent as pa

APP_NAME = "OilBookCamera"
LOCK_PORT = 47861          # одна копия программы на компьютере
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

TXT = {
    "uz": {
        "title": "OilBook — tablo uchun kamera",
        "lang": "Русский",
        "s1": "1. Havola",
        "s1_hint": "OilBook paneli → «Mening nuqtam» → «Kirishdagi tablo» → «Havolani nusxalash», keyin shu yerda «Joylash»ni bosing",
        "paste": "Joylash",
        "s2": "2. Kamera",
        "other": "Boshqa (RTSP)",
        "auto_kind": "Avtomatik (Hikvision, HiLook, Dahua…)",
        "scan": "Qidirish",
        "scanning": "Tarmoqdan kamera qidirilmoqda…",
        "scan_none": "Kamera topilmadi. Kompyuter kamera bilan bitta routerga ulanganini tekshiring yoki IP ni qo'lda yozing.",
        "scan_pick": "Topilgan kameralar — keraklisini bosing:",
        "check": "Kamerani tekshirish",
        "check_title": "Kamerani tekshirish — mashinani kirish joyiga qo'ying",
        "check_hint": "Ko'k ramka — topilgan raqam. Yashil yozuv chiqsa, kamera to'g'ri turibdi.",
        "ip": "Kamera IP manzili",
        "login": "Login",
        "password": "Parol",
        "channel": "Kanal (registrator bo'lsa)",
        "rtsp": "RTSP manzil",
        "show": "ko'rsatish",
        "auto": "Kompyuter yoqilganda avtomatik ishga tushsin",
        "connect": "Ulash va ishga tushirish",
        "checking": "Kameraga ulanmoqda (1 daqiqagacha)…",
        "bad_link": "Havola noto'g'ri. Paneldan «Kirishdagi tablo» havolasini nusxalab, «Joylash»ni bosing.",
        "no_ip": "Kamera IP manzilini yozing (masalan 192.168.1.64).",
        "no_rtsp": "RTSP manzilni yozing (rtsp://…).",
        "no_frame": "Kameradan rasm olib bo'lmadi.\n\nTekshiring:\n• IP manzil, login va parol to'g'rimi\n• kompyuter va kamera bitta routerga ulanganmi\n• kamera yoniqmi\n\nIP manzilni kamerani o'rnatgan ustadan so'rang.",
        "running": "Ishlayapti — mashina kutilmoqda",
        "cam_off": "Kamera javob bermayapti — qayta ulanmoqda…",
        "starting": "Ishga tushmoqda…",
        "last": "Oxirgi raqam",
        "today": "Bugun tabloga chiqdi",
        "none": "hali yo'q",
        "settings": "Sozlamalar",
        "hide": "Oynani yashirish",
        "keep": "Oynani yopmang — «Oynani yashirish»ni bosing. Kompyuter yoqilganda dastur o'zi ishga tushadi.",
        "quit_q": "Dasturni to'xtatasizmi?\nKamera tabloga raqam yubormay qo'yadi.",
        "already": "OilBook kamera dasturi allaqachon ishlayapti (pastdagi panelda).",
        "error": "Xato",
    },
    "ru": {
        "title": "OilBook — камера для табло",
        "lang": "O'zbekcha",
        "s1": "1. Ссылка",
        "s1_hint": "Панель OilBook → «Моя точка» → «Табло у входа» → «Скопировать ссылку», затем здесь нажмите «Вставить»",
        "paste": "Вставить",
        "s2": "2. Камера",
        "other": "Другая (RTSP)",
        "auto_kind": "Автоматически (Hikvision, HiLook, Dahua…)",
        "scan": "Найти",
        "scanning": "Ищу камеры в сети…",
        "scan_none": "Камера не найдена. Проверьте, что компьютер и камера подключены к одному роутеру, или введите IP вручную.",
        "scan_pick": "Найденные камеры — нажмите нужную:",
        "check": "Проверить камеру",
        "check_title": "Проверка камеры — поставьте машину на въезд",
        "check_hint": "Синяя рамка — найденный номер. Если надпись зелёная, камера стоит правильно.",
        "ip": "IP-адрес камеры",
        "login": "Логин",
        "password": "Пароль",
        "channel": "Канал (если регистратор)",
        "rtsp": "RTSP-адрес",
        "show": "показать",
        "auto": "Запускать при включении компьютера",
        "connect": "Подключить и запустить",
        "checking": "Подключаюсь к камере (до 1 минуты)…",
        "bad_link": "Ссылка неверная. Скопируйте в панели ссылку «Табло у входа» и нажмите «Вставить».",
        "no_ip": "Введите IP-адрес камеры (например 192.168.1.64).",
        "no_rtsp": "Введите RTSP-адрес (rtsp://…).",
        "no_frame": "Не удалось получить картинку с камеры.\n\nПроверьте:\n• IP-адрес, логин и пароль\n• компьютер и камера подключены к одному роутеру\n• камера включена\n\nIP-адрес спросите у мастера, который ставил камеру.",
        "running": "Работает — жду машину",
        "cam_off": "Камера не отвечает — переподключаюсь…",
        "starting": "Запускается…",
        "last": "Последний номер",
        "today": "Сегодня на табло",
        "none": "пока нет",
        "settings": "Настройки",
        "hide": "Свернуть окно",
        "keep": "Не закрывайте окно — нажмите «Свернуть окно». При включении компьютера программа запустится сама.",
        "quit_q": "Остановить программу?\nКамера перестанет отправлять номера на табло.",
        "already": "Программа камеры OilBook уже работает (на панели задач внизу).",
        "error": "Ошибка",
    },
}


# ---------- одна копия и автозапуск ----------
_lock_sock = None


def take_single_lock():
    global _lock_sock
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
        s.listen(1)
    except OSError:
        s.close()
        return False
    _lock_sock = s
    return True


def set_autostart(on):
    if os.name != "nt" or not pa.FROZEN:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, f'"{sys.executable}" --auto')
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


def build_rtsp(kind, ip, user, password, channel, rtsp):
    """Адрес видео для «hikvision» / «dahua» / «other»; для «auto» адрес
    подбирает pa.find_stream (перебором)."""
    if kind == "hikvision":
        return pa.hikvision_rtsp(ip, user, password, channel)
    if kind == "dahua":
        return pa.dahua_rtsp(ip, user, password, channel)
    return rtsp.strip()


# ---------- окно ----------
class App:
    BLUE = "#0A84FF"
    DARK = "#0A2540"
    GREEN = "#1E9E54"
    RED = "#D93025"

    def __init__(self, root, auto=False):
        import tkinter as tk
        self.tk = tk
        self.root = root
        self.cfg = pa.load_config() or {}
        self.lang = self.cfg.get("lang") if self.cfg.get("lang") in TXT else "uz"
        self.q = queue.Queue()
        self.stop = None
        self.worker = None
        self.started_at = time.time()
        self.today_key = time.strftime("%Y-%m-%d")
        self.today_n = 0
        self.last_plate = None
        pa.LOG_HOOK = self.q.put
        root.title(TXT[self.lang]["title"])
        root.minsize(460, 560)
        root.configure(bg="#F2F4F8")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.v = {
            "link": tk.StringVar(value=self._saved_link()),
            "kind": tk.StringVar(value="other" if self.cfg.get("kind") == "other" else "auto"),
            "ip": tk.StringVar(value=self.cfg.get("ip", "")),
            "user": tk.StringVar(value=self.cfg.get("user", "admin")),
            "password": tk.StringVar(value=""),
            "channel": tk.StringVar(value=str(self.cfg.get("channel", 1))),
            "rtsp": tk.StringVar(value=self.cfg.get("rtsp", "") if self.cfg.get("kind") == "other" else ""),
            "auto": tk.BooleanVar(value=self.cfg.get("autostart", True)),
            "show": tk.BooleanVar(value=False),
        }
        self.frame = None
        self.preview = None          # окно «Проверка камеры»
        self.preview_img = None
        self._last_preview = 0.0
        if self._configured():
            self.show_running()
            self.start_worker()
            if auto:
                root.iconify()
        else:
            self.show_setup()
        root.after(300, self.poll)

    # --- общее ---
    def t(self, key):
        return TXT[self.lang][key]

    def _saved_link(self):
        if self.cfg.get("server") and self.cfg.get("token"):
            return f"{self.cfg['server']}/scanner/{self.cfg['token']}"
        return ""

    def _configured(self):
        return all(self.cfg.get(k) for k in ("server", "token", "rtsp"))

    def clear(self):
        if self.frame is not None:
            self.frame.destroy()
        self.frame = self.tk.Frame(self.root, bg="#F2F4F8", padx=18, pady=14)
        self.frame.pack(fill="both", expand=True)
        top = self.tk.Frame(self.frame, bg="#F2F4F8")
        top.pack(fill="x")
        self.tk.Label(top, text="OilBook", font=("Segoe UI", 18, "bold"), fg=self.BLUE, bg="#F2F4F8").pack(side="left")
        self.tk.Label(top, text="  " + self.t("title").split("—")[-1].strip(), font=("Segoe UI", 11),
                      fg=self.DARK, bg="#F2F4F8").pack(side="left", pady=(6, 0))
        self.tk.Button(top, text=self.t("lang"), command=self.toggle_lang, relief="flat", bg="#E3E8F0",
                       fg=self.DARK, font=("Segoe UI", 9), padx=8, cursor="hand2").pack(side="right")
        return self.frame

    def card(self, parent):
        c = self.tk.Frame(parent, bg="white", padx=14, pady=12, highlightthickness=1, highlightbackground="#DDE3EC")
        c.pack(fill="x", pady=(12, 0))
        return c

    def label(self, parent, text, size=10, bold=False, color=None, wrap=400):
        lb = self.tk.Label(parent, text=text, font=("Segoe UI", size, "bold" if bold else "normal"),
                           fg=color or self.DARK, bg=parent["bg"], justify="left", anchor="w", wraplength=wrap)
        # перенос строк по ширине окна (при любом масштабе экрана Windows)
        lb.bind("<Configure>", lambda e: lb.config(wraplength=max(e.width - 4, 120)))
        return lb

    def entry(self, parent, var, show=None):
        e = self.tk.Entry(parent, textvariable=var, font=("Segoe UI", 11), relief="solid", bd=1, show=show or "")
        return e

    def toggle_lang(self):
        self.lang = "ru" if self.lang == "uz" else "uz"
        self.root.title(self.t("title"))
        self.cfg["lang"] = self.lang
        if self._configured():
            pa.save_config(self.cfg)
        (self.show_running if self.worker else self.show_setup)()

    # --- экран настройки ---
    def show_setup(self):
        tk = self.tk
        f = self.clear()
        c1 = self.card(f)
        self.label(c1, self.t("s1"), 12, True).pack(fill="x")
        self.label(c1, self.t("s1_hint"), 9, color="#5B6B80").pack(fill="x", pady=(2, 6))
        row = tk.Frame(c1, bg="white")
        row.pack(fill="x")
        self.entry(row, self.v["link"]).pack(side="left", fill="x", expand=True, ipady=4)
        tk.Button(row, text=self.t("paste"), command=self.paste_link, bg=self.BLUE, fg="white", relief="flat",
                  font=("Segoe UI", 10, "bold"), padx=12, cursor="hand2").pack(side="left", padx=(6, 0))

        c2 = self.card(f)
        self.label(c2, self.t("s2"), 12, True).pack(fill="x")
        kinds = tk.Frame(c2, bg="white")
        kinds.pack(fill="x", pady=(4, 6))
        for val, text in (("auto", self.t("auto_kind")), ("other", self.t("other"))):
            tk.Radiobutton(kinds, text=text, value=val, variable=self.v["kind"], bg="white", font=("Segoe UI", 10),
                           command=self._kind_changed, activebackground="white").pack(anchor="w")
        self.cam_box = tk.Frame(c2, bg="white")
        self.cam_box.pack(fill="x")
        self._kind_changed()
        tk.Checkbutton(c2, text=self.t("auto"), variable=self.v["auto"], bg="white", font=("Segoe UI", 10),
                       activebackground="white").pack(anchor="w", pady=(8, 0))

        self.err = self.label(f, "", 10, color=self.RED, wrap=420)
        self.err.pack(fill="x", pady=(10, 0))
        self.btn = tk.Button(f, text=self.t("connect"), command=self.connect, bg=self.GREEN, fg="white",
                             relief="flat", font=("Segoe UI", 13, "bold"), pady=10, cursor="hand2")
        self.btn.pack(fill="x", pady=(8, 0))

    def _kind_changed(self):
        tk = self.tk
        for w in self.cam_box.winfo_children():
            w.destroy()
        if self.v["kind"].get() == "other":
            self.label(self.cam_box, self.t("rtsp")).pack(fill="x")
            self.entry(self.cam_box, self.v["rtsp"]).pack(fill="x", ipady=3)
            return
        grid = tk.Frame(self.cam_box, bg="white")
        grid.pack(fill="x")
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        fields = (("ip", 0, 0, 2), ("user", 2, 0, 1), ("password", 2, 1, 1), ("channel", 4, 0, 1))
        for key, r, col, span in fields:
            name = {"user": "login"}.get(key, key)
            self.label(grid, self.t(name), 9, color="#5B6B80").grid(row=r, column=col, columnspan=span, sticky="w",
                                                                   padx=(0 if col == 0 else 6, 0), pady=(4, 0))
            if key == "ip":
                ipf = tk.Frame(grid, bg="white")
                ipf.grid(row=r + 1, column=col, columnspan=span, sticky="ew")
                e = self.entry(ipf, self.v[key])
                e.pack(side="left", fill="x", expand=True, ipady=3)
                tk.Button(ipf, text=self.t("scan"), command=self.scan, bg="#E3E8F0", fg=self.DARK, relief="flat",
                          font=("Segoe UI", 10, "bold"), padx=10, cursor="hand2").pack(side="left", padx=(6, 0))
                self.scan_box = tk.Frame(grid, bg="white")
                self.scan_box.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(6, 0))
                continue
            e = self.entry(grid, self.v[key], show="•" if key == "password" else None)
            e.grid(row=r + 1, column=col, columnspan=span, sticky="ew", padx=(0 if col == 0 else 6, 0), ipady=3)
            if key == "password":
                self.pw_entry = e
        tk.Checkbutton(grid, text=self.t("show"), variable=self.v["show"], bg="white", font=("Segoe UI", 9),
                       command=lambda: self.pw_entry.config(show="" if self.v["show"].get() else "•"),
                       activebackground="white").grid(row=5, column=1, sticky="w", padx=(6, 0))

    def scan(self):
        for w in self.scan_box.winfo_children():
            w.destroy()
        self.label(self.scan_box, self.t("scanning"), 9, color=self.BLUE).pack(fill="x")

        def work():
            try:
                found = pa.scan_cameras()
            except Exception:   # noqa: BLE001
                found = []
            self.root.after(0, lambda: self._scan_done(found))
        threading.Thread(target=work, daemon=True).start()

    def _scan_done(self, found):
        if not self.scan_box.winfo_exists():
            return
        for w in self.scan_box.winfo_children():
            w.destroy()
        if not found:
            self.label(self.scan_box, self.t("scan_none"), 9, color=self.RED).pack(fill="x")
            return
        if len(found) == 1:
            self.v["ip"].set(found[0][0])
        self.label(self.scan_box, self.t("scan_pick"), 9, color="#5B6B80").pack(fill="x")
        row = self.tk.Frame(self.scan_box, bg="white")
        row.pack(fill="x")
        for ip, brand in found[:8]:
            self.tk.Button(row, text=f"{ip}  {brand}".strip(), command=lambda v=ip: self.v["ip"].set(v),
                           bg="#EAF3FF", fg=self.DARK, relief="flat", font=("Segoe UI", 9), padx=8,
                           cursor="hand2").pack(side="left", padx=(0, 6), pady=(2, 0))

    def paste_link(self):
        try:
            text = self.root.clipboard_get()
        except Exception:
            text = ""
        if text:
            self.v["link"].set(text.strip())

    def connect(self):
        server, token = pa.parse_scanner_link(self.v["link"].get())
        if not server:
            self.err.config(text=self.t("bad_link"))
            return
        kind = self.v["kind"].get()
        if kind not in ("other", "auto"):
            kind = "auto"
        if kind != "other" and not self.v["ip"].get().strip():
            self.err.config(text=self.t("no_ip"))
            return
        if kind == "other" and not self.v["rtsp"].get().strip().lower().startswith("rtsp://"):
            self.err.config(text=self.t("no_rtsp"))
            return
        password = self.v["password"].get()
        if not password and kind != "other" and self.cfg.get("ip") == self.v["ip"].get().strip():
            password = self.cfg.get("password", "")    # пароль не показываем — берём сохранённый
        user = self.v["user"].get().strip() or "admin"
        url = self.v["rtsp"].get().strip() if kind == "other" else ""
        self.err.config(text=self.t("checking"), fg=self.BLUE)
        self.btn.config(state="disabled")
        new = dict(self.cfg, server=server, token=token, rtsp=url, kind=kind, ip=self.v["ip"].get().strip(),
                   user=user, password=password,
                   channel=pa._channel_no(self.v["channel"].get()), autostart=bool(self.v["auto"].get()),
                   lang=self.lang)
        new.pop("zone", None)

        def check():
            if kind == "auto":
                found, rtsp, frame = pa.find_stream(new["ip"], user, password, new["channel"])
                if rtsp:
                    new["rtsp"], new["cam"] = rtsp, found
            else:
                frame = pa.grab_one_frame(url)
            self.root.after(0, lambda: self._connected(new, frame is not None))
        threading.Thread(target=check, daemon=True).start()

    def _connected(self, new, ok):
        if not ok:
            self.btn.config(state="normal")
            self.err.config(text=self.t("no_frame"), fg=self.RED)
            return
        self.stop_worker()
        self.cfg = new
        pa.save_config(new)
        try:
            set_autostart(new["autostart"])
        except OSError:
            pass
        self.show_running()
        self.start_worker()

    # --- экран работы ---
    def show_running(self):
        tk = self.tk
        f = self.clear()
        c = self.card(f)
        self.status = self.label(c, "● " + self.t("starting"), 14, True, color="#8A96A8")
        self.status.pack(fill="x")
        self.last_lbl = self.label(c, "", 11)
        self.last_lbl.pack(fill="x", pady=(10, 0))
        self.today_lbl = self.label(c, "", 11)
        self.today_lbl.pack(fill="x", pady=(2, 0))
        self._update_counters()
        self.label(f, self.t("keep"), 9, color="#5B6B80", wrap=420).pack(fill="x", pady=(10, 0))
        btns = tk.Frame(f, bg="#F2F4F8")
        btns.pack(fill="x", pady=(10, 0))
        tk.Button(btns, text=self.t("hide"), command=self.root.iconify, bg=self.BLUE, fg="white", relief="flat",
                  font=("Segoe UI", 11, "bold"), pady=8, cursor="hand2").pack(side="left", fill="x", expand=True)
        tk.Button(btns, text=self.t("settings"), command=self.open_settings, bg="#E3E8F0", fg=self.DARK,
                  relief="flat", font=("Segoe UI", 11), pady=8, padx=14, cursor="hand2").pack(side="left", padx=(8, 0))
        tk.Button(f, text="📷  " + self.t("check"), command=self.open_preview, bg="white", fg=self.BLUE,
                  relief="solid", bd=1, font=("Segoe UI", 11, "bold"), pady=6, cursor="hand2").pack(fill="x", pady=(8, 0))
        self.logbox = tk.Text(f, height=10, font=("Consolas", 9), bg="#0F1B2D", fg="#C9D6E8", relief="flat",
                              padx=8, pady=6, state="disabled")
        self.logbox.pack(fill="both", expand=True, pady=(12, 0))

    def _update_counters(self):
        if not hasattr(self, "last_lbl") or not self.last_lbl.winfo_exists():
            return
        self.last_lbl.config(text=f"{self.t('last')}:  {self.last_plate or self.t('none')}")
        self.today_lbl.config(text=f"{self.t('today')}:  {self.today_n}")

    def open_settings(self):
        self.show_setup()

    # --- проверка камеры: живая картинка с рамкой номера и подсказкой ---
    def open_preview(self):
        tk = self.tk
        if self.preview is not None and self.preview.winfo_exists():
            self.preview.lift()
            return
        w = tk.Toplevel(self.root)
        w.title(self.t("check_title"))
        w.configure(bg="#0F1B2D")
        self.preview_lbl = tk.Label(w, bg="#0F1B2D")
        self.preview_lbl.pack(padx=8, pady=(8, 4))
        self.preview_txt = tk.Label(w, text="…", font=("Segoe UI", 13, "bold"), fg="white", bg="#0F1B2D",
                                    wraplength=620, justify="center")
        self.preview_txt.pack(padx=8)
        tk.Label(w, text=self.t("check_hint"), font=("Segoe UI", 9), fg="#9FB3C8", bg="#0F1B2D",
                 wraplength=620, justify="center").pack(padx=8, pady=(2, 10))
        self.preview = w

    def on_frame(self, frame, engine):
        """Из потока распознавания: раз в 0,5 с — кадр для окна проверки."""
        if self.preview is None or time.time() - self._last_preview < 0.5:
            return
        self._last_preview = time.time()
        import base64
        import cv2
        h, w = frame.shape[:2]
        k = 640 / w
        img = cv2.resize(frame, (640, int(h * k)), interpolation=cv2.INTER_AREA)
        box = engine.last_box if engine.tracks else None
        px = engine.last_plate_px if box else 0
        if box:
            x1, y1, x2, y2 = (int(v * k) for v in box)
            cv2.rectangle(img, (x1, y1), (x2, y2), (255, 132, 10), 3)
        ok, png = cv2.imencode(".png", img)
        if ok:
            level, uz, ru = pa.plate_size_verdict(px)
            self.q.put(("frame", base64.b64encode(png.tobytes()).decode(), level, uz if self.lang == "uz" else ru))

    def _show_preview(self, data, level, text):
        if self.preview is None or not self.preview.winfo_exists():
            self.preview = None
            return
        self.preview_img = self.tk.PhotoImage(data=data)
        self.preview_lbl.config(image=self.preview_img)
        color = {"good": "#34C759", "ok": "#FFD60A", "bad": "#FF6B5E"}.get(level, "#9FB3C8")
        self.preview_txt.config(text=text, fg=color)

    def on_plate(self, plate):
        self.q.put(("plate", plate, time.strftime("%H:%M")))

    def start_worker(self):
        self.stop = threading.Event()
        self.started_at = time.time()
        pa.STATE["connected"] = False
        stop, cfg = self.stop, dict(self.cfg)

        def work():
            while not stop.is_set():
                try:
                    pa.run(cfg=cfg, stop=stop, on_plate=self.on_plate, on_frame=self.on_frame)
                except BaseException as e:   # noqa: BLE001 — в т.ч. SystemExit: программа не должна падать
                    pa.log(f"{self.t('error')}: {e}")
                stop.wait(10)
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def stop_worker(self):
        if self.stop:
            self.stop.set()
        self.worker = None

    def poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, tuple) and item[0] == "frame":
                    self._show_preview(*item[1:])
                    continue
                if isinstance(item, tuple) and item[0] == "plate":
                    day = time.strftime("%Y-%m-%d")
                    if day != self.today_key:
                        self.today_key, self.today_n = day, 0
                    self.today_n += 1
                    self.last_plate = f"{item[1]}  ({item[2]})"
                    self._update_counters()
                elif hasattr(self, "logbox") and self.logbox.winfo_exists():
                    self.logbox.config(state="normal")
                    self.logbox.insert("end", str(item) + "\n")
                    if int(self.logbox.index("end-1c").split(".")[0]) > 300:
                        self.logbox.delete("1.0", "100.0")
                    self.logbox.see("end")
                    self.logbox.config(state="disabled")
        except queue.Empty:
            pass
        if self.worker and hasattr(self, "status") and self.status.winfo_exists():
            if pa.STATE["connected"]:
                self.status.config(text="● " + self.t("running"), fg=self.GREEN)
            elif time.time() - self.started_at > 15:
                self.status.config(text="● " + self.t("cam_off"), fg=self.RED)
        self.root.after(400, self.poll)

    def on_close(self):
        from tkinter import messagebox
        if self.worker and not messagebox.askyesno(APP_NAME, self.t("quit_q")):
            self.root.iconify()
            return
        self.stop_worker()
        self.root.destroy()


def selftest(out_path):
    """Проверка собранного exe на сервере GitHub: модели внутри, распознавание
    работает, у OpenCV есть RTSP (FFMPEG), окно строится."""
    import cv2
    import numpy as np
    import onnxruntime as ort
    lines = []
    sess = ort.InferenceSession(pa.MODEL_PATH, providers=["CPUExecutionProvider"])
    det = ort.InferenceSession(pa.DET_PATH, providers=["CPUExecutionProvider"])
    frame = np.full((480, 640, 3), 128, dtype=np.uint8)
    lines.append(f"det={pa.detect_plate(det, frame)}")
    tensor = pa.crop_tensor(frame, (100, 100, 256, 80))
    probs = sess.run(None, {sess.get_inputs()[0].name: tensor})[0].reshape(-1).tolist()
    lines.append(f"ocr={pa.decode(probs)}")
    # движок: «машина» въезжает в пустой кадр — движение замечено, «искатель» запускался
    from plate_engine import PlateEngine
    eng = PlateEngine(det, sess, pa.decode)
    t0 = 1000.0
    for i in range(12):
        f = np.full((1080, 1920, 3), 60, dtype=np.uint8)
        if i >= 3:
            x = 300 + i * 60
            cv2.rectangle(f, (x, 500), (x + 700, 900), (150, 150, 160), -1)
            cv2.rectangle(f, (x + 250, 760), (x + 450, 803), (255, 255, 255), -1)
            cv2.putText(f, "01 A 123 BC", (x + 258, 795), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 3)
        eng.step(f, now=t0 + i * 0.1)
    assert eng.stats["det_runs"] > 0, eng.stats
    lines.append(f"engine={eng.stats}")
    backends = [cv2.videoio_registry.getBackendName(b) for b in cv2.videoio_registry.getStreamBackends()]
    assert "FFMPEG" in backends, backends
    lines.append(f"backends={backends}")
    assert pa.parse_scanner_link("https://oilbook.uz/scanner/AbC_1-2")[1] == "AbC_1-2"
    import tkinter as tk
    root = tk.Tk()
    app = App(root)
    app.show_setup()
    root.update()
    app.show_running()
    root.update()
    root.destroy()
    lines.append("gui=ok")
    lines.append("SELFTEST OK")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    args = sys.argv[1:]
    if args[:1] == ["--selftest"]:
        selftest(args[1] if len(args) > 1 else "selftest.txt")
        return
    import tkinter as tk
    if not take_single_lock():
        from tkinter import messagebox
        r = tk.Tk()
        r.withdraw()
        lang = (pa.load_config() or {}).get("lang", "uz")
        messagebox.showinfo(APP_NAME, TXT.get(lang, TXT["uz"])["already"])
        r.destroy()
        return
    root = tk.Tk()
    App(root, auto="--auto" in args)
    root.mainloop()


if __name__ == "__main__":
    main()
