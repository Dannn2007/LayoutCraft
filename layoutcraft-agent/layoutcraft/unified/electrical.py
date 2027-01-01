"""Conservative centreline witnesses for named connections in a two-layer readback."""

import heapq
import math
from collections import defaultdict


def parse(config, names):
    unknown = set(config) - {"top_only", "path_limits"}
    if unknown:
        raise ValueError("Unsupported electrical policy: " + str(sorted(unknown)))
    top = config.get("top_only", [])
    links = config.get("path_limits", [])
    if not isinstance(top, list) or not isinstance(links, list):
        raise ValueError("Expected electrical constraint lists")
    if set(top) - set(names):
        raise ValueError("Unknown top-only net")
    for item in links:
        if set(item) - {"net", "source", "sink", "max_mm", "reason"}:
            raise ValueError("Unsupported link constraint")
        if (
            item["net"] not in names
            or not item["source"]
            or not item["sink"]
            or item["source"] == item["sink"]
        ):
            raise ValueError("Invalid critical link")
        if not math.isfinite(item["max_mm"]) or item["max_mm"] <= 0:
            raise ValueError("Invalid length budget")
    return dict(top_only=sorted(set(top)), path_limits=links)


def path(wires, vias, start, end):
    # A conservative witness along actual routed runs. No free layer swaps
    # through THTs and no shortcuts through overlapping pad polygons.
    adj = defaultdict(list)

    def edge(a, b, mm, count):
        adj[a].append((b, mm, count))
        adj[b].append((a, mm, count))

    for layer, a, b in wires:
        u, v = (layer, *a), (layer, *b)
        adj.setdefault(u, [])
        adj.setdefault(v, [])
    for xy in vias:
        edge((0, *xy), (2, *xy), 0, 1)
    for layer, a, b in wires:
        total = math.dist(a, b)
        points = sorted(
            (math.dist(a, p[1:]), p)
            for p in adj
            if p[0] == layer and abs(math.dist(a, p[1:]) + math.dist(p[1:], b) - total) < 1e-10
        )
        for (x, u), (y, v) in zip(points, points[1:]):
            edge(u, v, y - x, 0)

    def contact(pt):
        opts = sorted((math.dist(p[1:], pt), p) for p in adj if p[0] == 0)
        if not opts or opts[0][0] > 0.036:
            return None
        return opts[0][1]

    u, v = contact(start), contact(end)
    if u is None or v is None or u == v:
        return None
    q = [(0.0, 0, u)]
    done = set()
    while q:
        mm, h, n = heapq.heappop(q)
        if n in done:
            continue
        if n == v:
            return dict(mm=round(mm, 6), vias=h)
        done.add(n)
        for other, length, via in adj[n]:
            if other not in done:
                heapq.heappush(q, (mm + length, h + via, other))
    return None


def audit(config, pads, wires, vias):
    # KiCad 10 native layer numbers, F.Cu=0 and B.Cu=2.
    failures = []
    links = []
    tops = {}
    for n in config.get("top_only", []):
        bad = sum(l != 0 for net, l, *_ in wires if net == n)
        holes = sum(net == n for net, *_ in vias)
        tops[n] = dict(other_segments=bad, vias=holes)
        if bad or holes:
            failures.append("top_only:" + n)
    for spec in config.get("path_limits", []):
        n = spec["net"]

        def terminal(ref):
            matches = {tuple(pos) for label, net, pos in pads if ref == label and net == n}
            if len(matches) != 1:
                raise ValueError("Unknown or ambiguous path terminal " + ref)
            return next(iter(matches))

        route = path(
            [(l, a, b) for net, l, a, b, *_ in wires if net == n],
            [p for net, p, *_ in vias if net == n],
            terminal(spec["source"]),
            terminal(spec["sink"]),
        )
        links.append(dict(**spec, measured=route))
        if not route or route["mm"] > spec["max_mm"] + 1e-6:
            failures.append("length:" + n)
    return dict(passed=not failures, failures=failures, links=links, top_only=tops)


def whole(config, geom, readback):
    pads = [
        (ref + "." + pin, n, xy) for ref, _, _, _, rows in geom["state"] for pin, n, xy, *_ in rows
    ]
    return audit(config, pads, readback["wires"], readback["vias"])


def incremental(config, geo):
    pads = [
        (pin, n, ends[0])
        for (kind, _, n, pin, _), (_, ends, _) in zip(geo["items"], geo["anchors"])
        if kind == "pad"
    ]
    wires = []
    vias = []
    for n, l, a, b, *_ in geo["tracks"].values():
        if l == 2:
            vias.append((n, a))
        else:
            wires.append((n, 2 * l, a, b))
    return audit(config, pads, wires, vias)
