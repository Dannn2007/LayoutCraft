"""Identify split pad groups on one copper face, even when vertical paths survive."""

from collections import defaultdict
from itertools import combinations, islice, product
import shapely as sh

from .incremental_maze import IslandMaze, conflicts, primitive
from .patch_maze import shape


def face(geo, net, layer):
    """Planar contact only. No plated-barrel bridges between faces."""
    pads, copper = {}, []
    for (kind, l, n, pin, pg), (_, _, uid) in zip(geo["items"], geo["anchors"]):
        if n == net and l == layer:
            polygon = shape(pg)
            copper.append(polygon)
            if kind == "pad" and pin:
                pads[uid] = (pin, polygon)
    copper.extend(shape(pg) for n, l, pg, *_ in geo["zones"] if n == net and l == layer)
    parts = sh.get_parts(sh.union_all(copper))
    tree = sh.STRtree(parts)
    groups = {}
    for uid, (pin, polygon) in pads.items():
        matches = tree.query(polygon, predicate="intersects")
        if len(matches) == 1:
            groups[uid] = (int(matches[0]), pin)
    return groups, parts


def split_faces(before, after, affected):
    """Report each former group separated by a pour change in linear space."""
    losses = []
    for net, layer in sorted({(x["net"], x["layer"]) for x in affected}):
        old, _ = face(before, net, layer)
        new, _ = face(after, net, layer)
        pieces = defaultdict(lambda: defaultdict(list))
        for uid, (group, pin) in old.items():
            current = new[uid][0] if uid in new else uid
            pieces[group][current].append((pin, uid))
        for parts in pieces.values():
            if len(parts) < 2:
                continue
            clusters = sorted(sorted(values) for values in parts.values())
            sizes = list(map(len, clusters))
            lost = (sum(sizes) ** 2 - sum(k * k for k in sizes)) // 2
            losses.append(dict(net=net, layer=layer, lost=lost, clusters=clusters))
    return losses


def alternatives(geo, cfg, bank, keys, losses, left):
    """One proposal replacement per attempt. Frozen board and other proposals stay hard."""
    rules = bank.rules
    evidence = []
    regions = {}
    for entry in losses:
        net, layer = entry["net"], entry["layer"]
        if (net, layer) not in regions:
            regions[net, layer] = face(geo, net, layer)
        groups, parts = regions[net, layer]
        clusters = entry["clusters"]
        region = parts[groups[clusters[0][0][1]][0]]
        evidence.append((layer, region))
    # A small sample guides search. Trial acceptance rechecks every old group.
    pairs = sorted(
        set(
            islice(
                (
                    (entry["net"], x, y)
                    for entry in losses
                    for a, b in combinations(entry["clusters"], 2)
                    for (x, _), (y, _) in product(a, b)
                    if x != y
                ),
                8,
            )
        )
    )
    if not pairs:
        return

    def score(k):
        return sum(
            primitive(row).buffer(row[3] / 2 + rules["clearance"]).intersection(g).area
            for layer, g in evidence
            for row in bank.rows[k]["route"]
            if row[0] in (layer, 2)
        )

    for impact, k in sorted(((score(k), k) for k in keys), reverse=True):
        if impact <= 0 or left() < 10:
            break
        net = bank.rows[k]["net"]
        fixed = [r for other in keys if other != k for r in bank.rows[other]["route"]]
        for step in (0.05, 0.04, 0.025):
            if left() < 10:
                return
            try:
                maze = IslandMaze(geo, net, rules, cfg, step)
            except ValueError as exc:
                if "grid budget" not in str(exc):
                    raise
                continue
            if len(maze.roots) != 2:
                break
            route, _ = maze.propose(cfg["min_width"], 0, 3, pairs, fixed, [], left)
            if not route or conflicts(route, fixed, rules):
                continue
            replacement = bank.add(net, route, 1, 2)
            new_keys = tuple(replacement if x == k else x for x in keys)
            if replacement != k and frozenset(new_keys) not in bank.rejected:
                yield new_keys, dict(net=net, step=step, pairs=pairs, key=replacement)
