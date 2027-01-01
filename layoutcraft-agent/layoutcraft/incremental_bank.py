"""Bounded packing on a fixed parent, with exact pair conflicts and scoped no-goods."""

from .incremental_maze import conflicts, metrics
from .project import digest


class Bank:
    def __init__(self, rules):
        self.rules = rules
        self.rows = {}
        self.edges = {}
        self.rejected = set()
        self.nodes = 0
        self.pruned = 0

    def add(self, net, route, gain, groups, *, incompatible=None):
        key = digest([net, sorted(route)])
        if key in self.rows:
            return key
        self.edges[key] = set()
        for other, row in self.rows.items():
            if net == row["net"]:
                continue
            hit = (incompatible(row["net"], row["route"]) if incompatible is not None
                   else conflicts(route, row["route"], self.rules))
            if hit:
                self.edges[key].add(other)
                self.edges[other].add(key)
        self.rows[key] = dict(
            net=net, route=route, gain=gain, full=int(gain == groups - 1), cost=metrics(route)
        )
        return key

    def choose(self, left, limit=6000):
        domains = {}
        for key, row in self.rows.items():
            domains.setdefault(row["net"], set()).add(key)
        best = (0, 0, 0, 0, 0)
        solution = ()
        self.nodes = self.pruned = 0

        def search(remaining, keys, score):
            nonlocal best, solution
            if self.nodes >= limit:
                return
            self.nodes += 1
            if self.nodes % 128 == 0:
                left()
            if score > best and frozenset(keys) not in self.rejected:
                best, solution = score, keys
            if not remaining:
                return
            bound = tuple(
                score[i]
                + sum(max(self.rows[k][field] for k in domain) for domain in remaining.values())
                for i, field in enumerate(("full", "gain"))
            )
            if bound < best[:2]:
                self.pruned += 1
                return
            net = min(remaining, key=lambda n: (len(remaining[n]), n))
            rest = {n: d for n, d in remaining.items() if n != net}

            def rank(k):
                # Dynamic remaining-space cost: number of other domains destroyed,
                # then fraction of options removed. Used only for branch order.
                removed = [len(v & self.edges[k]) / len(v) for v in rest.values()]
                row = self.rows[k]
                return (-row["full"], removed.count(1), sum(removed), -row["gain"], row["cost"], k)

            for key in sorted(remaining[net], key=rank):
                row = self.rows[key]
                filtered = {n: d - self.edges[key] for n, d in rest.items() if d - self.edges[key]}
                value = (row["full"], row["gain"], *(-v for v in row["cost"]))
                search(filtered, keys + (key,), tuple(a + b for a, b in zip(score, value)))
            search(rest, keys, score)

        search(domains, (), (0, 0, 0, 0, 0))
        return solution

    def describe(self):
        return dict(
            candidates=len(self.rows),
            conflicts=sum(map(len, self.edges.values())) // 2,
            rejected=len(self.rejected),
            nodes=self.nodes,
            pruned=self.pruned,
        )
