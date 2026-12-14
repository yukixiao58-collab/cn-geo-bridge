"""Find one earlier point with another ID in Euclidean range, without pair lists."""

from collections import defaultdict
from dataclasses import dataclass
from math import hypot, sqrt


@dataclass(frozen=True)
class Point:
    row: int
    identifier: str
    x: float
    y: float

    def distance(self, other: "Point") -> float:
        return hypot(self.x - other.x, self.y - other.y)


def _across_cells(
    queries: list[Point],
    candidates: list[Point],
    radius: float,
    dx: int,
    dy: int,
    matches: dict[int, int],
) -> None:
    """Search an adjacent cell for earlier records. Queries all have the same ID."""
    last = queries[-1].row
    others = [p for p in candidates if p.row < last and p.identifier != queries[0].identifier]
    if not others:
        return
    if min(len(queries), len(others)) <= 8:
        for q in queries:
            for p in others:
                if p.row >= q.row:
                    break
                if q.distance(p) <= radius:
                    matches[q.row] = p.row
                    break
        return

    # Dense cells lie on opposite sides of a grid line. Looking from candidates
    # towards queries, each radius disk has a semicircular front. The two fronts
    # of any pair cross at most once. Maintain the furthest front at each query
    # ordinate in a Li Chao tree, with O(log n) insert and lookup in row order.
    sign = -1 if (dx or dy) > 0 else 1
    origin = others[0].x if dx else others[0].y

    def ordinate(p: Point) -> float:
        return p.y if dx else p.x

    def reach(p: Point, t: float) -> tuple[bool, float]:
        delta = abs(ordinate(p) - t)
        if delta > radius:
            # Outside both arcs, prefer the closer domain to keep one crossing.
            return False, -delta
        normal = p.x if dx else p.y
        return True, sign * (normal - origin) / radius + sqrt(1 - (delta / radius) ** 2)

    values = sorted({ordinate(q) for q in queries})
    tree: dict[int, Point] = {}

    def insert(p: Point, left: int, right: int) -> None:
        mid = (left + right) // 2
        best = tree.get(mid)
        if best is None:
            tree[mid] = p
            return
        if reach(p, values[mid]) > reach(best, values[mid]):
            tree[mid], p = p, best
            best = tree[mid]
        if left < mid and reach(p, values[left]) > reach(best, values[left]):
            insert(p, left, mid - 1)
        elif mid < right and reach(p, values[right]) > reach(best, values[right]):
            insert(p, mid + 1, right)

    index = 0
    for q in queries:
        while index < len(others) and others[index].row < q.row:
            insert(others[index], 0, len(values) - 1)
            index += 1
        left, right = 0, len(values) - 1
        while left <= right:
            mid = (left + right) // 2
            candidate = tree.get(mid)
            if candidate is None:
                break
            if q.distance(candidate) <= radius:
                matches[q.row] = candidate.row
                break
            if ordinate(q) < values[mid]:
                right = mid - 1
            else:
                left = mid + 1


def different_ids(points: list[Point], radius: float) -> dict[int, int]:
    """Half-radius cells bound the search to 25 cells, even for coincident points."""
    matches: dict[int, int] = {}
    cells = defaultdict(list)
    if radius == 0:
        for p in points:
            cells[p.x, p.y].append(p)
    else:
        numerator, denominator = radius.as_integer_ratio()

        def cell(value: float) -> int:
            # Exact floor avoids overflow for very large coordinates or tiny tolerances.
            n, d = value.as_integer_ratio()
            return (2 * n * denominator) // (d * numerator)

        for p in points:
            cells[cell(p.x), cell(p.y)].append(p)

    for (x, y), group in cells.items():
        first = group[0]
        other = None
        pending = []
        # Every point in this cell is in range. Only the initial run of a
        # single ID can need a different-ID witness from another cell.
        for p in group:
            if p.identifier != first.identifier:
                matches[p.row] = first.row
                other = p
            elif other is not None:
                matches[p.row] = other.row
            elif radius:
                pending.append(p)
        if not pending:
            continue
        for dx in range(-2, 3):
            for dy in range(-2, 3):
                if not (dx or dy) or not pending:
                    continue
                candidates = cells.get((x + dx, y + dy))
                if candidates and candidates[0].row < pending[-1].row:
                    _across_cells(pending, candidates, radius, dx, dy, matches)
                    pending = [p for p in pending if p.row not in matches]
    return matches
