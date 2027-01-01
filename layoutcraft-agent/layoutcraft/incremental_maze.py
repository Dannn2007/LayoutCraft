"""Additive two-layer repair. Physical components seed a multi-source tree search."""

from collections import defaultdict
from math import dist

import numpy as np
from scipy.sparse.csgraph import dijkstra
from shapely.geometry import LineString, Point, box

from .patch_maze import Maze, backtrack, compact, graph
from .unified.boundary import body_polygon


def primitive(row):
    _, a, b, _, _ = row
    return Point(a) if a == b else LineString([a, b])


def spacing(r, w1, d1, w2, d2):
    sep = (w1 + w2) / 2 + r["clearance"]
    if d1:
        sep = max(sep, (d1 + w2) / 2 + r["hole"])
    if d2:
        sep = max(sep, (d2 + w1) / 2 + r["hole"])
    if d1 and d2:
        sep = max(sep, (d1 + d2) / 2 + r["holes"])
    return sep


def conflicts(a, b, r):
    # Different nets. The check includes drill-to-copper and drill-to-drill.
    for l, x, y, w, h in a:
        g = primitive((l, x, y, w, h))
        for row in b:
            m, _, _, v, d = row
            if (l == m or 2 in (l, m)) and g.distance(primitive(row)) + 1e-8 < spacing(
                r, w, h, v, d
            ):
                return True
    return False


def metrics(rows):
    return (
        sum(row[0] == 2 for row in rows),
        round(sum(dist(a, b) for _, a, b, _, _ in rows), 6),
        len(rows),
    )


def forbidden(facts, policy):
    bodies = []
    for spec in policy.get("no_via_bodies", []):
        xy, angle = facts["footprints"][spec["ref"]]
        bodies.append(body_polygon(dict(center=xy, angle=angle, size=spec["size_mm"])))
    return bodies


def check_windows(facts, policy, routes):
    # Continuous tests on read-back primitives, including between grid points.
    bodies = forbidden(facts, policy)
    for n, rows in routes.items():
        for row in rows:
            l, _, _, w, _ = row
            if n in policy.get("top_only", []) and l != 0:
                raise ValueError("Top-only routing restriction")
            g = primitive(row)
            if l == 2 and any(g.distance(body) < w / 2 + 0.025 - 1e-8 for body in bodies):
                raise ValueError("Via inside protected body")
            for layer, key in enumerate(("mask_windows", "rear_copper")):
                gap = 0 if layer == 0 else policy["gap"]
                if l in (layer, 2) and any(
                    g.distance(box(*rect)) < w / 2 + gap - 1e-8 for rect in policy.get(key, [])
                ):
                    raise ValueError("Protected copper or mask window")


class IslandMaze(Maze):
    def __init__(self, facts, net, rules, policy, step):
        self.load(facts, net, rules, step)
        self.facts = facts
        self.policy = policy
        self.bodies = forbidden(facts, policy)
        self.roots = sorted({v[0] for v in facts["physical"][net].values()})
        self.cache = {}

    def layers(self, width):
        if width in self.cache:
            return [a.copy() for a in self.cache[width]]
        r = self.r
        eps = 0.002
        vr = r["diameter"] / 2
        dr = r["drill"] / 2
        rad = width / 2
        allowed = np.zeros((2, *self.size), bool)
        via = np.zeros(self.size, bool)
        self.burn(allowed[0], self.outline.buffer(-r["edge"] - rad - eps))
        allowed[1] = allowed[0]
        self.burn(via, self.outline.buffer(-r["edge"] - vr - eps))
        for kind, l, n, pin, g in self.items:
            if g.is_empty:
                continue
            hole = l < 0
            if n == self.net:
                if hole or kind in ("pad", "via"):
                    self.burn(
                        via, g.buffer(max(vr + 0.025, dr + r["holes"] if hole else 0) + eps), False
                    )
                continue
            gap = max(r["clearance"], self.facts["clearances"].get(pin, 0))
            if hole:
                gap = max(gap, r["hole"])
            hit = g.buffer(gap + rad + eps)
            for layer in (0, 1) if hole else (l,):
                self.burn(allowed[layer], hit, False)
            sep = max(gap + vr, dr + (r["holes"] if hole else r["hole"]))
            self.burn(via, g.buffer(sep + eps), False)
        for n, l, g, c, _ in self.zones:
            if n in self.policy["exact_pours"]:
                gap = max(c, r["clearance"])
                self.burn(allowed[l], g.buffer(gap + rad + eps), False)
                self.burn(via, g.buffer(gap + vr + eps), False)
        for body in self.bodies:
            self.burn(via, body.buffer(vr + 0.025 + eps), False)
        for layer, key in enumerate(("mask_windows", "rear_copper")):
            for bounds in self.policy.get(key, []):
                rect = box(*bounds)
                gap = 0 if layer == 0 else r["clearance"]
                self.burn(allowed[layer], rect.buffer(rad + gap + 0.003), False)
                self.burn(via, rect.buffer(vr + gap + 0.003), False)
        if self.net in self.policy.get("top_only", []):
            allowed[1] = False
            via.fill(False)
        self.cache[width] = (allowed, via)
        return allowed.copy(), via.copy()

    def ports(self, allowed):
        # UUID groups, not pin labels. THT pins expose both faces. Reuse old
        # branch ends and centre lines without ever replacing an old object.
        ports = defaultdict(set)
        for (kind, l, n, _, g), (root, ends, uid) in zip(self.items, self.facts["anchors"]):
            if l < 0 or n != self.net or root is None or g.is_empty:
                continue
            for a, b in ends:
                y = int(np.argmin(abs(self.y - b)))
                x = int(np.argmin(abs(self.x - a)))
                if allowed[l, y, x] and g.covers(Point(self.x[x], self.y[y])):
                    ports[root].add((l, y, x))
            if kind == "copper" and uid in self.facts["tracks"]:
                a, b = ends
                count = max(1, int(dist(a, b) / self.step))
                for u, v in np.linspace(a, b, count + 1)[1:-1]:
                    y = round((v - self.y[0]) / self.step)
                    x = round((u - self.x[0]) / self.step)
                    if (
                        0 <= y < len(self.y)
                        and 0 <= x < len(self.x)
                        and allowed[l, y, x]
                        and g.covers(Point(self.x[x], self.y[y]))
                    ):
                        ports[root].add((l, y, x))
            elif kind == "pad" and not ports[root]:
                mask = np.zeros(self.size, bool)
                self.burn(mask, g.buffer(-0.005))
                yy, xx = np.where(mask & allowed[l])
                if len(xx):
                    i = np.argmin(
                        (self.x[xx] - g.centroid.x) ** 2 + (self.y[yy] - g.centroid.y) ** 2
                    )
                    ports[root].add((l, int(yy[i]), int(xx[i])))
        return {k: sorted(ports[k]) for k in self.roots}

    def propose(self, width, seed, price, pairs, avoid, blocked, left, margin=0.05):
        allowed, via = self.layers(width)
        r = self.r
        for pair in pairs:
            for l, distance, limit in self.preserve(*pair):
                allowed[l, distance < limit + width / 2 + margin] = False
                via[distance < limit + r["diameter"] / 2 + margin] = False
        for row in avoid:
            l, _, _, w, h = row
            g = primitive(row)
            hit = g.buffer(spacing(r, w, h, width, 0) + 0.002)
            for level in (0, 1) if l == 2 else (l,):
                self.burn(allowed[level], hit, False)
            self.burn(via, g.buffer(spacing(r, w, h, r["diameter"], r["drill"]) + 0.002), False)
        for xy in blocked:
            for mask in [*allowed, via]:
                self.burn(mask, Point(xy).buffer(0.115), False)
        access = self.ports(allowed)
        access = {k: v for k, v in access.items() if v}
        self.gain = 0
        if len(access) < 2:
            return [], "no accessible pair"
        root = sorted(access, key=lambda x: (len(access[x]), access[x]))[seed % len(access)]
        joined = set(access.pop(root))
        routes = []
        dirty = True
        while access:
            left()
            if dirty:
                adj, ids, pos = graph(allowed, via, change=price / self.step)
                dirty = False
            sources = sorted(int(ids[v]) for v in joined)
            cost, prev, _ = dijkstra(
                adj, directed=False, indices=sources, min_only=True, return_predecessors=True
            )
            d, key, node = min(
                (cost[ids[v]], key, ids[v]) for key, ps in access.items() for v in ps
            )
            if not np.isfinite(d):
                return routes, "separated on this grid"
            path = compact(
                list(zip(*np.unravel_index(pos[backtrack(prev, node)], allowed.shape))), allowed
            )
            joined.update(access.pop(key))
            self.gain += 1

            def xy(v):
                return [round(float(self.x[v[2]]), 6), round(float(self.y[v[1]]), 6)]

            for a, b in zip(path, path[1:]):
                if a[0] != b[0]:
                    routes.append([2, xy(a), xy(a), r["diameter"], r["drill"]])
                    joined.update((a, b))
                    limit = max(r["diameter"], r["drill"] + r["holes"])
                    if not via[a[1], a[2]]:
                        return [], "via pair spacing"
                    self.burn(via, Point(xy(a)).buffer(limit - 0.000001), False)
                    dirty = True
                else:
                    routes.append([int(a[0]), xy(a), xy(b), width, 0])
                    count = max(abs(a[1] - b[1]), abs(a[2] - b[2]))
                    joined.update(map(tuple, np.linspace(a, b, count + 1).round().astype(int)))
        return routes, "tree"
