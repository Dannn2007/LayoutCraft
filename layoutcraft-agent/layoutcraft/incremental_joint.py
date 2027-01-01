"""Replan conflicting proposals together. No path on the input board is releasable."""

from itertools import combinations
from math import dist

import numpy as np
from scipy.sparse.csgraph import dijkstra

from .incremental_cuts import certify, covers, footprint
from .incremental_maze import conflicts
from .patch_maze import graph, backtrack, compact


def negotiate(maze, width, hard, soft, penalty):
    """Minimize present conflict length with independent barrel costs on a fixed grid."""
    allowed, via = maze.layers(width)
    r = maze.r
    if hard:
        locked = footprint(maze, width, hard, 0.002)
        allowed &= ~locked[:2]
        via &= ~locked[2]
    start, end = maze.ports(allowed).values()
    if not start or not end:
        return []
    priced = footprint(maze, width, soft, 0.002)
    via_price = (3.0 + 0.65 * penalty * priced[2]) / maze.step
    adj, ids, pos = graph(allowed, via, cost=1.0 + penalty * priced[:2], via_cost=via_price)
    distances, prev, _ = dijkstra(
        adj,
        directed=False,
        indices=[ids[v] for v in start],
        min_only=True,
        return_predecessors=True,
    )
    target = min((ids[v] for v in end), key=distances.__getitem__)
    if not np.isfinite(distances[target]):
        return []
    path = list(zip(*np.unravel_index(pos[backtrack(prev, target)], allowed.shape)))
    path = compact(path, allowed & ~priced[:2])

    def xy(v):
        return [round(float(maze.x[v[2]]), 6), round(float(maze.y[v[1]]), 6)]

    out, holes = [], []
    for u, v in zip(path, path[1:]):
        if u[0] != v[0]:
            a = xy(u)
            if any(dist(a, b) < max(r["diameter"], r["drill"] + r["holes"]) - 1e-8 for b in holes):
                return []
            holes.append(a)
            out.append([2, a, a, r["diameter"], r["drill"]])
        else:
            out.append([int(u[0]), xy(u), xy(v), width, 0])
    return out


def retain(bank, live, refresh, left, limit=2500):
    """Find compatible retained paths, trying lower-cost representatives first."""
    names = sorted(set(live) - set(refresh), key=lambda n: (len(live[n]), n))
    budget = limit

    def visit(i, kept, forbidden):
        nonlocal budget
        if budget <= 0:
            return None
        budget -= 1
        if budget % 64 == 0:
            left()
        if i == len(names):
            return kept
        n = names[i]
        for k in sorted(live[n] - forbidden, key=lambda k: (bank.rows[k]["cost"], k)):
            found = visit(i + 1, {**kept, n: k}, forbidden | bank.edges[k])
            if found is not None:
                return found
        return None

    return visit(0, {}, set())


def repair(bank, grids, pitches, width, left, guided, log, max_searches=24):
    """Generate a witness or return to the unmodified partial-solution portfolio."""
    domains = {n: set() for n in grids}
    for key, row in bank.rows.items():
        domains[row["net"]].add(key)

    def rank(k):
        return bank.rows[k]["cost"], k

    seeds = {n: min(d, key=rank) for n, d in domains.items()}
    active = {n for n, d in domains.items() if any(bank.edges[k] for k in d)}
    if not active:
        return ()
    log.update(
        catalog={n: sorted(d) for n, d in domains.items()},
        grids_mm={n: sorted(d) for n, d in grids.items()},
        attempts=[],
        guided=guided,
    )
    if guided:
        live, proof = certify(bank, domains, grids, width, left)
        log.update(proof=proof)
        choices = covers(active, proof["cuts"])
        log["lower_bound"] = choices[0][0] if proof["cuts"] else 0

        # Prefer release of high conflict pressure when the certified cost ties.
        def order(entry):
            cost, nets = entry
            load = sum(sum(len(bank.edges[k]) for k in domains[n]) / len(domains[n]) for n in nets)
            return cost, -load, nets

        choices.sort(key=order)
    else:
        live, choices = domains, [(len(active), tuple(sorted(active)))]
    calls = 0
    for _, names in choices:
        if calls >= max_searches or left() < 10:
            break
        kept = retain(bank, live, names, left)
        if kept is None:
            continue
        fixed = [row for k in kept.values() for row in bank.rows[k]["route"]]
        ordered = sorted(names, key=lambda n: (len(live[n]), len(domains[n]), n))
        paths = {n: bank.rows[seeds[n]]["route"] for n in names}
        attempt = dict(refresh=list(names), kept=kept, steps=[])
        log["attempts"].append(attempt)
        for turn in range(3):
            for n in ordered:
                if calls >= max_searches or left() < 10:
                    return ()
                soft = [row for other, x in paths.items() if other != n for row in x]
                if not conflicts(paths[n], fixed + soft, bank.rules):
                    continue
                steps = sorted({pitches[k] for k in domains[n]}, reverse=True)
                preferred = pitches[seeds[n]]
                pitch = ([preferred] + [s for s in steps if s != preferred])[turn % len(steps)]
                calls += 1
                route = negotiate(grids[n][pitch], width, fixed, soft, 8 * (turn + 1))
                attempt["steps"].append(dict(net=n, step=pitch, found=bool(route)))
                if route:
                    paths[n] = route
            if any(conflicts(x, fixed, bank.rules) for x in paths.values()) or any(
                conflicts(x, y, bank.rules) for x, y in combinations(paths.values(), 2)
            ):
                continue
            witness = dict(kept)
            witness.update({n: bank.add(n, x, 1, 2) for n, x in paths.items()})
            keys = tuple(witness[n] for n in sorted(witness))
            if frozenset(keys) in bank.rejected:
                break
            changed = sorted(n for n, k in witness.items() if k not in domains[n])
            log.update(
                witness=witness,
                refreshed=changed,
                cost=len(changed),
                tight=guided and len(changed) == log.get("lower_bound"),
            )
            return keys
    return ()
