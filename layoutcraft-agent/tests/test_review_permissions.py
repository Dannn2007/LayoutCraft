"""The model may request a limited exception. Never erase a strict failure."""
import unittest
from layoutcraft.review_permissions import apply_request, classify
from layoutcraft.mcu_rules import BODY,CLOCK

def trial_report(row):
    return dict(status="FAIL",unconnected=0,drc_errors=0,parity=0,failures=["rulebook_FAIL","rule:"+row["id"]],
                rules=dict(blocking=[row["id"]],joint={"checked":True},
                   mcu={"bodies":{"IC":{"box_nm":[0,0,7000000,7000000]}},"violations":[row]}))

class TemporaryPermission(unittest.TestCase):
    def test_old_default(self):
        with self.assertRaises(PermissionError):
            apply_request({},{"body_inset_mm":1,"reason":"fixture"},False)
        with self.assertRaises(ValueError):
            apply_request({},{"clearance":0,"reason":"fixture"},True)

    def test_preserve_source(self):
        d={"mcu_rules":{"bodies":{"IC":{"box":[0,0,7000000,7000000]}}}}
        trial=apply_request(d,dict(reason="fixture",body_inset_mm=1),True)
        self.assertEqual(trial["mcu_rules"]["bodies"]["IC"]["box"][0],1000000)
        self.assertEqual(d["mcu_rules"]["bodies"]["IC"]["box"][0],0)

    def test_exact_limit(self):
        issue=dict(id=BODY,ref="IC",diameter_nm=600000,at_nm=[700000,3500000])
        v=trial_report(issue)
        self.assertEqual(classify(v,{"body_inset_mm":1},True),"FAIL")
        issue["at_nm"][0]-=1
        self.assertEqual(classify(v,{"body_inset_mm":1},True),"CONDITIONAL")
        self.assertEqual(classify(v,{"body_inset_mm":1},False),"FAIL")
        self.assertEqual(v["status"],"FAIL")
        for key in ("parity","unconnected","drc_errors"):
            self.assertEqual(classify(dict(v,**{key:1}),{"body_inset_mm":1},True),"FAIL")
        v["failures"].append("ground_disconnected")
        self.assertEqual(classify(v,{"body_inset_mm":1},True),"FAIL")

    def test_separate_clock(self):
        row=dict(id=CLOCK,net="osc",tracks_on=["F.Cu","B.Cu"],planes_on=[],vias_nm=[[1,2],[3,4]])
        v=trial_report(row)
        self.assertEqual(classify(v,{"body_inset_mm":3},True),"FAIL")
        self.assertEqual(classify(v,{"clock_vias_per_net":1},True),"FAIL")
        self.assertEqual(classify(v,{"clock_vias_per_net":2},True),"CONDITIONAL")
        row["planes_on"].append("In1.Cu")
        self.assertEqual(classify(v,{"clock_vias_per_net":2},True),"FAIL")
