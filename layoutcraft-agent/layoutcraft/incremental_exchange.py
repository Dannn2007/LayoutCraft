"""Minimum provisional-route releases for a family of protected face paths.

All graph results are conditional on the mask. A refilled board is authoritative.
No signal already present on the input PCB participates in a release.
"""
from collections import defaultdict
from heapq import heappop, heappush
from itertools import combinations

import numpy as np
from scipy import ndimage
from shapely.geometry import Point

from .incremental_maze import primitive, conflicts


def frontier_minimum(cuts, weights, limit, left):
    """cuts(S) returns None on success, else (frontier, evidence).

    An empty frontier denotes an impossible extension, not a solution.
    Each mask in frontier is an AND of obstructing owners. At least one
    such mask must be freed by any feasible superset of S.
    """
    if any(type(w) is not int or w <= 0 for w in weights):
        raise ValueError("Expected positive integer exchange costs")
    queue, seen = [(0, 0)], {0}
    history = []
    while queue and len(history) < limit and left() > 8:
        cost, state = heappop(queue)
        failure = cuts(state)
        if failure is None:
            return dict(status="optimal", release=state, cost=cost, history=history)
        frontier, evidence = failure
        fresh = []
        for delta in sorted({int(x) & ~state for x in frontier}, key=lambda x: (x.bit_count(), x)):
            if delta < 0 or delta >> len(weights):
                raise ValueError("Unpriced exchange owner")
            if not delta or any((a & delta) == a for a in fresh):
                continue
            fresh.append(delta)
            nxt = state | delta
            if nxt not in seen:
                seen.add(nxt)
                inc = sum(w for j, w in enumerate(weights) if delta & (1 << j))
                heappush(queue, (cost + inc, nxt))
        history.append(dict(state=state, cost=cost, frontier=fresh, demand=evidence))
    return dict(status="unknown" if queue else "infeasible", history=history,
                lower=queue[0][0] if queue else None)


def corridor(copper, owners, groups):
    """All former contacts in each group must stay linked by a four-neighbour path."""
    blocked = (owners != 0) & copper
    labels, _ = ndimage.label(copper & ~blocked)
    for group in groups:
        u = group[0][1]
        for label, v in group[1:]:
            if not labels[u] or labels[u] != labels[v]:
                if not labels[u] or not labels[v]:
                    border = {int(owners[u] or owners[v])}
                else:
                    # Use the smaller disjunction from the two terminal shores.
                    def shore(side):
                        edge = ndimage.binary_dilation(labels == side) & blocked
                        return set(map(int, np.unique(owners[edge])))
                    border = min((shore(labels[u]), shore(labels[v])), key=len)
                return border, (group[0][0], label)
    return None


def face_model(maze, nets, routes):
    """A static approximation. Never replace KiCad refill by this test."""
    models = []
    if len(routes) > 32:
        raise ValueError("Too many provisional routes for a 32-bit mask")
    for layer in (0, 1):
        for net in sorted(nets):
            fills = [(g, gap, thickness) for n, l, g, gap, thickness in maze.zones
                     if n == net and l == layer]
            if not fills:
                continue
            copper = np.zeros(maze.size, bool)
            pads = []
            for g, _, _ in fills:
                maze.burn(copper, g)
            for kind, l, n, pin, g in maze.items:
                if n != net or l != layer or g.is_empty:
                    continue
                maze.burn(copper, g)
                if kind == "pad" and pin:
                    c = g.representative_point()
                    p = (int(np.argmin(abs(maze.y-c.y))), int(np.argmin(abs(maze.x-c.x))))
                    if g.covers(Point(maze.x[p[1]], maze.y[p[0]])):
                        pads.append((pin, p))
            prior, _ = ndimage.label(copper)
            groups = defaultdict(list)
            for pin, p in sorted(pads):
                if prior[p]:
                    groups[prior[p]].append((pin, p))
            groups = [g for g in groups.values() if len(g) > 1]
            if not groups:
                continue
            owners = np.zeros(maze.size, np.uint32)
            gap = max(maze.r["clearance"], max(c for _, c, _ in fills))
            trim = max(t for _, _, t in fills) * .5
            for j, route in enumerate(routes):
                occupied = np.zeros(maze.size, bool)
                for row in route:
                    if row[0] in (layer, 2):
                        maze.burn(occupied, primitive(row).buffer(gap + row[3]/2 + trim))
                owners[occupied & copper] |= 1 << j
            if owners.any():
                models.append((net, layer, copper, owners, groups))
    return models


def solve_faces(models, weights, left):
    def violated(s):
        for net, layer, copper, owners, groups in models:
            cut = corridor(copper, owners & np.uint32(~s & 0xffffffff), groups)
            if cut:
                return cut[0], (net, layer, *cut[1])
        return None
    return frontier_minimum(violated, weights, 128, left)


def pivot(cfg, bank, keys, grids, left, log):
    """Try to restore all displaced proposals together. No partial edit of the PCB."""
    if not keys or len(keys) > 12 or not all(bank.rows[k]["full"] for k in keys):
        return ()
    rows = [bank.rows[k] for k in keys]
    first = grids.get((rows[0]["net"], .05))
    if first is None or left() < 15:
        return ()
    models = face_model(first, set(cfg["protected"]), [r["route"] for r in rows])
    result = solve_faces(models, [1]*len(keys), left)
    result["nets"] = [r["net"] for r in rows]
    log.append(result)
    if not result.get("release"):
        return ()
    release = result["release"]
    freed = [i for i in range(len(rows)) if release & (1 << i)]
    if len(freed) > 5:
        return ()
    pairs = sorted(set((n, a, b) for h in result["history"]
                       for n, l, a, b in [h["demand"]] if a != b))
    # Preserve more than one representative across each cut. One thin
    # connection can satisfy connectivity yet badly concentrate current.
    extras = set()
    for net, layer, copper, owners, groups in models:
        lab, _ = ndimage.label(copper & (owners == 0))
        for g in groups:
            for (a, u), (b, v) in combinations(g, 2):
                if a != b and lab[u] != lab[v]:
                    extras.add((net, a, b))
    pairs = sorted(set(pairs).union(sorted(extras)[:12]))
    result["guide_pairs"] = pairs
    # First leave a wider return corridor. Its width is a routing preference,
    # not an electrical rating or a reason to reject every narrower path.
    tries = [(.05, max(.05, bank.rules["diameter"]/2)), (.05, .05), (.04, .05), (.025, .05)]
    for turn, (pitch, margin) in enumerate(tries):
        if left() < 12:
            break
        fixed = [p for i, row in enumerate(rows) if i not in freed for p in row["route"]]
        out = list(keys)
        for j in freed[turn % len(freed):] + freed[:turn % len(freed)]:
            n = rows[j]["net"]
            m = grids.get((n, pitch))
            if m is None or len(m.roots) != 2:
                break
            route, _ = m.propose(cfg["min_width"], turn, 3, pairs, fixed, [], left, margin=margin)
            if not route or not m.gain or conflicts(route, fixed, bank.rules):
                break
            out[j] = bank.add(n, route, 1, 2)
            fixed.extend(route)
        else:
            if tuple(out) != tuple(keys) and frozenset(out) not in bank.rejected:
                result["synthesis"] = dict(keys=out, step=pitch, margin=margin)
                return tuple(out)
    return ()

