"""Operating conditions are evidence, not an auto-router policy."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from layoutcraft import review_decision as rd,spice_copper as cu


class Decision(unittest.TestCase):
    def test_product_counterexample(self):
        from unittest.mock import patch
        from layoutcraft import review_intent,review_spice
        log=[]
        w=SimpleNamespace(manifest=dict(source='src',phase6=dict(version=9)),source={},
            event=lambda a,r: log.append(dict(action=a,record=deepcopy(r))))
        def row(j):
            return dict(job=j,alternatives=dict(inventory=dict(eligible=[1,2],families=[1])))
        claim=dict(risk="drift",test="compare under load",alternative="independent reference")
        with patch.object(review_intent,'events',lambda w:iter(log)):
            self.assertTrue(rd.challenges(w))
            self.assertFalse(rd.challenges(SimpleNamespace(manifest=dict(phase6=dict(version=8)))))
            self.assertEqual(rd.product_test(w,row(1))['status'],'OPEN')
            for bad in (dict(claim,test=""),dict(claim,probes=[]),dict(claim,force_pass=True)):
                with self.assertRaises(ValueError):rd.product_test(w,row(1),bad)
            self.assertFalse(log)
            self.assertEqual(rd.product_test(w,row(1),claim)['status'],'MANUAL')
            self.assertEqual(rd.product_test(w,row(2))['claim'],claim)
            log[0]['record']['case']['base']=2
            with self.assertRaises(ValueError):rd.product_test(w,row(2))
            with self.assertRaises(ValueError):rd.product_test(w,row(9),claim)

    def test_matched_conditions_and_incomplete_case(self):
        from unittest.mock import patch
        from layoutcraft import review_intent,review_spice
        log=[]
        w=SimpleNamespace(manifest=dict(source='src'),source={},
            event=lambda a,r: log.append(dict(action=a,record=r)))
        claim=dict(risk="sag",test="step",alternative="branch",probes=[dict(step_ma=2)])
        row=dict(job=1,alternatives=dict(inventory=dict(eligible=[1,2],families=[1,2])))
        with patch.object(review_intent,'events',lambda w:iter(log)),patch.object(review_spice.copper,'normalize'),patch.object(review_spice,'consult') as call:
            call.return_value=dict(status="COMPUTED",rows=[])
            base=rd.product_test(w,row,claim)
            self.assertEqual([x["action"] for x in log],["challenge_opened","challenge_measured"])
            self.assertEqual(base['status'],'SINGLE')
            self.assertEqual(rd.product_test(w,dict(row,job=2))['status'],'UNVERIFIED')
            call.assert_called_with(w,2,1,claim['probes'])
            call.return_value.update(conditions='same',against=1,change=dict(status="COMPUTED",
                rows=[dict(port=['a','b','c'],delta=[dict(droop_mv=-2,overshoot_mv=3)])]))
            pair=rd.product_test(w,dict(row,job=2))
            self.assertEqual(pair['status'],'PAIRED')
            self.assertEqual(pair['hardware'],'UNVERIFIED')
            self.assertEqual(pair['pair']['rows'][0]['delta_overshoot_mv'],[3,3])
            self.assertEqual(pair['proof'],base['proof'])

    def test_only_strictly_proved_bounds(self):
        c=dict(metric="path_mm",id="reach",a="X.1",b="Y.1",op="<=",limit=7)
        groups={"X.1":[(0,0),(1000000,0)],"Y.1":[(7100000,0)]}
        self.assertEqual(rd.path_bounds([c],groups,.1),[])
        groups["Y.1"]=[(7500000,0)]
        hit,=rd.path_bounds([c],groups,.1)
        self.assertEqual(hit["pad_mm"],7.5)
        self.assertGreater(hit["lower_mm"],7)
        self.assertLess(hit["lower_mm"],7.5)
        self.assertEqual(rd.path_bounds([dict(c,op=">="),dict(c,metric="pad_mm")],groups,.1),[])
        self.assertEqual(rd.path_bounds([c],{},.1),[])

    def test_no_release_or_reviewer_bypass(self):
        old=SimpleNamespace(manifest={"phase6":{"version":7}})
        new=SimpleNamespace(manifest={"phase6":{"version":8}})
        result=dict(required={"blind:1":{"risk":"verify"}},proof="bound",assessment="proof",impact=["long"])
        self.assertIs(rd.view(old,"blind_review",result),result)
        self.assertIs(rd.view(new,"assess",result,True),result)
        self.assertEqual(rd.view(new,"blind_review",result)["required"],result["required"])
        self.assertEqual(rd.view(new,"deliver",dict(sealed=True,release="CANDIDATE_ONLY"))["release"],"CANDIDATE_ONLY")
        self.assertIn("impact",result)

    def test_version_isolation(self):
        for v in (0,5,6,7,8):
            w=SimpleNamespace(manifest={"phase6":{"version":v}})
            self.assertEqual(rd.enabled(w),v>=7)
        self.assertFalse(rd.enabled(SimpleNamespace()))

    def test_targets_are_not_new_hard_limits(self):
        rel=dict(priority="P0",links=[["X.1","Y.1"],["X.2","Y.2"]],
                 dc_budget=dict(drop_mv=50,why="a hypothesis"))
        data=dict(checks=[dict(metric="path_mm",a="Y.1",b="X.1")],
                  circuit={"relations":{"source":rel}},
                  simulation=dict(probes=[dict(rise_ns=100,private="secret"),dict(rise_ns=10000)]))
        before=deepcopy(data)
        out=rd.challenge(data)
        self.assertEqual(out["distinct_edges_ns"],[100,10000])
        self.assertEqual(out["inspect_both_legs"][0]["no_path_goal"],[["X.2","Y.2"]])
        self.assertNotIn("secret",str(out))
        self.assertEqual(data,before)
        self.assertEqual(cu.RANGES["rise_ns"][1],10000)

    def test_locations_and_units(self):
        a=dict(pair=["X.1","Y.1"],copper_mm=2,drop_mv=35,excess_mm=.5)
        b=dict(pair=["X.2","Y.2"],copper_mm=8,drop_mv=1,excess_mm=5)
        row=dict(priority="P0",relation="a",path=[a,b],
                 measurements=dict(drop_mv=dict(limit=50,value=36,status="WITHIN"),
                                   sense_uv=dict(limit=40,value=None,status="UNKNOWN")))
        checks=[dict(metric="path_mm",op="<=",a="Y.1",b="X.1",limit=3)]
        out=rd.feedback([row],checks)
        self.assertEqual(out["largest_observed_leg_drop"]["pair"],a["pair"])
        self.assertEqual(out["longest_without_pair_goal"]["pair"],b["pair"])
        self.assertEqual([r["half_budget"] for r in out["budget_challenge"]],["over","unknown"])
        self.assertNotIn("path_goal_mm",a)

    def test_same_port_distinct_cases(self):
        port=["IC.1","IC.2","C"]
        cases=[dict(status="COMPUTED",port=port,contacts=[i],zero_link=dict(droop_mv=12),
                    cases=[dict(droop_mv=i),dict(droop_mv=i+2)]) for i in (13,92)]
        sim=dict(probes=[dict(rise_ns=x) for x in (10000,100,100)],
                 rows=cases+[dict(port=port,status="UNVERIFIED")])
        out=rd.feedback([],[],sim,dict(inventory=dict(eligible=[3,7]))) 
        self.assertEqual(out["eligible"],[3,7])
        a,b,c=out["pulse_ranges_mv"]
        self.assertEqual(a["condition"]["rise_ns"],10000)
        self.assertEqual(b["added_vs_zero_link_mv"],[80,82])
        self.assertEqual(a["high"],15)
        self.assertNotIn("low",c)
        self.assertNotIn("rank",out)

    def test_no_probe_and_no_dc_do_not_pass(self):
        out=rd.feedback([],[],dict(status="UNVERIFIED"))
        self.assertIsNone(out["largest_observed_leg_drop"])
        self.assertEqual(out["pulse_ranges_mv"],[])
        self.assertEqual(out["simulation_status"],"UNVERIFIED")
        self.assertNotIn("verdict",out)
