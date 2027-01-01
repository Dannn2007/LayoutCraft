"""Offline counterexamples and deterministic coverage checks for local copper."""
from copy import deepcopy
from itertools import combinations, product
from random import Random
import time
import unittest
from unittest.mock import patch

from layoutcraft import review_copper as rc
from layoutcraft.routing_loss import resolve
from layoutcraft.project import MM
from layoutcraft.review_repair import signatures


class Loss(unittest.TestCase):
    def test_joint_obstruction_despite_safe_singles(self):
        options = {"A":["a","aa"], "B":["b","bb"], "C":["c","d"]}
        graph = dict(a={"c"}, aa=set(), b={"d"}, bb=set(), c={"a"}, d={"b"})
        chosen, r = resolve(options, graph, lambda: None)
        self.assertEqual(chosen, {"A":"a","B":"bb","C":"d"})
        self.assertEqual(r["loss"]["A"][0], [0,0])
        self.assertEqual(r["loss"]["B"][0], [0,0])
        self.assertEqual(r["joint_blockers"], [dict(nets=["A","B"],loss=[1,1])])

    def test_bounds_against_exhaustive_graphs(self):
        rng = Random(52)
        for i in range(70):
            ops = {n:[(n,j) for j in range(rng.randrange(4))] for n in range(5)}
            graph = {k:set() for row in ops.values() for k in row}
            for a,b in combinations(graph,2):
                if a[0] != b[0] and rng.random() < .36:
                    graph[a].add(b)
                    graph[b].add(a)
            def optimum(exclude=None, fixed=None):
                choices = [[None]+row for n,row in ops.items() if n!=exclude]
                best = 0
                for pick in product(*choices):
                    nodes = set(pick)-{None}
                    if fixed and graph[fixed] & nodes:continue
                    if not any(graph[k] & nodes for k in nodes):
                        best = max(best, len(nodes))
                return best
            count = optimum()
            chosen,r = resolve(ops,graph,lambda:None)
            self.assertEqual(r["coverage"], [count,count])
            self.assertEqual(len(chosen),count)
            self.assertFalse(any(graph[k] & set(chosen.values()) for k in chosen.values()))
            _,bounded = resolve(ops,graph,lambda:None,budget=i%6)
            self.assertTrue(bounded["coverage"][0] <= count <= bounded["coverage"][1])
            for n,row in ops.items():
                baseline = optimum(n)
                for j,key in enumerate(row):
                    loss = baseline - optimum(n,key)
                    self.assertEqual(r["loss"][n][j],[loss,loss])
                    lo,hi = bounded["loss"][n][j]
                    self.assertTrue(lo<=loss<=hi)

    def test_partial_does_not_prove_infeasibility(self):
        _,r = resolve({"n":["a"]},{"a":set()},lambda:None,budget=0)
        self.assertEqual(r["coverage"], [0,1])


class Geometry(unittest.TestCase):
    def setUp(self):
        self.d = dict(nets={n:[("U","1"),("R","2")] for n in "ABC"},
                      c=dict(planes=[],via_nm=[600000,300000],clearance=200000,critical=[]),
                      policy={n:dict(width=200000,layers=None,max_vias=None,via_allowed=True) for n in "ABC"},
                      joint=dict(pairs=[]))
        self.p = dict(poses={},size=[10*MM,10*MM])
        self.w = dict(tracks=[["A",0,[MM,MM],[4*MM,MM],200000],
                              ["B",0,[5*MM,MM],[5*MM,6*MM],200000],
                              ["A",0,[4*MM,MM],[4*MM,2*MM],200000]],vias=[])
        self.seed = {n:([t for t in self.w["tracks"] if t[0]==n],[]) for n in "AB"}

    def solve(self, data, seconds=3):
        return rc.plan(self.d,self.p,{},1,self.seed,self.w,data,time.monotonic()+seconds)

    def test_edit_only_requested_piece_and_readback_signatures(self):
        old = deepcopy(self.seed)
        change = dict(remove_tracks=[1],tracks=[[0,.25,[4,1],[4,1.5]],[0,.4,[4,1.5],[4,2]]])
        seed,r = self.solve(dict(edit={"A":[change]}))
        self.assertEqual(seed["B"],old["B"])
        self.assertEqual([t[4] for t in seed["A"][0]],[200000,250000,400000])
        self.assertEqual(r["signatures"],signatures(dict(tracks=seed["A"][0],vias=[])))
        self.assertEqual(self.seed,old)

    def test_joint_choice_and_no_partial_freeze(self):
        clash = dict(replace=True,tracks=[[0,.2,[1,1],[6,1]]])
        chosen,r = self.solve(dict(edit={"A":[clash,{}],"B":[{}]}))
        self.assertEqual(chosen,self.seed)
        self.assertEqual(r["loss"]["A"],[[1,1],[0,0]])
        self.assertEqual(r["selected"]["A"],1)
        self.assertIsNone(self.solve(dict(edit={"A":[clash],"B":[{}]}))[0])
        self.assertIn("Fixed copper conflict",self.solve(dict(edit={"A":[clash]}))[1]["rejected"][0]["reason"])

    def test_constraints_and_invalid_edits(self):
        rc.protect(self.d,dict(top_only=["A"]))
        bad=[{"remove_tracks":[-1]},{"remove_tracks":[0,0]},{"path":"/tmp"},
             {"tracks":[[0,.1,[2,2],[2,4]]]},{"vias":[[3,3]]},
             {"tracks":[[1,.3,[1,1],[2,1]]]},{"tracks":[[0,.3,[False,1],[2,1]]]}]
        for change in bad:
            self.assertIsNone(self.solve(dict(edit={"A":[change]}))[0])
        with self.assertRaises(TimeoutError):self.solve(dict(edit={"A":[{}]}),-1)
        with self.assertRaises(ValueError):self.solve(dict(auto=["x"]))
        with self.assertRaises(ValueError):self.solve(dict(eval="no"))

    def test_electrical_guard_is_monotone_and_checked_on_actual_copper(self):
        link = dict(net="A",source="U.1",sink="R.2",max_mm=4)
        guard = rc.protect(self.d,dict(top_only=["A"],path_limits=[link]))
        self.assertEqual(rc.protect(self.d,dict(path_limits=[dict(link,max_mm=9)]),guard),guard)
        self.assertEqual(self.d["policy"]["A"]["max_vias"],0)
        pads=[("U.1","A",[MM,MM]),("R.2","A",[4*MM,2*MM])]
        self.assertTrue(rc.audit(guard,pads,self.w)["passed"])
        self.assertFalse(rc.audit(guard,pads,dict(self.w,zones=[["B.Cu","A",True]]))["passed"])
        self.assertFalse(rc.audit(guard,pads,dict(self.w,vias=[["A",[MM,MM],600000,300000]]))["passed"])
        self.assertFalse(rc.audit(guard,pads[:-1],self.w)["passed"])
        self.assertFalse(rc.audit(dict(path_limits=[dict(link,max_mm=3.9)]),pads,self.w)["passed"])
        with self.assertRaises(ValueError):rc.protect(self.d,dict(path_limits=[dict(link,sink="Z.3")]))

    def test_native_detour_sees_selected_and_protected_nets(self):
        def route(*args,skip,resume,**kw):
            self.assertEqual(skip,{"A","B"})
            self.assertIn("B",resume)
            x = 2 if "A" in resume else 1
            return dict(tracks=[["C",0,[MM,x*MM],[2*MM,x*MM],200000]],vias=[])
        with patch.object(rc.router,"_route",side_effect=route):
            seed,r = self.solve(dict(edit={"A":[{}]},auto=["C"]))
        self.assertEqual(r["before_detour"]["coverage"], [1,1])
        self.assertEqual(r["selected"]["C"], "native:detour")
        self.assertEqual(seed["B"],self.seed["B"])
