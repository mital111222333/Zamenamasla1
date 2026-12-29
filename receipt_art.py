"""Рисунки для чека «Премиум» (чёрно-белый растр под термопечать 203 dpi):
капля масла с пробегом следующей замены, волна под итогом, значки.
Считаются один раз при запуске, дальше это готовые строки SVG."""
import math

W = 576  # ширина печати 72 мм в точках принтера


def _dot(x, y, r) -> str:
    return f"M{x - r:.1f} {y:.1f}a{r:.1f} {r:.1f} 0 1 0 {2 * r:.1f} 0a{r:.1f} {r:.1f} 0 1 0 -{2 * r:.1f} 0"


def _grid(y0, pitch=13.0):
    step = pitch / math.sqrt(2)
    for i in range(-60, 61):
        for j in range(-60, 61):
            yield W / 2 + (i + j) * step, y0 + (i - j) * step


def _drop() -> str:
    top, h, a, cx, hh = 8, 510, 322, W / 2, 524

    def width(t):
        return a * math.sin(t) * math.sin(t / 2) ** 1.5

    left, right = [], []
    for n in range(91):
        t = math.pi * n / 90
        y = top + h * (1 - math.cos(t)) / 2
        left.append((cx - width(t), y))
        right.append((cx + width(t), y))
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in right + left[::-1])
    dots = []
    for x, y in _grid(340):
        if not top - 6 < y < top + h + 6:
            continue
        yy = min(max(y, top + 1), top + h - 1)
        if abs(x - cx) > width(math.acos(1 - 2 * (yy - top) / h)) + 8:
            continue
        # белое поле под текст, к краям точки крупнее; свет — слева сверху
        e = math.hypot((x - cx) / 208, (y - 362) / 100)
        k = min(1, max(0, (e - 1) / 0.5))
        light = ((x - cx) / 240 + (y - top - h * 0.544) / (h * 0.4825)) / 1.6
        r = 8.4 * k * min(1, max(0.42, 0.78 + 0.42 * light))
        if r > 1.3:
            dots.append(_dot(x, y, r))
    return (f'<svg width="{W}" height="{hh}" viewBox="0 0 {W} {hh}" aria-hidden="true">'
            f'<defs><clipPath id="dropclip"><polygon points="{poly}"/></clipPath></defs>'
            f'<path clip-path="url(#dropclip)" d="{"".join(dots)}"/>'
            f'<polygon points="{poly}" fill="none" stroke="#000" stroke-width="5"/></svg>')


def _wave() -> str:
    def f(x):
        a = x / W * 2 * math.pi
        return 78 + 20 * math.sin(a * 1.5 + 0.6) + 7 * math.sin(a * 3.2)

    pts = "L".join(f"{x} {f(x):.1f}" for x in range(0, W + 1, 8))
    dots = []
    for x, y in _grid(0):
        if 6 < x < W - 6 and 4 < y < f(x) + 4:
            r = 7.6 * max(0, 1 - (f(x) - y) / 62) ** 0.9
            if r > 1.2:
                dots.append(_dot(x, y, r))
    return (f'<svg width="{W}" height="104" viewBox="0 8 {W} 104" aria-hidden="true">'
            f'<path d="{"".join(dots)}"/><path d="M{pts}L{W} 130L0 130z"/></svg>')


def _mini(w, h, fill) -> str:
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 28 42" aria-hidden="true">'
            '<path d="M14 3C17 12 25.5 19 25.5 28A11.5 11.5 0 0 1 2.5 28C2.5 19 11 12 14 3z" '
            f'fill="{fill}" stroke="#000" stroke-width="4" stroke-linejoin="round"/></svg>')


ART = {
    "drop": _drop(),
    "wave": _wave(),
    "mini": _mini(28, 42, "#fff"),
    "mini_on": _mini(40, 60, "#000"),
    "on": ('<svg viewBox="0 0 40 40" aria-hidden="true"><rect width="40" height="40" rx="4"/>'
           '<path d="M9 21l8 8L32 12" fill="none" stroke="#fff" stroke-width="6"/></svg>'),
    "off": ('<svg viewBox="0 0 40 40" aria-hidden="true">'
            '<path d="M2 2h36v36H2z" fill="none" stroke="#000" stroke-width="4"/></svg>'),
    "flag": ('<svg width="50" height="32" viewBox="0 0 50 32" aria-hidden="true">'
             '<path d="M1.5 1.5h47v29h-47z" fill="#fff" stroke="#000" stroke-width="3"/>'
             '<path d="M0 0h50v10H0zM0 22h50v3H0z"/></svg>'),
}
