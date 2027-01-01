"""Sufficient condition for retention of a protected sheet on fixed rasters.

Freeze all pads, barrels and wires. Mark every non-contact copper component
incident to >=2 distinct contact objects. Losing ANY marked cell fails this
certificate. This conservative test is not a manufacturability/current rating.
"""
import math
import numpy as np
from scipy import ndimage
import shapely as sh

from .patch_maze import shape


def conducting_cells(grid):
    """0 outside, 1 sheet conductor, >=2 immutable ideal contacts."""
    lab, count = ndimage.label(grid == 1)
    lo = np.full(count + 1, np.iinfo(np.int32).max, dtype=np.int32)
    hi = np.zeros_like(lo)
    for axis in (0, 1):
        for side in (-1, 1):
            shifted = np.roll(grid, side, axis=axis)
            if axis:
                shifted[:, 0 if side == 1 else -1] = 0
            else:
                shifted[0 if side == 1 else -1] = 0
            mask = (lab > 0) & (shifted >= 2)
            np.minimum.at(lo, lab[mask], shifted[mask])
            np.maximum.at(hi, lab[mask], shifted[mask])
    return (hi > lo)[lab]


def sample(geo, net, step, bounds):
    x0, y0, x1, y1 = bounds
    x = np.arange(math.floor(x0), math.ceil(x1), step) + step / 2
    y = np.arange(math.floor(y0), math.ceil(y1), step) + step / 2
    if len(x) * len(y) > 4_000_000:
        raise ValueError("Power screen exceeds raster budget")
    grid = np.zeros((2, len(y), len(x)), dtype=np.int32)

    def set_region(l, polygons, code):
        g = shape(polygons)
        if g.is_empty:
            return
        a, b, c, d = g.bounds
        i, j = np.searchsorted(x, [a-1e-8, c+1e-8])
        h, k = np.searchsorted(y, [b-1e-8, d+1e-8])
        sh.prepare(g)
        grid[l, h:k, i:j][sh.intersects_xy(g, x[None, i:j], y[h:k, None])] = code

    for n, l, pg, *_ in geo["zones"]:
        if n == net:
            set_region(l, pg, 1)
    contacts = []
    for (k, l, n, _, pg), (_, _, uid) in zip(geo["items"], geo["anchors"], strict=True):
        if n == net and k == "copper":
            set_region(l, pg, 1)
        if n == net and k in ("pad", "via"):
            contacts.append((uid, l, pg))
    codes = {uid: i+2 for i, uid in enumerate(sorted({v[0] for v in contacts}))}
    for uid, l, pg in sorted(contacts):
        set_region(l, pg, codes[uid])
    return grid


def screen(before, after, nets, left):
    report = []
    bounds = shape(before["outline"]).bounds
    def contacts(geo, name):
        return {(uid, layer): pg for (kind, layer, n, _, pg), (_, _, uid)
                in zip(geo["items"], geo["anchors"], strict=True)
                if n == name and kind in ("pad", "via")}

    for net in sorted(nets):
        if contacts(before, net) != contacts(after, net):
            report.append(dict(net=net, contacts_fixed=False, passes=False))
            continue
        if before["pours"].get(net) == after["pours"].get(net):
            report.append(dict(net=net, unchanged=True, passes=True))
            continue
        for step in (.075, .05, .025):
            left()
            a = sample(before, net, step, bounds)
            b = sample(after, net, step, bounds)
            lost = (a == 1) & (b == 0)
            fixed = bool(np.array_equal(np.maximum(a, 1), np.maximum(b, 1)))
            critical = sum(int((conducting_cells(g) & mask).sum())
                           for g, mask in zip(a, lost) if mask.any())
            report.append(dict(net=net, pitch=step, lost=int(lost.sum()),
                               contacts_fixed=fixed, lost_active=critical,
                               passes=fixed and not critical))
    return report


def reservation(maze, nets, width):
    """Keep new signal centre lines off multi-contact sheet regions.

    Search heuristic on the maze origin. The independent centred rasters
    and actual board readback still decide acceptance.
    """
    wires = np.zeros((2, *maze.size), bool)
    holes = np.zeros(maze.size, bool)
    for net in sorted(nets):
        gap = maze.r["clearance"]
        grid = np.zeros((2, *maze.size), np.int32)
        for n, l, g, c, _ in maze.zones:
            if n == net:
                maze.burn(grid[l], g, 1)
                gap = max(gap, c)
        contacts = []
        for (kind, l, n, pin, g), (_, _, uid) in zip(maze.items, maze.facts["anchors"], strict=True):
            if n != net:
                continue
            if kind == "copper":
                maze.burn(grid[l], g, 1)
            if kind in ("pad", "via"):
                contacts.append((uid, l, g))
        codes = {u: k+2 for k, u in enumerate(sorted({c[0] for c in contacts}))}
        for uid, l, g in contacts:
            maze.burn(grid[l], g, codes[uid])
        for l, a in enumerate(grid):
            core = conducting_cells(a)
            if core.any():
                dist = ndimage.distance_transform_edt(~core) * maze.step
                wires[l] |= dist < gap + width / 2 + .002
                holes |= dist < gap + maze.r["diameter"] / 2 + .002
    return wires, holes

