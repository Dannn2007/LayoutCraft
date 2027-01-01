"""Joint loss on the *known* local conflict graph, not on hypothetical PCB routes."""
from functools import lru_cache


def resolve(options, edges, check, budget=24000):
    """One bounded search shared by selection and counterfactuals.

    Each row contains alternatives for one net, in the designer's preference
    order. A witness gives a lower bound. Unexpanded nonempty domains give
    an upper bound. Always exclude the same fixed nets from both operands.
    """
    names = list(options)
    domains = tuple(tuple(options[n]) for n in names)
    visits = 0

    def restrict(rest, fixed):
        banned = set().union(*(edges[k] for k in fixed))
        return tuple(tuple(k for k in row if k not in banned) for row in rest)

    @lru_cache(maxsize=None)
    def solve(rows):
        nonlocal visits
        cap = sum(bool(row) for row in rows)
        if not cap or visits >= budget:
            return (), cap
        visits += 1
        if visits % 64 == 1:
            check()
        first, rest = rows[0], rows[1:]
        best, upper = (), 0
        for key in first:
            sub, high = solve(restrict(rest, [key]))
            upper = max(upper, high + 1)
            if len(sub) + 1 > len(best):
                best = (key,) + sub
            if len(best) == cap:
                return best, cap
        # Omitting a net is allowed only when computing the coverage bound.
        if len(best) < cap - bool(first):
            sub, high = solve(rest)
            upper = max(upper, high)
            if len(sub) > len(best):
                best = sub
        return best, upper

    chosen, upper = solve(domains)

    def damage(fixed):
        rest = tuple(row for n, row in zip(names, domains) if n not in fixed)
        before, hi = solve(rest)
        after, end = solve(restrict(rest, fixed.values()))
        return [max(0, len(before) - end), hi - len(after)]

    # The first proposal is the counterfactual. A complete compatible
    # witness has zero loss for every one of its subsets.
    first = {n: row[0] for n, row in options.items() if row}
    conflicts = [[a, b] for i, a in enumerate(first) for b in list(first)[i+1:]
                 if first[a] in edges[first[b]]]
    losses = {n: [damage({n: k}) for k in row] for n, row in options.items()}
    pairs = []
    for i, a in enumerate(first):
        for b in list(first)[i+1:]:
            if first[a] in edges[first[b]]:
                continue
            delta = damage({a: first[a], b: first[b]})
            if delta[0] > losses[a][0][1] + losses[b][0][1]:
                pairs.append(dict(nets=[a, b], loss=delta))
    selected = {n: k for n, row in options.items() for k in row if k in chosen}
    return selected, dict(coverage=[len(chosen), upper], nets=len(names),
        loss=losses, first_conflicts=conflicts, joint_blockers=pairs,
        missing=sorted(set(names)-set(selected)), visits=visits,
        scope="Compatible geometry only. Loss counts other nets in this pool. Connectivity, DRC and design intent require board readback. Missing is not proof of infeasibility.")
