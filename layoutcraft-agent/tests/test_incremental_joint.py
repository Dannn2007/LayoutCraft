"""Tests for bounded, additive multi-signal repair. No board or KiCad required."""

from itertools import combinations, product
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from layoutcraft.incremental_cuts import connected, covers, support
from layoutcraft.incremental_return import split_faces
from layoutcraft.incremental_route import Incremental
from layoutcraft.patch_maze import graph


def flood(available, src, dst):
    seen = set()
    todo = [tuple(v) for v in np.argwhere(available[:2] & src)]
    while todo:
        l, y, x = todo.pop()
        if (l, y, x) in seen:
            continue
        seen.add((l, y, x))
        if dst[l, y, x]:
            return True
        for dx, dy in product(range(-1, 2), repeat=2):
            i, j = y + dy, x + dx
            if 0 <= i < available.shape[1] and 0 <= j < available.shape[2] and available[l, i, j]:
                todo.append((l, i, j))
        if available[2, y, x] and available[1 - l, y, x]:
            todo.append((1 - l, y, x))
    return False


class Cuts(unittest.TestCase):
    def test_crosscheck_reachability(self):
        rng = np.random.default_rng(107)
        for _ in range(180):
            a = rng.random((3, 5, 6)) < rng.uniform(0.1, 0.85)
            ports = rng.random((2, 2, 5, 6)) < 0.05
            self.assertEqual(connected(a, ports), flood(a, *ports))

    def test_mixed_resources_false_positive(self):
        # Neither choice works individually. The relaxed graph admits a fake path.
        free = np.zeros((3, 1, 5), bool)
        free[0] = True
        p = np.zeros((2, 2, 1, 5), bool)
        p[0, 0, 0, 0] = p[1, 0, 0, -1] = True
        g, h = free.copy(), free.copy()
        g[0, 0, 1] = h[0, 0, 3] = False
        self.assertFalse(connected(g, p))
        self.assertFalse(connected(h, p))
        self.assertTrue(connected(g | h, p))

    def test_exact_cover_bound_and_cost(self):
        cuts = [("B",), ("A", "C")]
        self.assertEqual(covers("ABC", cuts)[:2], [(2, ("A", "B")), (2, ("B", "C"))])
        self.assertEqual(covers("ABC", cuts, dict(A=9, B=1, C=2))[0], (3, ("B", "C")))

    def test_support_does_not_discard_any_solution(self):
        rng = np.random.default_rng(70)
        d = [{0, 1, 2}, {3, 4, 5}, {6, 7, 8}]
        for _ in range(100):
            edges = {i: set() for i in range(9)}
            for a, b in combinations(range(9), 2):
                if rng.random() < 0.6:
                    edges[a].add(b)
                    edges[b].add(a)
            live = support(d, edges)
            for opt in product(*d):
                if all(b not in edges[a] for a, b in combinations(opt, 2)):
                    self.assertTrue(all(x in q for x, q in zip(opt, live)))

    def test_nonempty_support_need_not_imply_global_solution(self):
        domains = [{0, 1}, {2, 3}, {4, 5}]
        edges = {a: {b for b in range(6) if a != b and a % 2 == b % 2} for a in range(6)}
        self.assertEqual(domains, support(domains, edges))
        self.assertFalse(
            any(all(b not in edges[a] for a, b in combinations(s, 2)) for s in product(*domains))
        )

    def test_barrel_costs_do_not_leak_to_surface(self):
        g, ids, _ = graph(
            np.ones((2, 1, 2), bool),
            np.ones((1, 2), bool),
            cost=np.full((2, 1, 2), 2.0),
            via_cost=np.array([[21.0, 72.0]]),
        )
        self.assertEqual(g[ids[0, 0, 0], ids[0, 0, 1]], 2.0)
        self.assertEqual(g[ids[0, 0, 0], ids[1, 0, 0]], 21.0)
        self.assertEqual(g[ids[0, 0, 1], ids[1, 0, 1]], 72.0)


class Returns(unittest.TestCase):
    @staticmethod
    def board(split=False):
        def rect(x, w):
            return [[[(x, 0), (x + w, 0), (x + w, 0.5), (x, 0.5)]]]

        items = [["pad", l, "R", str(i), rect(i, 0.25)] for i in range(4) for l in (0, 1)]
        anchors = [(0, (), str(i)) for i in range(4) for _ in (0, 1)]
        zones = [
            ("R", 0, rect(0, 1.5) + rect(2, 2) if split else rect(0, 4), 0.2, 0.25),
            ("R", 1, rect(0, 4), 0.2, 0.25),
        ]
        return dict(items=items, anchors=anchors, zones=zones)

    def test_connected_on_back_split_on_front(self):
        before = self.board()
        new = self.board(True)
        self.assertFalse(split_faces(before, new, [dict(net="R", layer=1)]))
        loss = split_faces(before, new, [dict(net="R", layer=0)])
        self.assertEqual([v["lost"] for v in loss], [4])
        self.assertFalse(split_faces(new, before, [dict(net="R", layer=0)]))

    def test_review_fallback_is_safe_even_on_timeout(self):
        runner = object.__new__(Incremental)
        bank = SimpleNamespace(rows={"a": dict(full=1)})
        with TemporaryDirectory() as folder:
            runner.root = Path(folder)
            runner.attempt = 0
            runner.cfg = {}
            runner.geo = {}
            runner.parent = runner.root / "old" / "a"
            runner.current = dict(board="source")

            def attempt(bank, keys):
                runner.attempt += 1
                self.assertEqual(runner.current["board"], "source")
                if runner.attempt == 2:
                    raise TimeoutError()
                runner.parent = runner.root / "review-1" / "a"
                runner.current = dict(board="review")
                return dict(passed=True, face_splits=[{}]), {}, {}

            runner._trial = attempt
            with patch("layoutcraft.incremental_route.alternatives", return_value=[(("b",), {})]):
                with self.assertRaises(TimeoutError):
                    runner.trial(bank, ("a",))
            self.assertEqual(runner.current["board"], "review")
            self.assertEqual(runner.parent.parent.name, "review-1")
