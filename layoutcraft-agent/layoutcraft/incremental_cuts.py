"""Lower bounds on *new proposals* needed on a sealed parent, never on PCB feasibility."""

from itertools import combinations
import numpy as np
from scipy import ndimage

from .incremental_maze import primitive, spacing


def footprint(maze, width, route, margin):
    """Separate resource masks for top, bottom and barrel. Negative margin for proofs."""
    mask = np.zeros((3, *maze.size), bool)
    r = maze.r
    for row in route:
        layer, _, _, w, h = row
        g = primitive(row)
        disk = g.buffer(spacing(r, width, 0, w, h) + margin)
        for l in (0, 1) if layer == 2 else (layer,):
            maze.burn(mask[l], disk)
        maze.burn(mask[2], g.buffer(spacing(r, r["diameter"], r["drill"], w, h) + margin))
    return mask


def resources(maze, width):
    """Over-approximate even ports chosen *after* a mask change."""
    allowed, via = maze.layers(width)
    available = np.stack((*allowed, via))
    ports = {k: np.zeros_like(allowed) for k in maze.roots}
    for (_, l, n, _, g), (root, _, _) in zip(maze.items, maze.facts["anchors"]):
        if n == maze.net and l >= 0 and root in ports and not g.is_empty:
            maze.burn(ports[root][l], g.buffer(1e-6))
    return available, tuple(ports.values())


def connected(free, ports):
    """Flood the two layers by components, with an edge for each allowed via."""
    a, na = ndimage.label(free[0], np.ones((3, 3)))
    b, nb = ndimage.label(free[1], np.ones((3, 3)))
    bridge = free[2] & free[0] & free[1]
    edges = {}
    for pair in np.unique(a[bridge].astype(np.int64) * (nb + 1) + b[bridge]):
        u, v = divmod(int(pair), nb + 1)
        v += na
        edges.setdefault(u, set()).add(v)
        edges.setdefault(v, set()).add(u)

    def ends(port):
        return set(np.unique(a[port[0] & free[0]])) | set(na + np.unique(b[port[1] & free[1]]))

    src, dst = map(ends, ports)
    todo = list(src)
    while todo:
        u = todo.pop()
        if u in dst:
            return True
        for v in edges.get(u, ()):
            if v not in src:
                todo.append(v)
                src.add(v)
    return False


def support(domains, edges):
    """Remove choices with no compatible partner. Never infer feasibility from support."""
    result = list(map(set, domains))
    while True:
        reduced = [
            {k for k in d if all(q - edges[k] for j, q in enumerate(result) if i != j)}
            for i, d in enumerate(result)
        ]
        if result == reduced:
            return reduced
        result = reduced


def covers(nets, cuts, weights=None):
    """Exact ordering over <=8 refresh bits, not over all path combinations."""
    if weights is None:
        weights = dict.fromkeys(nets, 1)
    return sorted(
        (sum(weights[n] for n in selected), selected)
        for count in range(1, len(nets) + 1)
        for selected in combinations(sorted(nets), count)
        if all(set(selected).intersection(c) for c in cuts)
    )


def certify(bank, domains, grids, width, left):
    """Check singles and supported pair unions. Each cut must be hit by any solution.

    A candidate is dead if fixing it blocks *every* grid of another signal and
    there is no compatible catalog entry for that signal. If keeping two domains
    also fails on the relaxed graph, at least one domain needs a fresh path.
    """
    edges = bank.edges
    neighbors = {
        n: {bank.rows[v]["net"] for k in ks for v in edges[k]} for n, ks in domains.items()
    }
    dead, cuts, evidence = {}, set(), []
    checks = 0

    # Cache only the current victim's grids. A positive relaxation proves nothing.
    def blocked(n, options):
        nonlocal checks
        for step, maze in sorted(grids[n].items(), reverse=True):
            if left() < 11:
                return False  # An incomplete check cannot eliminate an option.
            if step not in cache:
                cache[step] = resources(maze, width)
            free, ports = cache[step]
            relaxed = free.copy()
            for group in options:
                # Intersection of blocked sets = union of available resources.
                common = np.ones_like(free)
                for k in sorted(group):
                    common &= footprint(maze, width, bank.rows[k]["route"], -1e-6)
                relaxed &= ~common
            checks += 1
            if connected(relaxed, ports):
                return False
        return bool(grids[n])

    for n in sorted(domains):
        cache = {}
        for other in sorted(neighbors[n]):
            for k in sorted(domains[other]):
                if k not in dead and not domains[n] - edges[k] and blocked(n, [{k}]):
                    dead[k] = n
    live = {n: ks - dead.keys() for n, ks in domains.items()}
    for n, ks in live.items():
        if not ks:
            cuts.add((n,))
    for n in sorted(domains):
        cache = {}
        for u, v in combinations(sorted(neighbors[n]), 2):
            if not live[u] or not live[v]:
                continue
            pair = support([live[u], live[v]], edges)
            if not all(pair):
                cuts.add((u, v))
                evidence.append(dict(fixed=[u, v], reason="no compatible pair"))
            elif any(k not in dead and all(d - edges[k] for d in pair) for k in live[n]):
                continue
            elif blocked(n, pair):
                cuts.add((u, v))
                evidence.append(dict(fixed=[u, v], blocked=n, supports=list(map(sorted, pair))))
    return live, dict(dead=dead, cuts=sorted(cuts), evidence=evidence, reachability_checks=checks)
