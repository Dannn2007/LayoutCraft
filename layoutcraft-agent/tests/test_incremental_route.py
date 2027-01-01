"""Offline tests for fixed-copper recovery and joint search."""

import itertools
import random
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from layoutcraft.incremental_bank import Bank
from layoutcraft.incremental_maze import IslandMaze, conflicts, check_windows
from layoutcraft.incremental_route import delta_rows, evaluate, policy_for, frozen
from layoutcraft.__main__ import parser

R = dict(
    clearance=0.2, hole=0.33, holes=0.5, edge=0.2, width=0.2, minimum=0.13, diameter=0.56, drill=0.3
)


def wire(x, y, u, v, l=0):
    return [l, [x, y], [u, v], 0.14, 0]


def via(x, y):
    return [2, [x, y], [x, y], 0.56, 0.30]


class Portfolio(unittest.TestCase):
    def test_shadows(self):
        self.assertTrue(conflicts([via(1, 1)], [via(1.79, 1)], R))
        self.assertFalse(conflicts([via(1, 1)], [via(1.8, 1)], R))
        self.assertTrue(conflicts([wire(0, 0, 1, 1)], [wire(1, 0, 0, 1)], R))
        self.assertFalse(conflicts([wire(0, 0, 1, 1)], [wire(1, 0, 0, 1, 1)], R))
        self.assertTrue(conflicts([via(0.5, 0.5)], [wire(0, 0, 1, 1, 1)], R))

    def test_joint_choice_avoids_greedy_block(self):
        b = Bank(R)
        b.add("A", [wire(0, 0, 1, 0)], 1, 2)
        a = b.add("A", [wire(0, 2, 2, 2)], 1, 2)
        z = b.add("Z", [wire(0.5, -1, 0.5, 1)], 1, 2)
        self.assertEqual(set(b.choose(lambda: None)), {a, z})
        b.rejected.add(frozenset((a, z)))
        self.assertEqual(len(b.choose(lambda: None)), 1)
        b.rejected = {frozenset((a,))}
        self.assertEqual(
            set(b.choose(lambda: None)), {a, z}
        )  # No monotonicity assumption on refill.

    def test_exhaustive_reference(self):
        rng = random.Random(712)
        for trial in range(80):
            bank = Bank(R)
            domains = []
            for n in range(4):
                keys = [None]
                for _ in range(3):
                    x, y = rng.randrange(6), rng.randrange(6)
                    keys.append(
                        bank.add(
                            str(n), [wire(x, y, x + 1, y + rng.randrange(2))], rng.randint(1, 2), 3
                        )
                    )
                domains.append(keys)

            def score(keys):
                rows = [bank.rows[k] for k in keys]
                return (
                    sum(r["full"] for r in rows),
                    sum(r["gain"] for r in rows),
                    -sum(r["cost"][0] for r in rows),
                    -round(sum(r["cost"][1] for r in rows), 5),
                    -len(rows),
                )

            def feasible(keys):
                return all(k not in bank.edges[j] for j, k in itertools.combinations(keys, 2))

            all_sets = [tuple(filter(None, z)) for z in itertools.product(*domains)]
            expected = max(score(z) for z in all_sets if feasible(z))
            actual = bank.choose(lambda: None)
            self.assertTrue(feasible(actual))
            self.assertEqual(score(actual), expected)


class Guards(unittest.TestCase):
    def setUp(self):
        self.old = dict(
            physical={"S": {"1": ["1"], "2": ["2"]}, "P": {"3": ["3", "4"], "4": ["3", "4"]}},
            groups={"S": [("a",), ("b",)], "P": [("g", "h")]},
            opens={"S": 1},
            violations=[],
            schematic_parity=[],
            unconnected_items=[],
            pour_hash={"P": "a"},
        )
        self.new = deepcopy(self.old)
        self.new["physical"]["S"] = {"1": ["1", "2"], "2": ["1", "2"]}
        self.new["groups"]["S"] = [("a", "b")]
        self.new["opens"] = {}

    def ok(self):
        return evaluate(self.old, self.new, ["S"], ["P"])["passed"]

    def test_protection(self):
        self.assertTrue(self.ok())
        self.new["pour_hash"]["P"] = "b"
        self.assertFalse(self.ok())
        self.new["pour_hash"]["P"] = "a"
        self.new["physical"]["P"] = {"3": ["3"], "4": ["4"]}
        self.assertFalse(self.ok())

    def test_moved_issue_and_stalled(self):
        self.new["opens"] = {"S": 1}
        self.assertFalse(self.ok())
        self.new["opens"] = {}
        for state, k in ((self.old, "u"), (self.new, "v")):
            state["violations"] = [dict(type="gap", severity="error", items=[{"uuid": k}])]
        self.assertFalse(self.ok())

    def test_frozen_records(self):
        with TemporaryDirectory() as d:
            pcb = Path(d) / "test.kicad_pcb"
            pcb.write_text('(kicad_pcb\n\t(segment\n\t\t(width 0.2)\n\t\t(uuid "old")\n\t)\n)\n')
            h, ts = frozen(pcb)
            pcb.write_text(pcb.read_text().replace("0.2", "0.3"))
            h2, ts2 = frozen(pcb)
            self.assertEqual(h, h2)
            self.assertNotEqual(ts, ts2)
            pcb.write_text(pcb.read_text().replace("(kicad_pcb", "(kicad_pcb\n\t(footprint)"))
            self.assertNotEqual(h, frozen(pcb)[0])

    def test_append_only(self):
        old = {"t": ["A", *wire(0, 0, 1, 1)]}
        new = {**old, "u": ["B", *wire(1, 1, 2, 2)]}
        self.assertEqual(list(delta_rows(old, new, {"B": [wire(2, 2, 1, 1)]})), ["u"])
        with self.assertRaises(ValueError):
            delta_rows(old, new, {})
        del new["t"]
        with self.assertRaises(ValueError):
            delta_rows(old, new, {"B": [wire(2, 2, 1, 1)]})

    def test_policy(self):
        geo = dict(groups={"P": {}}, pours={"P": [[0, [1]]]}, footprints={})
        self.assertEqual(policy_for({}, geo, R)["exact_pours"], ["P"])
        for wrong in ({"protected": ["unknown"]}, {"min_width": 0.08}, {"min_witdh": 0.14}):
            with self.assertRaises(ValueError):
                policy_for(wrong, geo, R)

    def test_body_mask_and_layer(self):
        cfg = dict(
            gap=0.2,
            top_only=["X"],
            mask_windows=[[0, 0, 1, 1]],
            no_via_bodies=[{"ref": "U", "size_mm": [1, 2]}],
        )
        geo = dict(footprints={"U": [[5, 5], 45]})
        for n, row in (("P", via(5, 5)), ("S", wire(-1, 0, 2, 0)), ("X", wire(2, 1, 4, 5, 1))):
            with self.assertRaises(ValueError):
                check_windows(geo, cfg, {n: [row]})

    def test_old_stub_is_access_point(self):
        def rect(x, y, u, v):
            return [[[[x, y], [x, v], [u, v], [u, y]]]]

        g = dict(
            footprints={},
            outline=rect(0, 0, 10, 3),
            zones=[],
            clearances={},
            items=[
                ["pad", 0, "S", "A.1", rect(0.7, 1.3, 1.3, 1.7)],
                ["copper", 0, "S", "", rect(1, 1.4, 7, 1.6)],
                ["pad", 0, "S", "B.1", rect(8.7, 1.3, 9.3, 1.7)],
            ],
            anchors=[
                ["a", [[1, 1.5]], "a"],
                ["a", [[1, 1.5], [7, 1.5]], "t"],
                ["b", [[9, 1.5]], "b"],
            ],
            tracks={"t": True},
            physical={"S": {"a": ["a"], "b": ["b"]}},
        )
        m = IslandMaze(g, "S", R, dict(exact_pours=[]), 0.1)
        route, _ = m.propose(0.14, 0, 3, [], [], [], lambda: None)
        self.assertEqual(len(route), 1)
        self.assertEqual(sorted(route[0][1:3]), [[7, 1.5], [9, 1.5]])

    def test_discovery_default(self):
        args = parser().parse_args(["repair-incremental", "x.kicad_pcb", "--out", "fresh"])
        self.assertEqual(args.net, [])


class ElectricalContracts(unittest.TestCase):
    def test_through_pin_not_bottom_source(self):
        from layoutcraft.unified.two_grid import prepare
        from layoutcraft.project import save

        def rect(x, y, u, v):
            return [[[[x, y], [x, v], [u, v], [u, y]]]]

        with TemporaryDirectory() as d:
            p = Path(d)
            g = dict(
                outline=rect(0, 0, 10, 10),
                pins={"CLOCK": {"A": ["A"], "B": ["B"]}},
                clearances={},
                items=[
                    ["pad", 0, "CLOCK", "A", rect(1, 1, 2, 2)],
                    ["pad", 1, "CLOCK", "A", rect(1, 1, 2, 2)],
                    ["pad", 0, "CLOCK", "B", rect(8, 8, 9, 9)],
                ],
            )
            save(p / "geometry.json", g)
            prepare(p, ["CLOCK"])
            rows = (p / "pins.txt").read_text().splitlines()
            self.assertEqual(rows[1], "1 2 1")
            self.assertTrue(all(row.endswith(" 1") for row in rows[2:]))
            g["items"][-1][1] = 1
            save(p / "geometry.json", g)
            with self.assertRaises(ValueError):
                prepare(p, ["CLOCK"])

    def test_actual_link_and_branch(self):
        from layoutcraft.unified.electrical import audit

        cfg = dict(top_only=["N"], path_limits=[dict(net="N", source="A", sink="B", max_mm=5)])
        pads = [("A", "N", [0, 0]), ("B", "N", [5, 0])]
        data = [("N", 0, [0, 0], [5, 0]), ("N", 0, [2, 0], [2, 8])]
        r = audit(cfg, pads, data, [])
        self.assertTrue(r["passed"])
        self.assertEqual(r["links"][0]["measured"]["mm"], 5)
        route = [("N", 0, [0, 0], [1, 0]), ("N", 2, [1, 0], [4, 0]), ("N", 0, [4, 0], [5, 0])]
        r = audit(cfg, pads, route, [("N", [1, 0]), ("N", [4, 0])])
        self.assertFalse(r["passed"])
        self.assertEqual(r["links"][0]["measured"]["vias"], 2)
        self.assertFalse(audit(cfg, pads, route, [])["passed"])
        cfg["path_limits"][0]["max_mm"] = 4.99
        self.assertFalse(audit(cfg, pads, data, [])["passed"])

    def test_protected_copper_translation_is_a_loss(self):
        from layoutcraft.incremental_route import review_risk

        def region(x):
            return {"pours": {"G": [[0, [[[[x, 0], [x + 3, 0], [x + 3, 2], [x, 2]]]]]]}}

        r = review_risk(region(0), region(1), {"protected": ["G"]})
        self.assertEqual(r[0]["removed_mm2"], 2)
        self.assertEqual(review_risk(region(0), region(0), {"protected": ["G"]}), [])

    def test_ratsnest_endpoint_is_not_a_pad_split(self):
        def issue(a, b):
            return dict(
                type="unconnected_items",
                severity="error",
                items=[dict(uuid=k, description="pad [G]") for k in (a, b)],
            )

        t = Guards()
        t.setUp()
        for row in (t.old, t.new):
            row["physical"]["G"] = {"x": ["x", "y"], "y": ["x", "y"], "z": ["z"]}
            row["groups"]["G"] = [("x", "y"), ("z",)]
            row["opens"]["G"] = 1
        t.old["unconnected_items"] = [issue("x", "z")]
        t.new["unconnected_items"] = [issue("y", "z")]
        self.assertTrue(t.ok())
        t.new["unconnected_items"] = [issue("unknown", "z")]
        self.assertFalse(t.ok())
        t.new["unconnected_items"] = [issue("y", "z")]
        t.new["physical"]["G"] = {"x": ["x", "z"], "y": ["y"], "z": ["x", "z"]}
        self.assertFalse(t.ok())

    def test_same_pin_pairs_but_disconnected_old_track(self):
        t = Guards()
        t.setUp()
        t.old.update(track_nets={"seg": "S"}, attached={"seg": "1"})
        t.new.update(track_nets={"seg": "S"}, attached={})
        self.assertFalse(t.ok())
