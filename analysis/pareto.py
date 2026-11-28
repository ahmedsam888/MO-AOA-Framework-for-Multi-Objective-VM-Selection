"""Exact minimization hypervolume and IGD; no third-party dependencies."""
import math


def nondominated(points):
    result = []
    for p in sorted(set(tuple(p) for p in points)):
        if not all(math.isfinite(x) for x in p):
            raise ValueError('Non-finite objective')
        if any(all(a <= b for a, b in zip(q, p)) for q in result):
            continue
        result = [q for q in result if not all(a <= b for a, b in zip(p, q))]
        result.append(p)
    return result


def hypervolume(points, reference):
    """Union volume of [point, reference] boxes, calculated by dimension sweep."""
    points = nondominated(p for p in points if all(x < r for x, r in zip(p, reference)))
    if not points:
        return 0.0
    if len(reference) == 1:
        return reference[0] - min(p[0] for p in points)
    coordinates = sorted(set(p[0] for p in points)) + [reference[0]]
    volume = 0.0
    for left, right in zip(coordinates, coordinates[1:]):
        active = [p[1:] for p in points if p[0] <= left]
        volume += (right - left) * hypervolume(active, reference[1:])
    return volume


def igd(front, reference_front):
    if not front or not reference_front:
        raise ValueError('Empty front')
    return sum(min(math.dist(r, p) for p in front) for r in reference_front) / len(reference_front)


def normalize(fronts):
    all_points = [p for front in fronts for p in front]
    lo = [min(p[k] for p in all_points) for k in range(4)]
    hi = [max(p[k] for p in all_points) for k in range(4)]
    scale = [b-a if b > a else 1.0 for a, b in zip(lo, hi)]
    normalized = [[tuple((p[k]-lo[k])/scale[k] for k in range(4)) for p in front] for front in fronts]
    return normalized, lo, hi
