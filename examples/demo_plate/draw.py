"""Чертёж учебной детали, лист A3, единицы - миллиметры листа.

pip install -e ".[dev]"
python examples/demo_plate/draw.py
"""

import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.axes import Axes

W, H = 420, 297
CX, CY = 165, 192  # центр главного вида
SY = 78  # низ разреза
T = 14
THICK, THIN = 1.6, 0.7


def line(ax: Axes, *points: tuple[float, float], lw: float = THICK, style: str = "-") -> None:
    dashes = {"axis": (0, (12, 3, 2, 3)), "-": "-"}[style]
    ax.plot([p[0] for p in points], [p[1] for p in points], color="k", lw=lw, ls=dashes)


def circle(ax: Axes, x: float, y: float, d: float, lw: float = THICK, a: float = 0, b: float = 360,
           style: str = "-") -> None:  # fmt: skip
    steps = [math.radians(a + (b - a) * i / 180) for i in range(181)]
    line(
        ax, *((x + d / 2 * math.cos(s), y + d / 2 * math.sin(s)) for s in steps), lw=lw, style=style
    )


def cross(ax: Axes, x: float, y: float, r: float) -> None:
    line(ax, (x - r, y), (x + r, y), lw=THIN, style="axis")
    line(ax, (x, y - r), (x, y + r), lw=THIN, style="axis")


def text(ax: Axes, x: float, y: float, s: str, size: float = 11, **more: object) -> None:
    ax.text(x, y, s, fontsize=size, **({"ha": "center", "va": "bottom"} | more))  # type: ignore[arg-type]


def arrow(
    ax: Axes, tip: tuple[float, float], tail: tuple[float, float], both: bool = False
) -> None:
    look = "<|-|>" if both else "-|>"
    ax.annotate("", tip, tail, arrowprops={
        "arrowstyle": f"{look},head_length=0.6,head_width=0.18", "lw": THIN, "color": "k",
        "shrinkA": 0, "shrinkB": 0,
    })  # fmt: skip


def across(ax: Axes, x1: float, x2: float, y: float, y0: float, s: str) -> None:
    """Горизонтальный размер: выносные линии от y0."""
    up = 2 if y > y0 else -2
    for x in (x1, x2):
        line(ax, (x, y0), (x, y + up), lw=THIN)
    arrow(ax, (x1, y), (x2, y), both=True)
    text(ax, (x1 + x2) / 2, y + 1, s)


def upright(ax: Axes, y1: float, y2: float, x: float, x0: float, s: str, up: float = 0) -> None:
    side = 2 if x > x0 else -2
    for y in (y1, y2):
        line(ax, (x0, y), (x + side, y), lw=THIN)
    arrow(ax, (x, y1), (x, y2), both=True)
    text(ax, x - 1, (y1 + y2) / 2 + up, s, rotation=90, ha="right", va="center")


def leader(ax: Axes, tip: tuple[float, float], knee: tuple[float, float], length: float,
           above: str, below: str = "") -> None:  # fmt: skip
    arrow(ax, tip, knee)
    end = (knee[0] + length, knee[1])
    line(ax, knee, end, lw=THIN)
    text(ax, (knee[0] + end[0]) / 2, knee[1] + 1, above)
    if below:
        text(ax, (knee[0] + end[0]) / 2, knee[1] - 1, below, va="top")


def rough(ax: Axes, x: float, y: float, s: str) -> None:
    line(ax, (x - 2, y + 3.5), (x, y), (x + 4, y + 7), (x + 17, y + 7), lw=THIN)
    text(ax, x + 5, y + 7.6, s, 9, ha="left")


def around(d: float, count: int, first: float) -> list[tuple[float, float]]:
    angles = [math.radians(first + 360 * i / count) for i in range(count)]
    return [(CX + d / 2 * math.cos(a), CY + d / 2 * math.sin(a)) for a in angles]


def front(ax: Axes) -> None:
    corners = [(100, 30), (70, 60), (-70, 60), (-100, 30), (-100, -30), (-70, -60), (70, -60),
               (100, -30), (100, 30)]  # fmt: skip
    line(ax, *((CX + x, CY + y) for x, y in corners))
    circle(ax, CX, CY, 60)
    line(ax, (CX - 106, CY), (CX + 106, CY), lw=THIN, style="axis")
    line(ax, (CX, CY - 66), (CX, CY + 66), lw=THIN, style="axis")
    circle(ax, CX, CY, 100, THIN, style="axis")
    circle(ax, CX, CY, 76, THIN, style="axis")
    for s in (-1, 1):
        circle(ax, CX + 80 * s, CY, 10)
        cross(ax, CX + 80 * s, CY, 8)
    for x, y in around(100, 4, 45):
        circle(ax, x, y, 11)
        cross(ax, x, y, 8)
    for x, y in around(76, 4, 0):
        circle(ax, x, y, 5)
        circle(ax, x, y, 6, THIN, 10, 280)

    across(ax, CX - 80, CX + 80, CY + 70, CY + 6, "160")
    across(ax, CX - 100, CX + 100, CY + 82, CY + 30, "200")
    upright(ax, CY - 60, CY + 60, CX - 132, CX - 70, "120")
    upright(ax, CY - 30, CY + 30, CX - 108, CX - 100, "60", up=-14)
    # угол среза от продолжения торца
    line(ax, (CX + 100, CY + 30), (CX + 100, CY + 64), lw=THIN)
    circle(ax, CX + 100, CY + 30, 50, THIN, 90, 135)
    text(ax, CX + 97, CY + 57, "45°", 10, ha="right")
    text(ax, CX + 103, CY + 45, "4 среза", 9, ha="left")

    leader(ax, (CX + 80 + 3.5, CY - 3.5), (CX + 116, CY - 22), 64, "2 отв. Ø10H7", "(+0,015)")
    rough(ax, CX + 170, CY - 22, "Ra 1,6")
    x, y = around(100, 4, 45)[3]
    leader(ax, (x + 4, y - 3.9), (CX + 96, CY - 48), 60, "4 отв. Ø11", "на Ø100, под 45° к осям")
    x, y = around(76, 4, 0)[3]
    leader(ax, (x - 2, y - 2.2), (CX - 62, CY - 72), -60, "4 отв. M6-7H, фаска 0,5×45°",
           "на Ø76, фаска сверху")  # fmt: skip
    leader(ax, (CX - 21.2, CY + 21.2), (CX - 14, CY + 14), 0, "")
    line(ax, (CX - 14, CY + 14), (CX + 24, CY + 14), lw=THIN)
    text(ax, CX + 3, CY + 15, "Ø60 +0,19", 10, ha="left")
    for s in (-1, 1):  # след секущей плоскости
        line(ax, (CX + 114 * s, CY), (CX + 121 * s, CY), lw=2.4)
        arrow(ax, (CX + 118 * s, CY + 1), (CX + 118 * s, CY + 12))
        text(ax, CX + 123 * s, CY + 5, "А", 14)


def section(ax: Axes) -> None:
    text(ax, CX, SY + T + 12, "А-А", 14)
    line(ax, (CX - 100, SY), (CX + 100, SY), (CX + 100, SY + T), (CX - 100, SY + T), (CX - 100, SY))
    for a, b in ((-100, -85), (-75, -40.5), (-35.5, -30), (30, 35.5), (40.5, 75), (85, 100)):
        ax.fill([CX + a, CX + b, CX + b, CX + a], [SY, SY, SY + T, SY + T], fill=False,
                hatch="///", lw=THICK, ec="k")  # fmt: skip
    for s in (-1, 1):
        for x in (35, 41):
            line(ax, (CX + s * x, SY), (CX + s * x, SY + T), lw=THIN)
        for x in (38, 80):
            line(ax, (CX + s * x, SY - 4), (CX + s * x, SY + T + 4), lw=THIN, style="axis")
    line(ax, (CX, SY - 4), (CX, SY + T + 4), lw=THIN, style="axis")
    upright(ax, SY, SY + T, CX - 112, CX - 100, "14")
    rough(ax, CX + 50, SY + T, "Ra 3,2")
    line(ax, (CX + 100, SY), (CX + 118, SY), lw=THIN)  # нижняя плоскость, на продолжении
    arrow(ax, (CX + 115, SY), (CX + 115, SY - 9))
    line(ax, (CX + 115, SY - 9), (CX + 121, SY - 9), lw=THIN)
    rough(ax, CX + 121, SY - 9, "Ra 3,2")
    line(ax, (CX + 121, SY - 9), (CX + 140, SY - 9), lw=THIN)
    arrow(ax, (CX + 30, SY + 5), (CX + 10, SY - 15))
    line(ax, (CX + 10, SY - 15), (CX - 28, SY - 15), lw=THIN)
    rough(ax, CX - 25, SY - 15, "Ra 3,2")


def frame(ax: Axes) -> None:
    line(ax, (20, 5), (W - 5, 5), (W - 5, H - 5), (20, H - 5), (20, 5), lw=2)
    rough(ax, 372, 274, "Ra 6,3 ( √ )")
    notes = ["1. Неуказанные предельные отклонения размеров: H14, h14, ±IT14/2.",
             "2. Острые кромки притупить."]  # fmt: skip
    for i, note in enumerate(notes):
        text(ax, 28, 50 - 8 * i, note, 11, ha="left")
    x, y = 230, 5
    line(ax, (x, y), (x, y + 50), (W - 5, y + 50), lw=2)
    line(ax, (x, y + 15), (W - 5, y + 15))
    line(ax, (x + 115, y), (x + 115, y + 50))
    line(ax, (x + 115, y + 35), (W - 5, y + 35))
    line(ax, (x + 150, y + 15), (x + 150, y + 50))
    text(ax, x + 57, y + 28, "Крышка", 20)
    text(ax, x + 57, y + 5, "Сталь 20", 14)
    text(ax, x + 132, y + 39, "Масса, кг", 10)
    text(ax, x + 167, y + 39, "Масштаб", 10)
    text(ax, x + 132, y + 21, "2,05", 14)
    text(ax, x + 167, y + 21, "1:1", 14)
    text(ax, x + 150, y + 5, "MillingAgent, учебная деталь", 9)


def main() -> None:
    figure = plt.figure(figsize=(W / 25.4, H / 25.4))
    ax = figure.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.axis("off")
    frame(ax)
    front(ax)
    section(ax)
    figure.savefig(Path(__file__).with_name("demo_plate.png"), dpi=150)


if __name__ == "__main__":
    main()
