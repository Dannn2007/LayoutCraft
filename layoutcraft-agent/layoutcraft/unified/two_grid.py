"""Generic single-class zone-free 2-layer adapter for LayoutCraft's existing disks."""

from .acceptance import read, write
from .boundary import shape, sh
from .clearance import radii
from shapely.geometry import Point
import numpy as np


def prepare(d, top_only=()):
    g = read(d / "geometry.json")
    names = sorted(n for n, p in g["pins"].items() if len(p) > 1)
    if not 1 <= len(names) <= 62:
        raise ValueError("Expected 1..62 multi-pad nets")
    ids = {n: i + 1 for i, n in enumerate(names)}
    board = shape(g["outline"])
    a, b, c, e = board.bounds
    x0, y0 = np.floor([a - 1, b - 1])
    step = 0.05
    w = int(round((np.ceil(c + 1) - x0) / step)) + 1
    h = int(round((np.ceil(e + 1) - y0) / step)) + 1
    if max(w, h) >= 3000 or w * h > 1550000:
        raise ValueError("Board exceeds grid limit")
    X = x0 + step * np.arange(w)
    Y = y0 + step * np.arange(h)
    obs = np.zeros((3, h, w), np.int16)
    for layer, r in enumerate([0.07, 0.07, 0.28]):
        obs[layer][~sh.intersects_xy(board.buffer(-0.354 - r), X[None, :], Y[:, None])] = -1

    def burn(layer, z, owner=-1):
        if z.is_empty:
            return
        a, b, c, e = z.bounds
        i, j = np.searchsorted(X, [a - 0.00001, c + 0.00001])
        m, n = np.searchsorted(Y, [b - 0.00001, e + 0.00001])
        sh.prepare(z)
        q = obs[layer, m:n, i:j]
        sel = sh.intersects_xy(z, X[None, i:j], Y[m:n, None])
        q[sel] = np.where(q[sel] == 0, owner, np.where(q[sel] == owner, owner, -1))

    pads = {n: {} for n in names}
    for kind, layer, n, pin, pg in g["items"]:
        z = shape(pg)
        if z.is_empty:
            continue
        who = ids.get(n, -1)
        if kind == "pad" and who > 0:
            pads[n].setdefault(pin, {})[layer] = z
        trace, via = radii(layer == -1, g["clearances"].get(pin, 0.0))
        if layer == -1:
            for layer in [0, 1]:
                burn(layer, z.buffer(trace), who)
            burn(2, z.buffer(via))
        else:
            burn(layer, z.buffer(trace), who)
            burn(2, z.buffer(via), who)
            burn(2, z.buffer(0.305))
    groups = []
    for name in names:
        nodes = []
        if set(g["pins"][name]) != set(pads[name]):
            raise ValueError(f"Missing copper layer for {name}")
        for ref, pp in pads[name].items():
            q = next(iter(pp.values())).centroid
            x = round((q.x - x0) / step)
            y = round((q.y - y0) / step)

            def valid(x, y):
                return (
                    0 <= x < w
                    and 0 <= y < h
                    and all(
                        obs[layer, y, x] in (0, ids[name]) and p.covers(Point(X[x], Y[y]))
                        for layer, p in pp.items()
                    )
                )

            if not valid(x, y):
                # Search the full pad, including off-centre contacts on large pads.
                left, bottom, right, top = next(iter(pp.values())).bounds
                i, j = np.searchsorted(X, [left - 0.00001, right + 0.00001])
                m, r = np.searchsorted(Y, [bottom - 0.00001, top + 0.00001])
                ok = np.ones((r - m, j - i), dtype=bool)
                for layer, poly in pp.items():
                    layer_obs = obs[layer, m:r, i:j]
                    ok &= (layer_obs == 0) | (layer_obs == ids[name])
                    ok &= sh.intersects_xy(poly, X[None, i:j], Y[m:r, None])
                ys, xs = np.where(ok)
                if not len(xs):
                    raise ValueError(f"No legal contact for pad {ref} of {name} on this grid")
                best = np.argmin((xs + i - x) ** 2 + (ys + m - y) ** 2)
                x, y = int(xs[best] + i), int(ys[best] + m)
            if name in top_only and 0 not in pp:
                raise ValueError("Top-only net has a bottom-only pad: " + name)
            # A THT exposes two terminals. Restrict its source mask too.
            nodes.append((ref, x, y, 1 if name in top_only else sum(1 << layer for layer in pp)))
        nodes.sort(key=lambda row: row[1:])
        if not 2 <= len(nodes) <= 62:
            raise ValueError("Expected 2..62 pads per net")
        groups.append((name, nodes))
    write(d / "frame.json", dict(w=w, h=h, x=x0, y=y0, step=step))
    obs.tofile(d / "fixed.bin")
    write(d / "pins.json", groups)
    (d / "policy.txt").write_text("0 0\n")
    with (d / "pins.txt").open("w") as f:
        print(w, h, len(groups), file=f)
        for i, (name, nodes) in enumerate(groups):
            print(i + 1, len(nodes), int(name in top_only), file=f)
            for ref, x, y, layer in nodes:
                print(x, y, layer, file=f)
