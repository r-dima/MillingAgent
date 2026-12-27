"""Траектории 2.5D. Координаты центра инструмента, мм. Фрезерование попутное."""

import math
from collections.abc import Sequence
from typing import Literal

from milling_agent.core.machine import Machine
from milling_agent.core.program import Arc, Drill, Line, Move, Operation, Rapid
from milling_agent.core.tools import Tool

Point = tuple[float, float]
SAFE_Z = 50.0
CLEAR_Z = 5.0


def _operation(
    name: str, tool: Tool, machine: Machine, moves: list[Move], *, slot: bool = False
) -> Operation:
    return Operation(
        name=name,
        tool_number=tool.number,
        tool_name=tool.name,
        rpm=tool.cutting(machine, slot=slot).rpm,
        coolant=tool.coolant,
        moves=(*moves, Rapid(z=SAFE_Z)),
    )


def depth_levels(top: float, bottom: float, max_ap: float) -> list[float]:
    """Равные проходы по глубине, не глубже max_ap."""
    if bottom >= top or max_ap <= 0:
        raise ValueError("Дно должно быть ниже верха, глубина прохода больше нуля")
    count = math.ceil((top - bottom) / max_ap - 1e-9)
    return [top - (top - bottom) * (i + 1) / count for i in range(count)]


def face(
    tool: Tool,
    machine: Machine,
    *,
    size: Point,
    levels: Sequence[float],
    name: str,
    overlap: float = 0.25,
) -> Operation:
    """Плоскость прямоугольника с центром в нуле, строчками вдоль X."""
    length, width = size
    feed = tool.cutting(machine).feed_mm_min
    rows = max(1, math.ceil(width / (tool.diameter * (1 - overlap))))
    pitch = width / rows
    ys = [-width / 2 + pitch * (i + 0.5) for i in range(rows)]
    x = length / 2 + tool.radius + 3
    moves: list[Move] = [Rapid(x=-x, y=ys[0], z=SAFE_Z)]
    for level in levels:
        side = -1
        moves += [Rapid(x=-x, y=ys[0]), Rapid(z=level)]
        for y in ys:
            moves += [Line(y=y, feed=feed), Line(x=-side * x, feed=feed)]
            side = -side
        moves.append(Rapid(z=SAFE_Z))
    return _operation(name, tool, machine, moves)


def holes(
    tool: Tool,
    machine: Machine,
    *,
    points: Sequence[Point],
    z_bottom: float,
    name: str,
    cycle: Literal["drill", "tap", "bore"] = "drill",
) -> Operation:
    x, y = points[0]
    return _operation(
        name,
        tool,
        machine,
        [
            Rapid(x=x, y=y, z=SAFE_Z),
            Rapid(z=CLEAR_Z),
            Drill(
                cycle=cycle,
                points=tuple(points),
                z_bottom=z_bottom,
                z_retract=2.0,
                feed=tool.cutting(machine).feed_mm_min,
            ),
        ],
    )


def _circle(center: Point, r: float, feed: float, z: float | None = None) -> Arc:
    """Полный круг против часовой из точки (cx + r, cy); с z - виток спирали."""
    return Arc(x=center[0] + r, y=center[1], z=z, i=-r, j=0, clockwise=False, feed=feed)


def circular_pocket(
    tool: Tool,
    machine: Machine,
    *,
    center: Point,
    diameter: float,
    top: float,
    bottom: float,
    max_ap: float,
    helix_pitch: float,
    name: str,
    compensate: bool = False,
) -> Operation:
    """Круглая выемка: врезание по спирали, затем круги к стенке.

    compensate - круг по стенке идёт с коррекцией на радиус.
    """
    last = diameter / 2 - tool.radius
    if last <= 0:
        raise ValueError(f"{tool.name} не проходит в D{diameter:g}")
    # Для G41 нужен прямой подход к стенке, поэтому спираль до неё не доходит.
    entry = min(last / 2 if compensate else last, tool.radius * 0.6)
    full = tool.cutting(machine).feed_mm_min
    slot = tool.cutting(machine, slot=True).feed_mm_min

    def inner(feed: float, r: float) -> float:
        # Подача задаётся по центру, а режет кромка: на внутренней дуге она идёт быстрее.
        return feed * r / (r + tool.radius)

    steps = max(0, math.ceil((last - entry) / (tool.radius) - 1e-9))
    radii = [entry + (last - entry) * (i + 1) / steps for i in range(steps)]
    cx, cy = center
    moves: list[Move] = [Rapid(x=cx + entry, y=cy, z=SAFE_Z), Rapid(z=top + 1)]
    z = top
    for level in depth_levels(top, bottom, max_ap):
        moves += [Rapid(x=cx + entry, y=cy), Line(z=z + 0.2, feed=slot)]
        for turn in depth_levels(z + 0.2, level, helix_pitch):
            moves.append(_circle(center, entry, inner(slot, entry), turn))
        moves.append(_circle(center, entry, inner(slot, entry)))
        for r in radii:
            on = "on" if compensate and r == radii[-1] else None
            moves += [
                Line(x=cx + r, feed=slot, compensation=on),
                _circle(center, r, inner(full, r)),
            ]
        off = "off" if compensate else None
        moves += [Line(x=cx + entry, feed=full, compensation=off), Rapid(z=top + 1)]
        z = level
    return _operation(name, tool, machine, moves)


def trepan(
    tool: Tool,
    machine: Machine,
    *,
    center: Point,
    diameter: float,
    bottom: float,
    pitch: float,
    name: str,
) -> Operation:
    """Кольцевой рез: диск внутри остаётся целым, его держат болты."""
    r = diameter / 2 - tool.radius
    if r <= tool.radius:
        raise ValueError(f"{tool.name}: в D{diameter:g} диска не остаётся")
    slot = tool.cutting(machine, slot=True).feed_mm_min
    feed = slot * r / (r + tool.radius)
    x, y = center
    moves: list[Move] = [Rapid(x=x + r, y=y, z=SAFE_Z), Rapid(z=1.5), Line(z=0.2, feed=slot)]
    moves += [_circle(center, r, feed, z) for z in depth_levels(0.2, bottom, pitch)]
    moves.append(_circle(center, r, feed))
    return _operation(name, tool, machine, moves, slot=True)


def round_wall(
    tool: Tool, machine: Machine, *, center: Point, diameter: float, bottom: float, name: str
) -> Operation:
    """Чистовой круг по стенке на всю глубину, с коррекцией на радиус G41."""
    r = diameter / 2 - tool.radius
    if r <= 1:
        raise ValueError(f"{tool.name}: в D{diameter:g} нет места для подхода к стенке")
    feed = tool.cutting(machine).feed_mm_min
    inner = feed * r / (r + tool.radius)
    x, y = center
    moves: list[Move] = [Rapid(x=x + r - 1, y=y, z=SAFE_Z), Rapid(z=1), Line(z=bottom, feed=feed)]
    moves += [Line(x=x + r, feed=inner, compensation="on"), _circle(center, r, inner)]
    moves += [Line(x=x + r - 1, feed=inner, compensation="off")]
    return _operation(name, tool, machine, moves)


def ring_relief(
    tool: Tool,
    machine: Machine,
    *,
    center: Point,
    inner: float,
    outer: float,
    depth: float,
    name: str,
) -> Operation:
    """Понижение в плите под сквозным резом. inner - радиус островка, 0 - выбрать всё."""
    last = outer - tool.radius
    first = inner + tool.radius if inner else min(last, tool.radius * 0.6)
    if last < first - 1e-9 or last <= 0:
        raise ValueError(f"{tool.name} не проходит в понижение шириной {outer - inner:g}")
    slot = tool.cutting(machine, slot=True).feed_mm_min
    count = math.ceil((last - first) / tool.radius - 1e-9)
    radii = [first + (last - first) * i / count for i in range(count + 1)] if count else [first]
    x, y = center
    moves: list[Move] = [Rapid(x=x + first, y=y, z=SAFE_Z), Rapid(z=1.5), Line(z=0.2, feed=slot)]
    moves += [_circle(center, first, slot, z) for z in depth_levels(0.2, -depth, 1.0)]
    for r in radii:
        moves += [Line(x=x + r, feed=slot), _circle(center, r, slot)]
    return _operation(name, tool, machine, moves, slot=True)


def contour_channel(
    tool: Tool,
    machine: Machine,
    *,
    contour: Sequence[Point],
    inset: float,
    kerf: float,
    reach_x: float,
    mouth: float,
    slot_center: float | None,
    depth: float,
    name: str,
) -> Operation:
    """Канавка в плите под линией реза: углы отхода остаются на опоре.

    mouth - ширина выхода фрезы по оси X наружу, slot_center - центр скругления паза детали.
    """
    slot = tool.cutting(machine, slot=True).feed_mm_min
    low, high = tool.radius - inset, kerf + inset - tool.radius
    if high < low:
        raise ValueError(f"{tool.name} шире канавки {kerf + 2 * inset:g}")
    count = math.ceil((high - low) / tool.radius - 1e-9)
    moves: list[Move] = []
    for i in range(count + 1):
        ring = offset_polygon(contour, low + (high - low) * i / max(count, 1))
        a, b = max(
            zip(ring, [*ring[1:], ring[0]], strict=True), key=lambda e: math.dist(e[0], e[1])
        )
        start = ring.index(a)
        order = ring[start:] + ring[:start]
        if not moves:
            moves.append(Rapid(x=a[0], y=a[1], z=SAFE_Z))
        moves += [Rapid(x=a[0], y=a[1]), Rapid(z=1), Line(z=0.2, feed=slot)]
        moves.append(Line(x=b[0], y=b[1], z=-depth, feed=slot))  # врезание вдоль длинной стороны
        moves += [Line(x=px, y=py, feed=slot) for px, py in [*order[2:], *order[:2]]]
        moves.append(Rapid(z=CLEAR_Z))
    half = mouth / 2 - tool.radius
    if half <= 0:
        raise ValueError(f"{tool.name} шире выхода {mouth:g}")
    middle = max(x for x, _ in contour) + (low + high) / 2
    far = reach_x - tool.radius
    near = middle if slot_center is None else slot_center - half
    for s in (1, -1):
        moves += [Rapid(x=s * middle, y=0), Rapid(z=1), Line(z=-depth, feed=slot)]
        moves += [Line(x=s * middle, y=half, feed=slot), Line(x=s * near, feed=slot)]
        moves += [Line(y=-half, feed=slot), Line(x=s * far, feed=slot), Line(y=half, feed=slot)]
        moves += [Line(x=s * middle, feed=slot), Rapid(z=CLEAR_Z)]
    return _operation(name, tool, machine, moves, slot=True)


def open_slot(
    tool: Tool,
    machine: Machine,
    *,
    mouth: float,
    arc_center: float,
    width: float,
    top: float,
    bottom: float,
    max_ap: float,
    name: str,
    leave: float = 0.0,
    walls_only: bool = False,
    compensate: bool = False,
) -> Operation:
    """Два открытых паза на оси X, справа и слева. mouth - откуда входит фреза.

    leave - припуск на сторону, walls_only - только чистовой проход по стенкам,
    compensate - этот проход с коррекцией на радиус; включается и выключается вне металла.
    """
    offset = width / 2 - tool.radius - leave
    if offset <= 0:
        raise ValueError(f"{tool.name} не оставляет припуска в пазу {width:g}")
    slot = tool.cutting(machine, slot=True).feed_mm_min
    side = tool.cutting(machine).feed_mm_min
    moves: list[Move] = [Rapid(x=mouth, y=0, z=SAFE_Z)]
    for s in (1, -1):  # левый паз - поворот правого на 180 градусов
        for level in [] if walls_only else depth_levels(top, bottom, max_ap):
            moves += [Rapid(x=s * mouth, y=0), Rapid(z=level)]
            moves += [Line(x=s * arc_center, feed=slot), Line(x=s * mouth, feed=side)]
            moves.append(Rapid(z=CLEAR_Z))
        moves += [
            Rapid(x=s * mouth, y=0),
            Rapid(z=bottom),
            Line(y=s * offset, feed=side, compensation="on" if compensate else None),
            Line(x=s * arc_center, feed=side),
            Arc(
                x=s * arc_center,
                y=-s * offset,
                i=0,
                j=-s * offset,
                clockwise=False,
                feed=side * offset / (offset + tool.radius),
            ),
            Line(x=s * mouth, feed=side),
            Line(y=0, feed=side, compensation="off" if compensate else None),
            Rapid(z=SAFE_Z),
        ]
    return _operation(name, tool, machine, moves, slot=True)


def chamfer_holes(
    tool: Tool,
    machine: Machine,
    *,
    circles: Sequence[tuple[Point, float]],
    tip_depth: float,
    name: str,
) -> Operation:
    """Фаска по кромке отверстия острой фрезой 90 градусов. circles: центр и диаметр по фаске."""
    if tool.point_angle != 90:
        raise ValueError(f"{tool.name}: фаска считается только для угла 90 градусов")
    if tip_depth >= tool.radius:
        raise ValueError(f"{tool.name}: острие глубже конуса, не больше {tool.radius:g} мм")
    feed = tool.cutting(machine).feed_mm_min
    moves: list[Move] = [Rapid(x=circles[0][0][0], y=circles[0][0][1], z=SAFE_Z)]
    for (cx, cy), diameter in circles:
        # На угле 90 градусов радиус конуса у поверхности равен глубине острия.
        path = diameter / 2 - min(tip_depth, diameter / 2 - 0.5)
        moves += [Rapid(x=cx, y=cy), Rapid(z=CLEAR_Z), Line(z=path - diameter / 2, feed=feed)]
        inner = feed * path / (diameter / 2)
        moves += [Line(x=cx + path, feed=inner), _circle((cx, cy), path, inner)]
        moves += [Line(x=cx, feed=feed), Rapid(z=CLEAR_Z)]
    return _operation(name, tool, machine, moves)


def join(operations: Sequence[Operation]) -> Operation:
    """Склеивает одинаковую работу в разных местах в одну операцию."""
    first = operations[0]
    return first.model_copy(update={"moves": tuple(m for op in operations for m in op.moves)})


def plate_face(
    tool: Tool, machine: Machine, *, area: Point, plate_y: float, level: float, name: str
) -> Operation:
    """Площадка внутри плиты: концы заняты прихватами, поэтому вход сбоку, по Y."""
    feed = tool.cutting(machine).feed_mm_min
    rows = max(1, math.ceil(area[1] / (tool.diameter * 0.6)))
    pitch = area[1] / rows
    ys = [-area[1] / 2 + pitch * i for i in range(rows + 1)]
    # Между строчками край круга не достаёт до края площадки: добавляем недостающее.
    x = area[0] / 2 - math.sqrt(tool.radius**2 - (pitch / 2) ** 2) + 1
    outside = plate_y / 2 + tool.radius + 3
    moves: list[Move] = [Rapid(x=-x, y=-outside, z=SAFE_Z), Rapid(z=level)]
    side = -1
    for y in ys:
        moves += [Line(y=y, feed=feed), Line(x=-side * x, feed=feed)]
        side = -side
    moves.append(Line(y=outside, feed=feed))
    return _operation(name, tool, machine, moves)


def plate_relief(
    tool: Tool,
    machine: Machine,
    *,
    support: Sequence[Point],
    reach_x: float,
    plate_y: float,
    depth: float,
    name: str,
) -> Operation:
    """Понижение вокруг опорной площадки: строчки вдоль Y снаружи плиты, затем обход площадки."""
    _check_convex_clockwise(support)
    slot = tool.cutting(machine, slot=True).feed_mm_min
    ring = offset_polygon(support, tool.radius)
    outside = plate_y / 2 + tool.radius + 3
    last = reach_x - tool.radius
    count = math.ceil(2 * last / tool.radius)
    moves: list[Move] = [Rapid(x=-last, y=outside, z=SAFE_Z)]
    for i in range(count + 1):
        x = -last + 2 * last * i / count
        part = _clip_to_polygon(x, ring)
        for sign in (1, -1):
            stop = 0.0 if part is None else part[1] if sign > 0 else part[0]
            moves += [Rapid(x=x, y=sign * outside), Rapid(z=-depth), Line(y=stop, feed=slot)]
            moves.append(Rapid(z=CLEAR_Z))
    top = _clip_to_polygon(0.0, ring)
    if top is None:
        raise ValueError("Опорная площадка не проходит через центр плиты")
    start = next(
        i for i, (a, b) in enumerate(zip(ring, [*ring[1:], ring[0]], strict=True))
        if a[0] <= 0 < b[0]
    )  # fmt: skip
    moves += [Rapid(x=0, y=outside), Rapid(z=-depth), Line(y=top[1], feed=slot)]
    moves += [Line(x=px, y=py, feed=slot) for px, py in ring[start + 1 :] + ring[: start + 1]]
    moves += [Line(x=0, y=top[1], feed=slot), Line(y=outside, feed=slot)]
    return _operation(name, tool, machine, moves, slot=True)


def _clip_to_polygon(x: float, polygon: Sequence[Point]) -> tuple[float, float] | None:
    """Наименьший и наибольший Y выпуклого многоугольника на вертикали x."""
    ys = []
    for (ax, ay), (bx, by) in zip(polygon, [*polygon[1:], polygon[0]], strict=True):
        if min(ax, bx) <= x <= max(ax, bx):
            ys += [ay, by] if ax == bx else [ay + (by - ay) * (x - ax) / (bx - ax)]
    return (min(ys), max(ys)) if ys else None


# --- наружный контур -------------------------------------------------------------


def _normals(polygon: Sequence[Point]) -> list[Point]:
    """Внешние нормали рёбер выпуклого многоугольника, обход по часовой стрелке."""
    result = []
    for (x1, y1), (x2, y2) in zip(polygon, [*polygon[1:], polygon[0]], strict=True):
        length = math.hypot(x2 - x1, y2 - y1)
        result.append((-(y2 - y1) / length, (x2 - x1) / length))
    return result


def _check_convex_clockwise(polygon: Sequence[Point]) -> None:
    n = len(polygon)
    for i in range(n):
        (ax, ay), (bx, by), (cx, cy) = polygon[i - 1], polygon[i], polygon[(i + 1) % n]
        if (bx - ax) * (cy - by) - (by - ay) * (cx - bx) >= 0:
            raise ValueError("Нужен выпуклый контур с обходом по часовой стрелке")


def offset_polygon(polygon: Sequence[Point], distance: float) -> list[Point]:
    """Эквидистанта наружу с острыми углами."""
    normals = _normals(polygon)
    result = []
    for i, (x, y) in enumerate(polygon):
        (ax, ay), (bx, by) = normals[i - 1], normals[i]
        k = distance / (1 + ax * bx + ay * by)
        result.append((x + (ax + bx) * k, y + (ay + by) * k))
    return result


def _clip(a: Point, b: Point, half: Point) -> tuple[Point, Point] | None:
    """Часть отрезка внутри прямоугольника с центром в нуле."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] + half[0]), (dx, half[0] - a[0]), (-dy, a[1] + half[1]),
                 (dy, half[1] - a[1])):  # fmt: skip
        if abs(p) < 1e-12:
            if q < 0:
                return None
        elif p < 0:
            t0 = max(t0, q / p)
        else:
            t1 = min(t1, q / p)
    if t1 - t0 < 1e-9:
        return None
    return (a[0] + dx * t0, a[1] + dy * t0), (a[0] + dx * t1, a[1] + dy * t1)


def _chains(ring: Sequence[Point], half: Point) -> list[list[Point]]:
    """Участки замкнутого кольца, где фреза касается заготовки."""
    chains: list[list[Point]] = []
    for a, b in zip(ring, [*ring[1:], ring[0]], strict=True):
        part = _clip(a, b, half)
        if part is None:
            continue
        if chains and math.dist(chains[-1][-1], part[0]) < 1e-6:
            chains[-1].append(part[1])
        else:
            chains.append([part[0], part[1]])
    if len(chains) > 1 and math.dist(chains[-1][-1], chains[0][0]) < 1e-6:
        chains[0] = chains.pop() + chains[0][1:]
    return chains


def contour_rough(
    tool: Tool,
    machine: Machine,
    *,
    polygon: Sequence[Point],
    stock: Point,
    lead_x: float,
    top: float,
    bottom: float,
    max_ap: float,
    allowance: float,
    name: str,
    cutout: bool = False,
) -> Operation:
    """Снимает всё вокруг детали в стружку: свободных обрезков не остаётся.

    cutout - только один проход вдоль контура: углы заготовки остаются целыми, их держат болты.
    Первая точка контура лежит на правом торце: там фреза входит снаружи заготовки.
    """
    _check_convex_clockwise_with_start(polygon)
    side = tool.cutting(machine).feed_mm_min
    slot = tool.cutting(machine, slot=True).feed_mm_min
    corners = _corners(polygon)
    half = (stock[0] / 2 + tool.radius + 2, stock[1] / 2 + tool.radius + 2)
    first = tool.radius + allowance
    rings: list[list[list[Point]]] = []
    while chains := _chains(offset_polygon(corners, first + len(rings) * tool.radius), half):
        rings.append(chains)
        if cutout:
            break
    moves: list[Move] = [Rapid(x=lead_x, y=polygon[0][1], z=SAFE_Z)]
    for level in depth_levels(top, bottom, max_ap):
        for index in range(len(rings) - 1, -1, -1):
            feed = slot if index == len(rings) - 1 else side
            chains = rings[index]
            closed = len(chains) == 1 and math.dist(chains[0][0], chains[0][-1]) < 1e-6
            if closed:
                x = polygon[0][0] + first + index * tool.radius
                ring = _rotate_to(chains[0][:-1], x, polygon[0][1])
                moves += [Rapid(x=lead_x, y=polygon[0][1]), Rapid(z=level), Line(x=x, feed=feed)]
                moves += [Line(x=px, y=py, feed=feed) for px, py in ring]
                moves += [Line(x=x, y=polygon[0][1], feed=feed), Line(x=lead_x, feed=feed)]
                moves.append(Rapid(z=CLEAR_Z))
                continue
            for chain in chains:
                moves += [Rapid(x=chain[0][0], y=chain[0][1]), Rapid(z=level)]
                moves += [Line(x=px, y=py, feed=feed) for px, py in chain[1:]]
                moves.append(Rapid(z=CLEAR_Z))
    return _operation(name, tool, machine, moves)


def contour_finish(
    tool: Tool,
    machine: Machine,
    *,
    polygon: Sequence[Point],
    lead_x: float,
    bottom: float,
    name: str,
) -> Operation:
    """Чистовой проход на всю глубину с обкаткой углов дугой и коррекцией на радиус G41."""
    _check_convex_clockwise_with_start(polygon)
    feed = tool.cutting(machine).feed_mm_min
    corners = _corners(polygon)
    normals = _normals(corners)
    r = tool.radius
    start_x, start_y = polygon[0]
    moves: list[Move] = [
        Rapid(x=lead_x, y=start_y, z=SAFE_Z),
        Rapid(z=bottom),
        Line(x=start_x + r, feed=feed, compensation="on"),
    ]
    for i, (x, y) in enumerate(corners):
        (ax, ay), (bx, by) = normals[i - 1], normals[i]
        moves.append(Line(x=x + ax * r, y=y + ay * r, feed=feed))
        moves.append(
            Arc(x=x + bx * r, y=y + by * r, i=-ax * r, j=-ay * r, clockwise=True, feed=feed)
        )
    moves += [Line(x=start_x + r, y=start_y, feed=feed)]
    moves += [Line(x=lead_x, feed=feed, compensation="off")]
    return _operation(name, tool, machine, moves)


def _corners(polygon: Sequence[Point]) -> list[Point]:
    return list(polygon[1:])


def _check_convex_clockwise_with_start(polygon: Sequence[Point]) -> None:
    corners = _corners(polygon)
    _check_convex_clockwise(corners)
    (x0, y0), first, last = polygon[0], corners[0], corners[-1]
    if not (first[0] == last[0] == x0 and first[1] < y0 < last[1]):
        raise ValueError("Контур должен начинаться на вертикальном правом торце")


def _rotate_to(ring: list[Point], x: float, y: float) -> list[Point]:
    """Кольцо по часовой, начиная с нижнего угла правого торца."""
    start = min(range(len(ring)), key=lambda i: math.dist(ring[i], (x, y)) + (ring[i][1] > y) * 1e6)
    return ring[start:] + ring[:start]
