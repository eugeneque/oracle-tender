"""Отчёт по пользователю в PDF (10.12.2026, раздел 185 ARCHITECTURE.md).

Тот же набор, что на странице пользователя (`pages/UserDetail.tsx`): данные учётной записи, карточка
активности с сеткой за год и четырьмя показателями, обращения к модели по областям, правки ответов ИИ и
автозаполнения — и весь журнал действий за выбранный период со сводкой по видам (14.12.2026: раньше —
25 последних действий, и выгрузка выглядела «только за этот месяц»). Вид — светлая тема интерфейса: белые карточки с тонкой рамкой,
Inter, синий Совы и те же ступени сетки. Рисуется на сервере (reportlab), а не снимком экрана: текст в
файле выделяется и ищется, файл весит десятки килобайт и печатается на белом при любой теме интерфейса.

В шапке каждого отчёта — когда (дата и время по Москве) и кем он сформирован: распечатка уходит из
системы, и без этого непонятно, на какой момент цифры и кто их выгрузил.
"""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from pathlib import Path

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from sqlalchemy.orm import Session

from app.models.user import User
from app.services import user_activity_service
from app.services.user_activity_service import MSK

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
REGULAR, MEDIUM, SEMIBOLD, BOLD = "Inter", "Inter-Medium", "Inter-SemiBold", "Inter-Bold"


def _register_fonts() -> None:
    if REGULAR in pdfmetrics.getRegisteredFontNames():
        return
    for name, file in ((REGULAR, "Inter-Regular.ttf"), (MEDIUM, "Inter-Medium.ttf"), (SEMIBOLD, "Inter-SemiBold.ttf"), (BOLD, "Inter-Bold.ttf")):
        pdfmetrics.registerFont(TTFont(name, str(FONTS / file)))


# Светлая тема интерфейса (zinc + акцент Совы #185DF1, `boardui.tailwind.js`).
TEXT = HexColor("#18181B")
TEXT_2 = HexColor("#52525B")
MUTED = HexColor("#71717A")
FAINT = HexColor("#A1A1AA")
BORDER = HexColor("#E4E4E7")
LINE = HexColor("#F0F0F2")
TILE = HexColor("#F4F4F5")
ACCENT = HexColor("#185DF1")
# Ступени сетки активности — как `.contribution-cell[data-tier]` светлой темы (accent-200…700); пустая
# ячейка светлее, чем в интерфейсе (neutral-200 вместо 300): на бумаге 300 читается как заливка.
TIERS = [HexColor(c) for c in ("#E5E5E5", "#C6D8FC", "#4A82F5", "#185DF1", "#1550D0", "#1149C4")]
CHIP = {
    "blue": (HexColor("#E3ECFD"), HexColor("#1550D0")),
    "purple": (HexColor("#F3E8FF"), HexColor("#7E22CE")),
    "green": (HexColor("#DCFCE7"), HexColor("#15803D")),
    "red": (HexColor("#FEE2E2"), HexColor("#B91C1C")),
    "amber": (HexColor("#FEF3C7"), HexColor("#B45309")),
    "neutral": (HexColor("#ECECEE"), HexColor("#52525B")),
}
ROLE_LABELS = {
    "admin": "Администратор",
    "tender_specialist": "Тендерный специалист",
    "analyst": "Аналитик",
    "user": "Пользователь",
    "manager": "Менеджер",
}
ROLE_CHIP = {"admin": "purple", "tender_specialist": "amber", "analyst": "blue", "user": "neutral", "manager": "green"}
KIND_CHIP = {"analysis": "blue", "ai_review": "purple", "export": "green", "catalog": "amber", "analytics": "amber"}
WEEKDAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]

# Знак Совы — пиксельная сова из `frontend/src/components/Logo.tsx` (исходник 784 × 615), на плашке с
# градиентом `.brand-gradient`, как в левом верхнем углу интерфейса.
OWL_VIEWBOX = (784, 615)
OWL_PATHS = (
    "M102.672 34.7662H135.202V69.3292H33.5464V34.5629L0 35.7828V68.3126L33.5464 69.5325V103.892H102.672V136.422H33.5464V170.985H68.1093V205.548H169.765V240.314L102.672 239.094V272.641L170.375 273.047L237.874 273.657L239.094 307.203H169.765V341.766H271.217L272.437 374.703L305.984 374.906L339.53 375.313L340.75 408.859H204.328V443.422H169.765V408.656L136.219 409.876V442.406L169.765 443.625V477.985H67.906L69.1259 511.328L109.788 510.921C132.152 510.718 154.72 510.515 160.209 510.515H169.765V477.985H238.891V510.515H204.328V545.078L170.375 545.484L136.219 546.094V578.624L170.375 579.234L204.328 579.641V545.078H271.217L272.437 512.345L299.884 512.141C314.929 512.141 330.381 511.531 334.041 511.125L340.546 510.108V477.985H375.109V545.078H340.546V579.641H375.109V614.204H407.639L407.843 605.461C408.046 600.785 408.249 594.076 408.656 590.823C409.469 580.251 408.452 579.641 391.171 579.641H375.109V545.078H407.639V579.641H442.202V510.515H407.639V477.985H441.999L443.219 511.531H475.749L476.358 477.375L476.765 443.422H511.328V408.859H543.655L544.874 375.313L578.421 374.093V408.859H647.75L646.53 375.313L612.984 374.093V341.766H578.421V307.203H442.202V272.641H647.547V240.111H680.076V205.548H714.639V170.985H749.202V136.422H783.765V103.892L772.176 103.689C765.671 103.486 757.945 103.486 754.895 103.689L749.202 103.892V69.3292H680.076V34.7662H613.187L611.967 1.21991L578.421 0V34.7662H612.984V69.3292H647.75L646.53 102.469L612.577 102.672L578.421 103.079V69.3292H543.655L544.874 102.876L578.421 104.095V136.422H511.735L511.125 144.961C510.718 149.84 510.515 157.566 510.921 162.242L511.531 170.985H543.858V205.344L510.921 206.564L510.515 222.829L510.311 239.094L443.219 239.907L441.999 272.641H375.109V205.548H340.546V136.422H305.984V120.36C305.984 109.382 305.17 104.095 303.544 103.486C302.121 102.876 279.146 102.876 252.716 103.079L204.328 103.892V69.3292H169.765V34.9695L136.219 33.7497L136.015 17.4848V1.21991L102.672 0V34.7662ZM169.765 102.876H136.219L134.999 69.3292H169.765V102.876ZM442.202 341.766H407.639V307.203H442.202V341.766ZM271.421 477.985H238.891V443.422H271.421V477.985Z",
    "M68.11 443.421H102.673V408.858H68.11V443.421Z",
    "M476.765 545.077H511.531L510.312 511.53L476.765 510.311V545.077Z",
)

PAGE_W, PAGE_H = A4
MARGIN = 36
CONTENT_W = PAGE_W - 2 * MARGIN
FOOTER_H = 28


# ─────────────────────────────────────────────────────────────────── форматирование


def _num(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _compact(value: int) -> str:
    """Как `compactNumber` в интерфейсе: 12 345 → «12,3 тыс.», 1 234 567 → «1,2 млн»."""

    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " млн"
    if value >= 10_000:
        return f"{value / 1_000:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " тыс."
    return _num(value)


def _when(value: datetime | None, *, seconds: bool = False) -> str:
    if value is None:
        return "—"
    return value.astimezone(MSK).strftime("%d.%m.%Y, %H:%M:%S" if seconds else "%d.%m.%Y, %H:%M")


def _delta(current: int, previous: int, suffix: str) -> tuple[str, str] | None:
    """Как `percentDelta`: без базы для сравнения — без метки."""

    if previous <= 0:
        return None
    change = round((current - previous) / previous * 100)
    return f"{'+' if change > 0 else ''}{change} % {suffix}", "green" if change > 0 else "red" if change < 0 else "neutral"


def _fit(text: str, font: str, size: float, width: float) -> str:
    """Обрезка с многоточием по ширине — как `truncate` в таблицах интерфейса."""

    if pdfmetrics.stringWidth(text, font, size) <= width:
        return text
    while text and pdfmetrics.stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _initials(name: str) -> str:
    parts = [part for part in name.split() if part]
    return "".join(part[0] for part in parts[:2]).upper() or "?"



def _svg_path(c, d: str, x: float, y: float, scale: float):
    """Путь SVG (абсолютные M/L/H/V/C/Z — других в знаке нет) → путь reportlab; ось Y перевёрнута."""

    path = c.beginPath()
    tokens = re.findall(r"[MLHVCZ]|-?\d*\.?\d+", d)
    cx = cy = 0.0
    i = 0
    command = ""
    point = lambda px, py: (x + px * scale, y - py * scale)  # noqa: E731
    while i < len(tokens):
        if tokens[i].isalpha():
            command = tokens[i]
            i += 1
            if command == "Z":
                path.close()
                continue
        if command == "M":
            cx, cy = float(tokens[i]), float(tokens[i + 1])
            path.moveTo(*point(cx, cy))
            i += 2
            command = "L"
        elif command == "L":
            cx, cy = float(tokens[i]), float(tokens[i + 1])
            path.lineTo(*point(cx, cy))
            i += 2
        elif command == "H":
            cx = float(tokens[i])
            path.lineTo(*point(cx, cy))
            i += 1
        elif command == "V":
            cy = float(tokens[i])
            path.lineTo(*point(cx, cy))
            i += 1
        elif command == "C":
            x1, y1, x2, y2, cx, cy = (float(tokens[i + k]) for k in range(6))
            path.curveTo(*point(x1, y1), *point(x2, y2), *point(cx, cy))
            i += 6
        else:  # pragma: no cover — незнакомая команда: знак не должен ронять отчёт
            break
    return path


def _logo(c, x: float, top: float, size: float) -> None:
    """Плашка-знак: скруглённый квадрат с градиентом бренда и белой совой по центру."""

    c.saveState()
    clip = c.beginPath()
    clip.roundRect(x, top - size, size, size, size * 0.32)
    c.clipPath(clip, stroke=0, fill=0)
    # 160° как в CSS: светлее сверху слева, темнее снизу справа.
    c.linearGradient(x, top, x + size * 0.6, top - size, (HexColor("#2A6BF3"), HexColor("#185DF1"), HexColor("#0F3B9B")), (0, 0.45, 1), extend=True)
    c.restoreState()
    owl_h = size * 20 / 44
    scale = owl_h / OWL_VIEWBOX[1]
    owl_w = OWL_VIEWBOX[0] * scale
    ox, oy = x + (size - owl_w) / 2, top - (size - owl_h) / 2
    c.setFillColor(HexColor("#FAFAFA"))
    for d in OWL_PATHS:
        c.drawPath(_svg_path(c, d, ox, oy, scale), stroke=0, fill=1, fillMode=1)  # nonzero, как в SVG


# ─────────────────────────────────────────────────────────────────── холст


class _NumberedCanvas(rl_canvas.Canvas):
    """Подвал «стр. N из M»: число страниц известно только в конце, поэтому страницы копятся и
    подвал дорисовывается при сохранении (обычный приём reportlab)."""

    def __init__(self, *args, footer: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self._pages: list[dict] = []
        self._footer = footer

    def showPage(self):  # noqa: N802 — имя метода reportlab
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self.setStrokeColor(BORDER)
            self.setLineWidth(0.5)
            self.line(MARGIN, FOOTER_H, PAGE_W - MARGIN, FOOTER_H)
            self.setFont(REGULAR, 7.5)
            self.setFillColor(FAINT)
            self.drawString(MARGIN, FOOTER_H - 11, self._footer)
            self.drawRightString(PAGE_W - MARGIN, FOOTER_H - 11, f"стр. {self._pageNumber} из {total}")
            super().showPage()
        super().save()


class _Report:
    def __init__(self, c: _NumberedCanvas):
        self.c = c
        self.y = PAGE_H - MARGIN

    # Координаты — сверху вниз, как в вёрстке: `self.y` — верх следующего блока.
    def ensure(self, height: float) -> None:
        if self.y - height < FOOTER_H + 12:
            self.c.showPage()
            self.y = PAGE_H - MARGIN

    def text(self, x, y, value, font=REGULAR, size=9, color=TEXT, align="left"):
        self.c.setFont(font, size)
        self.c.setFillColor(color)
        if align == "right":
            self.c.drawRightString(x, y, value)
        elif align == "center":
            self.c.drawCentredString(x, y, value)
        else:
            self.c.drawString(x, y, value)

    def card(self, x, top, width, height, fill=white):
        self.c.setFillColor(fill)
        self.c.setStrokeColor(BORDER)
        self.c.setLineWidth(0.75)
        self.c.roundRect(x, top - height, width, height, 10, stroke=1, fill=1)

    def chip(self, x, baseline, label, color="neutral", size=7.5) -> float:
        """Плашка `Chip` BoardUI; возвращает ширину."""

        bg, fg = CHIP.get(color, CHIP["neutral"])
        width = pdfmetrics.stringWidth(label, MEDIUM, size) + 10
        self.c.setFillColor(bg)
        self.c.roundRect(x, baseline - 3.5, width, size + 6, (size + 6) / 2, stroke=0, fill=1)
        self.text(x + 5, baseline, label, MEDIUM, size, fg)
        return width

    def card_title(self, x, top, title, right: str | None = None, width: float = CONTENT_W):
        self.text(x + 14, top - 20, title, SEMIBOLD, 10.5)
        if right:
            self.text(x + width - 14, top - 20, right, REGULAR, 8, MUTED, "right")


# ─────────────────────────────────────────────────────────────────── блоки


def _period_text(date_from: date | None, date_to: date | None, first_at: datetime | None) -> str:
    """«за всё время (с 30.11.2026)», «с 01.12.2026», «по 10.12.2026», «01.12.2026 — 10.12.2026»."""

    fmt = "%d.%m.%Y"
    if date_from and date_to:
        return f"за {date_from.strftime(fmt)}" if date_from == date_to else f"за {date_from.strftime(fmt)} — {date_to.strftime(fmt)}"
    if date_from:
        return f"с {date_from.strftime(fmt)}"
    if date_to:
        return f"по {date_to.strftime(fmt)}"
    if first_at:
        return f"за всё время (с {first_at.astimezone(MSK).strftime(fmt)})"
    return "за всё время"


def _header(r: _Report, user: User, author: User, now: datetime, period: str) -> None:
    c = r.c
    # Знак и название, как в левом верхнем углу интерфейса, справа — когда и кем сформирован.
    _logo(c, MARGIN, r.y, 30)
    wordmark = c.beginText(MARGIN + 40, r.y - 13)
    wordmark.setFont(MEDIUM, 11)
    wordmark.setCharSpace(11 * 0.16)
    wordmark.setFillColor(TEXT)
    wordmark.textOut("SOVA")
    # Разрядка живёт в состоянии холста и после drawText перешла бы на весь текст страницы.
    wordmark.setCharSpace(0)
    c.drawText(wordmark)
    r.text(MARGIN + 40, r.y - 26, f"Отчёт об активности пользователя {period}", REGULAR, 8.5, MUTED)
    r.text(PAGE_W - MARGIN, r.y - 12, f"Сформирован {now.strftime('%d.%m.%Y')} в {now.strftime('%H:%M')} (МСК)", MEDIUM, 8, TEXT_2, "right")
    r.text(PAGE_W - MARGIN, r.y - 24, f"Сформировал: {author.full_name} ({author.username})", REGULAR, 8, MUTED, "right")
    r.y -= 40
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.5)
    c.line(MARGIN, r.y, PAGE_W - MARGIN, r.y)
    r.y -= 18

    # Аватар, имя, логин, роль и статус — как шапка страницы пользователя.
    size = 46
    cx, cy = MARGIN + size / 2, r.y - size / 2
    drawn = False
    if user.avatar:
        try:
            image = ImageReader(io.BytesIO(user.avatar))
            c.saveState()
            path = c.beginPath()
            path.circle(cx, cy, size / 2)
            c.clipPath(path, stroke=0, fill=0)
            c.drawImage(image, MARGIN, r.y - size, size, size, mask="auto")
            c.restoreState()
            drawn = True
        except Exception:  # noqa: BLE001 — битая картинка аватара не должна ронять отчёт
            drawn = False
    if not drawn:
        c.setFillColor(ACCENT)
        c.circle(cx, cy, size / 2, stroke=0, fill=1)
        r.text(cx, cy - 6, _initials(user.full_name), SEMIBOLD, 15, white, "center")

    x = MARGIN + size + 14
    r.text(x, r.y - 18, _fit(user.full_name, SEMIBOLD, 17, CONTENT_W - size - 14), SEMIBOLD, 17)
    r.text(x, r.y - 34, user.username, REGULAR, 9.5, MUTED)
    role = user.role.value if hasattr(user.role, "value") else str(user.role)
    chip_x = x + pdfmetrics.stringWidth(user.username, REGULAR, 9.5) + 10
    chip_x += r.chip(chip_x, r.y - 34, ROLE_LABELS.get(role, role), ROLE_CHIP.get(role, "neutral")) + 10
    c.setFillColor(HexColor("#22C55E") if user.is_active else HexColor("#EF4444"))
    c.circle(chip_x + 3, r.y - 31, 3, stroke=0, fill=1)
    r.text(chip_x + 10, r.y - 34, "Активен" if user.is_active else "Заблокирован", REGULAR, 8.5, TEXT_2)
    r.y -= size + 16


def _profile(r: _Report, user: User, is_system: bool) -> None:
    fields = [
        ("Логин", user.username),
        ("Роль", ROLE_LABELS.get(user.role.value if hasattr(user.role, "value") else str(user.role), "—")),
        ("Последний заход", _when(user.last_seen_at) if user.last_seen_at else "не заходил"),
        ("Добавлен", user.created_at.astimezone(MSK).strftime("%d.%m.%Y") if user.created_at else "—"),
    ]
    if is_system:
        fields.append(("Учётная запись", "системная"))
    height = 58
    r.ensure(height)
    r.card(MARGIN, r.y, CONTENT_W, height)
    column = CONTENT_W / len(fields)
    for index, (label, value) in enumerate(fields):
        x = MARGIN + 14 + index * column
        r.text(x, r.y - 22, label, REGULAR, 8, MUTED)
        r.text(x, r.y - 39, _fit(value, MEDIUM, 10, column - 18), MEDIUM, 10)
        if index:
            r.c.setStrokeColor(LINE)
            r.c.line(x - 10, r.y - 12, x - 10, r.y - height + 12)
    r.y -= height + 12


def _contributions(r: _Report, stats: dict) -> None:
    contributions = stats["contributions"]
    days = contributions["days"]
    ai = stats["ai"]
    busiest = stats["busiest_weekday"]
    height = 252
    r.ensure(height)
    top = r.y
    r.card(MARGIN, top, CONTENT_W, height)
    x0 = MARGIN + 16

    r.text(x0, top - 22, "Действий за год", REGULAR, 9, MUTED)
    total = _num(contributions["year_total"])
    r.text(x0, top - 46, total, SEMIBOLD, 22)
    delta = _delta(contributions["month_total"], contributions["prev_month_total"], "за месяц")
    if delta:
        r.chip(x0 + pdfmetrics.stringWidth(total, SEMIBOLD, 22) + 10, top - 43, delta[0], delta[1], 8)

    tiles = [
        ("Токенов ИИ за месяц", _compact(ai["month_tokens"])),
        ("Обращений к ИИ за месяц", _num(ai["month_calls"])),
        ("Самый активный день", WEEKDAYS[busiest["weekday"]] if busiest else "—"),
        ("Лучшая серия", f"{stats['longest_streak']} дн."),
    ]
    gap = 8
    tile_w = (CONTENT_W - 32 - gap * 3) / 4
    for index, (label, value) in enumerate(tiles):
        tx = x0 + index * (tile_w + gap)
        r.c.setFillColor(TILE)
        r.c.roundRect(tx, top - 104, tile_w, 42, 8, stroke=0, fill=1)
        r.text(tx + 10, top - 81, _fit(value, MEDIUM, 12, tile_w - 20), MEDIUM, 12)
        label_size = 7.5 if pdfmetrics.stringWidth(label, REGULAR, 7.5) <= tile_w - 20 else 6.8
        r.text(tx + 10, top - 96, _fit(label, REGULAR, label_size, tile_w - 20), REGULAR, label_size, MUTED)

    r.text(x0, top - 126, "Активность", REGULAR, 9, TEXT_2)
    r.text(MARGIN + CONTENT_W - 16, top - 126, f"активных дней: {stats['active_days']}", REGULAR, 8, MUTED, "right")

    # Сетка: недели столбцами, пн…вс строками; ступень — доля от самого активного дня (как в интерфейсе).
    label_w = 18
    weeks = (len(days) + 6) // 7
    cell_gap = 2
    cell = (CONTENT_W - 32 - label_w - cell_gap * (weeks - 1)) / weeks
    cell = min(cell, 9)
    grid_top = top - 138
    peak = max([day["count"] for day in days] or [0]) or 1
    for row, label in enumerate(["Пн", "", "Ср", "", "Пт", "", ""]):
        if label:
            r.text(x0, grid_top - row * (cell + cell_gap) - cell + 1.5, label, REGULAR, 6.5, MUTED)
    previous_month = -1
    for index, day in enumerate(days):
        column, row = divmod(index, 7)
        count = day["count"]
        tier = 0 if count <= 0 else min(5, max(1, -(-count * 5 // peak)))
        cx = x0 + label_w + column * (cell + cell_gap)
        cy = grid_top - row * (cell + cell_gap) - cell
        r.c.setFillColor(TIERS[tier])
        r.c.roundRect(cx, cy, cell, cell, 1.8, stroke=0, fill=1)
        if row == 0:
            current = date.fromisoformat(day["date"])
            if current.month != previous_month:
                if column < weeks - 2 and (column > 0 or current.day <= 7):
                    r.text(cx, grid_top - 7 * (cell + cell_gap) - 6, MONTHS[current.month - 1], REGULAR, 6.5, MUTED)
                previous_month = current.month

    # Легенда «Меньше → Больше».
    legend_y = top - height + 14
    lx = MARGIN + CONTENT_W - 16
    r.text(lx, legend_y, "Больше", REGULAR, 7, MUTED, "right")
    lx -= pdfmetrics.stringWidth("Больше", REGULAR, 7) + 4
    for tier in reversed(TIERS):
        lx -= 8
        r.c.setFillColor(tier)
        r.c.roundRect(lx, legend_y - 1, 7, 7, 1.5, stroke=0, fill=1)
        lx -= 2
    r.text(lx - 2, legend_y, "Меньше", REGULAR, 7, MUTED, "right")
    r.text(x0, legend_y, "Действия — то, что сделано руками: изменения, запуски разбора, выгрузки, входы.", REGULAR, 7, FAINT)
    r.y -= height + 12


def _ai_areas(r: _Report, ai: dict) -> None:
    areas = ai["areas"]
    rows = max(1, len(areas))
    height = 40 + rows * 26 + 6
    r.ensure(height)
    top = r.y
    r.card(MARGIN, top, CONTENT_W, height)
    r.card_title(MARGIN, top, "Модель ИИ по областям", f"{_num(ai['total_calls'])} обращений")
    if not areas:
        r.text(MARGIN + CONTENT_W / 2, top - 50, "Пока не обращался к модели", REGULAR, 9, MUTED, "center")
    peak = max([area["calls"] for area in areas] or [1]) or 1
    bar_w = CONTENT_W - 28
    for index, area in enumerate(areas):
        y = top - 44 - index * 26
        r.text(MARGIN + 14, y, _fit(area["label"], REGULAR, 9, bar_w - 140), REGULAR, 9)
        r.text(MARGIN + 14 + bar_w, y, f"{_num(area['calls'])} · {_compact(area['tokens'])} ток.", REGULAR, 8.5, MUTED, "right")
        r.c.setFillColor(LINE)
        r.c.roundRect(MARGIN + 14, y - 10, bar_w, 4, 2, stroke=0, fill=1)
        r.c.setFillColor(ACCENT)
        r.c.roundRect(MARGIN + 14, y - 10, max(4, bar_w * area["calls"] / peak), 4, 2, stroke=0, fill=1)
    r.y -= height + 12


def _table(r: _Report, title: str, columns: list[tuple[str, float, str]], rows: list[list], *, right: str | None = None,
           empty: str = "Нет данных", row_h: float = 22) -> None:
    """Таблица в карточке: шапка 12 px серым, строки с тонкой линией — `TableFrame` BoardUI.

    `columns` — (заголовок, доля ширины, выравнивание); ячейка — строка или ('chip', текст, цвет).
    Длинная таблица переносится на следующую страницу с повтором шапки.
    """

    inner = CONTENT_W - 28
    widths = [inner * share for _, share, _ in columns]
    head_h = 40 + 20
    index = 0
    first = True
    while first or index < len(rows):
        r.ensure(head_h + row_h * min(3, max(1, len(rows) - index)) + 8)
        fit = int((r.y - (FOOTER_H + 12) - head_h - 8) // row_h)
        chunk = rows[index : index + max(1, fit)] if rows else []
        height = head_h + max(1, len(chunk)) * row_h + 6
        top = r.y
        r.card(MARGIN, top, CONTENT_W, height)
        r.card_title(MARGIN, top, title if first else f"{title} (продолжение)", right if first else None)
        x = MARGIN + 14
        for (label, _, align), width in zip(columns, widths):
            r.text(x + (width if align == "right" else 0), top - 46, label, MEDIUM, 7.5, MUTED, align)
            x += width
        r.c.setStrokeColor(BORDER)
        r.c.setLineWidth(0.5)
        r.c.line(MARGIN, top - head_h + 6, MARGIN + CONTENT_W, top - head_h + 6)
        if not chunk:
            r.text(MARGIN + CONTENT_W / 2, top - head_h - 9, empty, REGULAR, 9, MUTED, "center")
        for number, row in enumerate(chunk):
            baseline = top - head_h - number * row_h - 9
            x = MARGIN + 14
            for (label, _, align), width, cell in zip(columns, widths, row):
                if isinstance(cell, tuple) and cell[0] == "chip":
                    r.chip(x, baseline, _fit(cell[1], MEDIUM, 7.5, width - 14), cell[2])
                else:
                    text, color = (cell, TEXT) if not isinstance(cell, tuple) else (cell[0], cell[1])
                    anchor = x + width if align == "right" else x
                    r.text(anchor, baseline, _fit(str(text), REGULAR, 8.5, width - 8), REGULAR, 8.5, color, align)
                x += width
            if number < len(chunk) - 1:
                r.c.setStrokeColor(LINE)
                r.c.line(MARGIN + 1, baseline - 8, MARGIN + CONTENT_W - 1, baseline - 8)
        r.y -= height + 12
        index += len(chunk)
        first = False


def build(
    db: Session,
    user: User,
    author: User,
    *,
    is_system: bool = False,
    now: datetime | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> bytes:
    """PDF-отчёт по пользователю `user`, сформированный `author`; действия — за `date_from`…`date_to`
    (дни по Москве, включительно; без границ — за всё время)."""

    _register_fonts()
    now = (now or datetime.now(MSK)).astimezone(MSK)
    stats = user_activity_service.user_stats(db, user)
    actions = user_activity_service.report_actions(db, user.id, date_from=date_from, date_to=date_to)
    period = _period_text(date_from, date_to, actions["first_at"])

    buffer = io.BytesIO()
    footer = f"Сова · {user.full_name} · {period} · сформирован {now.strftime('%d.%m.%Y %H:%M')} МСК, {author.full_name}"
    c = _NumberedCanvas(buffer, pagesize=A4, footer=footer)
    c.setTitle(f"Активность пользователя — {user.full_name}")
    c.setAuthor(author.full_name)
    c.setCreator("Сова")
    r = _Report(c)

    _header(r, user, author, now, period)
    _profile(r, user, is_system)
    _contributions(r, stats)
    _ai_areas(r, stats["ai"])

    _table(
        r,
        "Правки ответов ИИ и автозаполнения",
        [("Область", 0.52, "left"), ("Всего", 0.14, "right"), ("30 дней", 0.14, "right"), ("Последняя", 0.20, "right")],
        [
            [
                (row["label"] + ("" if row["available"] else " — нет доступа"), TEXT if row["available"] else MUTED),
                _num(row["total"]),
                _num(row["month"]),
                row["last_at"].astimezone(MSK).strftime("%d.%m.%Y") if row["last_at"] else "—",
            ]
            for row in stats["work"]
        ],
    )
    # Сводка — чтобы по отчёту за год было видно, чем человек занимался, не листая сотни строк.
    _table(
        r,
        "Действия по видам",
        [("Действие", 0.50, "left"), ("Раздел", 0.20, "left"), ("Сколько раз", 0.14, "right"), ("Последнее", 0.16, "right")],
        [
            [
                row["label"],
                ("chip", row["kind_label"], KIND_CHIP.get(row["kind"], "neutral")),
                _num(row["count"]),
                (row["last_at"].astimezone(MSK).strftime("%d.%m.%Y"), TEXT_2),
            ]
            for row in actions["summary"]
        ],
        right=period,
        empty="Действий за период нет",
    )
    _table(
        r,
        "Все действия",
        [("Дата и время", 0.19, "left"), ("Действие", 0.37, "left"), ("Раздел", 0.20, "left"), ("Закупка", 0.24, "left")],
        [
            [
                (_when(item["created_at"], seconds=True), TEXT_2),
                item["label"],
                ("chip", item["kind_label"], KIND_CHIP.get(item["kind"], "neutral")),
                (item["tender_title"] or "Закупка удалена", TEXT_2) if item["tender_id"] else ("—", FAINT),
            ]
            for item in actions["items"]
        ],
        right=f"{_num(len(actions['items']))} {period}",
        empty="Действий за период нет",
    )
    c.showPage()
    c.save()
    return buffer.getvalue()
