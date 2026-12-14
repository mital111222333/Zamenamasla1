"""Движок распознавания госномера для IP-камеры у въезда (OilBookCamera).

Как у профессиональных ANPR-систем, номер читается не по одному снимку, а по
видеопотоку:

  1. Детектор движения (дёшево, ~1 мс): пока в кадре ничего не движется,
     тяжёлые модели не запускаются — ноутбук не греется.
  2. «Искатель» номера (YOLO, вход 384) работает не только по всему кадру,
     но и по увеличенному участку: там, где движется машина, где номер был
     в прошлом кадре и где номера обычно появляются на этой точке («горячая
     зона» запоминается сама). Поэтому номер находится издалека: даже номер
     шириной 50–60 пикселей на кадре 1920×1080.
  3. Трекинг: одна и та же машина в разных кадрах — один «трек».
  4. Номер читается в каждом кадре, пока машина едет (5–15 прочтений), а
     вероятности букв по кадрам складываются с весами: резкий крупный кадр
     весит больше смазанного и мелкого. Итог — по сумме, а не по одному кадру.
  5. Как только итог уверенный, номер сразу уходит на табло — машина ещё
     въезжает. Вместе с ним уходят 2–3 запасных варианта: сервер сверяет их
     с базой точки и исправляет одну спорную букву (O↔0, B↔8, …).

Файл не зависит от окна программы и сети — его проверяют тесты.
"""
import math
import re
import time

import cv2
import numpy as np

DET_SIZE = 384            # вход «искателя» (plate_det_384.onnx)
DET_MIN = 0.35            # порог уверенности «искателя»
MAX_UPSCALE = 2.5         # мелкий участок увеличиваем не больше чем в 2,5 раза
MIN_PLATE_W = 22          # номер уже́ 22 пикселей — не читаем, бесполезно
OCR_W, OCR_H = 128, 64
PAD = (0.08, 0.2)         # запас вокруг найденного номера для чтения
ASPECT = (1.6, 7.5)       # ширина/высота номера (UZ 520×112 ≈ 4,6; квадратные — ~1,7)
READ_MIN = 0.5            # прочтение хуже этого в итог не идёт (смазанный кадр, не номер)

MOTION_W = 320            # кадр для детектора движения
MOTION_DIFF = 22
MOTION_MIN_AREA = 0.002   # доля кадра

TRACK_TTL = 1.5           # с: трек живёт столько без нового обнаружения
IDLE_SCAN = 1.0           # с: без движения проверяем весь кадр раз в секунду
KEEPALIVE = 1.0           # с: машина стоит, номер уже отправлен — смотрим раз в секунду
RESEND = 30 * 60          # с: тот же номер повторно не шлём (машина стоит на яме)
MAX_OCR_PER_FRAME = 3

SEND_CONF = 0.88          # итог по ≥2 кадрам с такой уверенностью — отправляем
INSTANT_CONF = 0.95       # один резкий крупный кадр с такой уверенностью — тоже отправляем
FLUSH_CONF = 0.55         # трек закончился, а уверенности не хватило — шлём лучший итог

ALPHA = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_"


# допустимые форматы (как TEMPLATES в plate_agent.decode): D — цифра, L — буква
VALID = re.compile(r"^(?:[0-9]{2}[A-Z][0-9]{3}[A-Z]{2}"      # UZ физлица 01 A 123 BC
                   r"|[0-9]{5}[A-Z]{3}"                     # UZ юрлица  01 123 ABC
                   r"|[0-9]{2}[A-Z][0-9]{4,6}"              # UZ старые / иностранцы
                   r"|[A-Z][0-9]{3}[A-Z]{2}[0-9]{2,3}"       # RU
                   r"|[0-9]{3}[A-Z]{2,3}[0-9]{2}"           # KZ
                   r"|[0-9]{4}[A-Z]{2}[0-9]{2})$")          # TJ


def valid(plate):
    return bool(plate) and bool(VALID.match(plate)) and not plate.startswith("00")


def _clip(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def hamming1(a, b):
    """Номера одной длины, отличаются ровно одним символом."""
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


class Detector:
    """«Искатель» номера: участок кадра вписывается в квадрат DET_SIZE."""

    def __init__(self, sess, size=None):
        self.sess = sess
        inp = sess.get_inputs()[0]
        self.inp = inp.name
        shape = inp.shape[-1]
        self.size = size or (shape if isinstance(shape, int) else DET_SIZE)

    def __call__(self, frame, region=None, min_score=DET_MIN):
        H, W = frame.shape[:2]
        x0, y0, x1, y1 = region or (0, 0, W, H)
        x0, y0 = max(0, int(x0)), max(0, int(y0))
        x1, y1 = min(W, int(x1)), min(H, int(y1))
        if x1 - x0 < 16 or y1 - y0 < 16:
            return []
        img = frame[y0:y1, x0:x1]
        h, w = img.shape[:2]
        S = self.size
        r = min(S / w, S / h, MAX_UPSCALE)
        nw, nh = max(1, int(round(w * r))), max(1, int(round(h * r)))
        dx, dy = (S - nw) // 2, (S - nh) // 2
        canvas = np.full((S, S, 3), 114, dtype=np.uint8)
        interp = cv2.INTER_AREA if r < 1 else cv2.INTER_LINEAR
        canvas[dy:dy + nh, dx:dx + nw] = cv2.resize(img, (nw, nh), interpolation=interp)
        x = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32).transpose(2, 0, 1)[None] / 255.0
        rows = self.sess.run(None, {self.inp: x})[0].reshape(-1, 7)
        out = []
        for row in rows:
            score = float(row[6])
            if score < min_score:
                continue
            bx1 = (row[1] - dx) / r + x0
            by1 = (row[2] - dy) / r + y0
            bx2 = (row[3] - dx) / r + x0
            by2 = (row[4] - dy) / r + y0
            bw, bh = bx2 - bx1, by2 - by1
            if bw < MIN_PLATE_W or bh < 6 or not (ASPECT[0] <= bw / max(bh, 1e-6) <= ASPECT[1]):
                continue
            out.append((max(0.0, float(bx1)), max(0.0, float(by1)), min(float(W), float(bx2)),
                        min(float(H), float(by2)), score))
        return out


class Motion:
    """Где в кадре что-то движется (рамка в пикселях кадра) или None.
    Сравнение с кадром ~0,3 с назад: едущая машина видна сразу, а стоящая
    на яме — перестаёт «двигаться» тоже сразу (ноутбук отдыхает)."""

    LAG = 3

    def __init__(self):
        self.prev = []
        self.scale = 1.0

    def __call__(self, frame):
        H, W = frame.shape[:2]
        self.scale = W / MOTION_W
        small = cv2.resize(frame, (MOTION_W, max(1, int(H / self.scale))), interpolation=cv2.INTER_AREA)
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        if self.prev and self.prev[0].shape != gray.shape:
            self.prev = []
        self.prev.append(gray)
        if len(self.prev) <= 1:
            return None
        ref = self.prev.pop(0) if len(self.prev) > self.LAG else self.prev[0]
        mask = (cv2.absdiff(gray, ref) > MOTION_DIFF).astype(np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        if mask.sum() < MOTION_MIN_AREA * mask.size:
            return None
        x, y, w, h = cv2.boundingRect(cv2.findNonZero(mask))
        s = self.scale
        return (x * s, y * s, (x + w) * s, (y + h) * s)


class Track:
    _next = 1

    def __init__(self, box, t):
        self.id = Track._next
        Track._next += 1
        self.box = box[:4]
        self.first_t = self.last_t = self.ocr_t = t
        self.psum = np.zeros((10, 37), dtype=np.float64)
        self.wsum = 0.0
        self.reads = {}       # номер → [сколько раз, лучшая уверенность]
        self.n = 0
        self.sent = None      # отправленный номер

    def add(self, probs, weight, plate, conf):
        self.psum += weight * probs
        self.wsum += weight
        self.n += 1
        r = self.reads.setdefault(plate, [0, 0.0])
        r[0] += 1
        r[1] = max(r[1], conf)

    def fused(self, decode):
        if self.wsum <= 0:
            return None, 0.0
        return decode((self.psum / self.wsum).reshape(-1))

    def candidates(self, fused_plate, limit=4):
        out = [fused_plate] if fused_plate else []
        for p, (cnt, conf) in sorted(self.reads.items(), key=lambda kv: (-kv[1][0], -kv[1][1])):
            if p not in out and valid(p):
                out.append(p)
            if len(out) >= limit:
                break
        return out


def square_around(box, side, W, H):
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    side = min(side, max(W, H))
    x0 = _clip(cx - side / 2, 0, max(0, W - side))
    y0 = _clip(cy - side / 2, 0, max(0, H - side))
    return (x0, y0, min(W, x0 + side), min(H, y0 + side))


class PlateEngine:
    """step(кадр) → список номеров для табло:
    {"plate", "conf", "candidates", "reads", "box", "early"}."""

    def __init__(self, det_sess, ocr_sess, decode, clock=time.time):
        self.det = Detector(det_sess)
        self.ocr = ocr_sess
        self.ocr_in = ocr_sess.get_inputs()[0].name
        self.ocr_out = ocr_sess.get_outputs()[0].name
        self.decode = decode
        self.clock = clock
        self.motion = Motion()
        self.tracks = []
        self.sent = {}            # номер → когда отправлен
        self.hot = []             # рамки номеров, которые уже распознавались здесь
        self.last_full = 0.0
        self.frame_no = 0
        self.last_box = None      # для окна проверки: где найден номер
        self.last_plate_px = 0
        self.stats = {"frames": 0, "det_runs": 0, "ocr_runs": 0}

    # --- где искать ---
    def hot_zone(self, W, H):
        if len(self.hot) < 3:
            return None
        xs1 = min(b[0] for b in self.hot)
        ys1 = min(b[1] for b in self.hot)
        xs2 = max(b[2] for b in self.hot)
        ys2 = max(b[3] for b in self.hot)
        pw = sum(b[2] - b[0] for b in self.hot) / len(self.hot)
        return (max(0, xs1 - 2 * pw), max(0, ys1 - 1.5 * pw), min(W, xs2 + 2 * pw), min(H, ys2 + 1.5 * pw))

    def regions(self, frame, mbox, now):
        H, W = frame.shape[:2]
        live = [t for t in self.tracks if now - t.last_t <= TRACK_TTL]
        regs = []
        for t in live[:2]:
            bw = t.box[2] - t.box[0]
            regs.append(square_around(t.box, max(bw * 3.4, 160), W, H))
        if len(regs) >= 2:
            return regs
        if mbox is not None:
            side = max(mbox[2] - mbox[0], mbox[3] - mbox[1]) * 1.1
            regs.append(square_around(mbox, max(side, 320), W, H))
            hz = self.hot_zone(W, H)
            if hz and len(regs) < 2:
                regs.append(hz)
            elif len(regs) < 2 and self.frame_no % 3 == 0:
                regs.append(None)          # весь кадр
            self.last_full = now
        elif not live and now - self.last_full >= IDLE_SCAN:
            regs.append(None)
            self.last_full = now
        return regs[:2]

    # --- один кадр ---
    def step(self, frame, now=None):
        now = self.clock() if now is None else now
        self.frame_no += 1
        self.stats["frames"] += 1
        H, W = frame.shape[:2]
        mbox = self.motion(frame)

        live = [t for t in self.tracks if now - t.last_t <= TRACK_TTL]
        # машина стоит, номер уже на табло — дальше только изредка подтверждаем,
        # что она на месте (иначе ноутбук всё время грузится)
        if mbox is None and live and all(t.sent for t in live) and now - max(t.last_t for t in live) < KEEPALIVE:
            return self._expire(now)

        regs = self.regions(frame, mbox, now)
        dets = []
        for reg in regs:
            self.stats["det_runs"] += 1
            dets += self.det(frame, reg)
        dets = self._nms(dets)
        if dets:
            self.last_box = dets[0][:4]
            self.last_plate_px = int(dets[0][2] - dets[0][0])

        events = []
        todo = []
        for d in dets:
            tr = self._assign(d, now)
            if tr.sent:
                continue                     # уже на табло — читать незачем
            todo.append((tr, d))
        todo = todo[:MAX_OCR_PER_FRAME]
        if todo:
            batch, meta = [], []
            for tr, d in todo:
                crop, sharp = self._crop(frame, d)
                if crop is None:
                    continue
                batch.append(crop)
                meta.append((tr, d, sharp))
            if batch:
                self.stats["ocr_runs"] += 1
                probs = self.ocr.run([self.ocr_out], {self.ocr_in: np.stack(batch)})[0]
                for (tr, d, sharp), p in zip(meta, probs):
                    p = np.asarray(p, dtype=np.float64).reshape(10, 37)
                    plate, conf = self.decode(p.reshape(-1))
                    bw = d[2] - d[0]
                    w_sharp = _clip(sharp / 150.0, 0.25, 1.0)
                    w_size = _clip(bw / 90.0, 0.35, 1.0)
                    weight = _clip(d[4], 0.3, 1.0) * w_sharp * w_size
                    tr.ocr_t = now
                    if tr.sent or conf < READ_MIN:
                        continue
                    tr.add(p, weight * conf * conf, plate, conf)
                    ev = self._decide(tr, now, last=(plate, conf, w_sharp, w_size))
                    if ev:
                        events.append(ev)
        return events + self._expire(now)

    # --- служебное ---
    @staticmethod
    def _nms(dets, thr=0.3):
        dets = sorted(dets, key=lambda d: -d[4])
        keep = []
        for d in dets:
            if all(iou(d, k) < thr for k in keep):
                keep.append(d)
        return keep

    def _assign(self, d, now):
        best, best_s = None, 0.0
        cx, cy = (d[0] + d[2]) / 2, (d[1] + d[3]) / 2
        bw = d[2] - d[0]
        for t in self.tracks:
            if now - t.last_t > TRACK_TTL:
                continue
            s = iou(d, t.box)
            tcx, tcy = (t.box[0] + t.box[2]) / 2, (t.box[1] + t.box[3]) / 2
            dist = math.hypot(cx - tcx, cy - tcy)
            if s < 0.05 and dist < 1.8 * max(bw, t.box[2] - t.box[0]):
                s = 0.05 + 0.1 * (1 - dist / (1.8 * max(bw, 1)))
            if s > best_s:
                best, best_s = t, s
        if best is None:
            best = Track(d, now)
            self.tracks.append(best)
        best.box = d[:4]
        best.last_t = now
        return best

    @staticmethod
    def _crop(frame, d):
        H, W = frame.shape[:2]
        x1, y1, x2, y2 = d[:4]
        bw, bh = x2 - x1, y2 - y1
        x0 = max(0, int(x1 - bw * PAD[0]))
        y0 = max(0, int(y1 - bh * PAD[1]))
        xe = min(W, int(x2 + bw * PAD[0]))
        ye = min(H, int(y2 + bh * PAD[1]))
        if xe - x0 < 8 or ye - y0 < 4:
            return None, 0.0
        crop = cv2.resize(frame[y0:ye, x0:xe], (OCR_W, OCR_H),
                          interpolation=cv2.INTER_AREA if xe - x0 > OCR_W else cv2.INTER_CUBIC)
        sharp = float(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())
        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        return np.ascontiguousarray(rgb, dtype=np.uint8), sharp

    def _recent(self, plate, now):
        for p, t in list(self.sent.items()):
            if now - t > RESEND:
                del self.sent[p]
        return any(p == plate or hamming1(p, plate) for p in self.sent)

    def _emit(self, tr, plate, conf, now, early):
        tr.sent = plate
        if self._recent(plate, now):
            return None
        self.sent[plate] = now
        self.hot = (self.hot + [tr.box])[-20:]
        return {"plate": plate, "conf": round(float(conf), 3), "candidates": tr.candidates(plate),
                "reads": tr.n, "box": [round(v) for v in tr.box], "early": early,
                "ms": round((now - tr.first_t) * 1000)}

    def _decide(self, tr, now, last):
        lp, lc, ws, wz = last
        # один очень чёткий кадр — сразу (машина ещё едет)
        if lc >= INSTANT_CONF and ws >= 0.5 and wz >= 0.5 and valid(lp):
            return self._emit(tr, lp, lc, now, early=True)
        plate, conf = tr.fused(self.decode)
        if not valid(plate):
            return None
        agree = tr.reads.get(plate, [0])[0]
        if (agree >= 2 and conf >= SEND_CONF) or (agree >= 3 and conf >= 0.7):
            return self._emit(tr, plate, conf, now, early=True)
        return None

    def _expire(self, now):
        events = []
        keep = []
        for t in self.tracks:
            if now - t.last_t <= TRACK_TTL:
                keep.append(t)
                continue
            if not t.sent and t.n >= 2:
                plate, conf = t.fused(self.decode)
                if valid(plate) and conf >= FLUSH_CONF:
                    ev = self._emit(t, plate, conf, now, early=False)
                    if ev:
                        events.append(ev)
        self.tracks = keep
        return events
