from copy import deepcopy
import unittest
import shapely as sh
from layoutcraft import pdn,objectives,power
from layoutcraft.pdn_metrics import grounded
from tests.test_causal import board

def init(table):
    d=board(table)
    d.update(pdn_version=1,return_pin_policy="ground-function-v1",policy={"GND":dict(layers=None,pending=[])})
    d["c"].update(critical=[],keepouts=[],layers=2,widths={},thermal={})
    d["joint"]=objectives.identify(d)
    d["power"]=power.identify(d)
    return d

class PDN(unittest.TestCase):
    def test_return_requires_plating(self):
        class Image:
            faces=["F.Cu","B.Cu"]
            pins={("U2","1"):[dict(at=[2,2],shapes={"F.Cu":1})]}
            drills={"GND":[]}
            def image(self,n,z):return (sh.union_all([sh.box(0,0,4,4),sh.box(6,0,9,4)]),0)
        m=Image()
        g,holes,miss=grounded(m,"GND",[("U2","1")])
        self.assertTrue(g["B.Cu"].is_empty)
        m.drills["GND"]=[([3,3],m.faces),([7,3],m.faces)]
        g,holes,miss=grounded(m,"GND",[("U2","1")])
        self.assertEqual(g["B.Cu"].area,16)
        self.assertEqual(holes,[[3,3]])

    def test_domains_and_keepouts(self):
        d=init({"U3":[("VDD","P"),("VSS","GND")],"C7":[("","P"),("","GND")]})
        self.assertEqual(pdn.reference(d),"GND")
        for key,val in (("layers",4),("keepouts",[[0,0,1,1]]),("widths",{"GND":400000}),("critical",["GND"])):
            q=deepcopy(d);q["c"][key]=val
            self.assertIsNone(pdn.reference(q))
        d["joint"]["groups"]["ground"].append("AGND")
        self.assertIsNone(pdn.reference(d))

    def test_rails_grounded_enable_and_missing_cap(self):
        for pin in ("V+","AVCC","VCC","AVDD","VDD"):
            d=init({"U9":[(pin,"+3.3V"),("GND","GND"),("EN","GND")],"J5":[("","GND"),("","+3.3V")]})
            self.assertIn("+3.3V",d["joint"]["groups"]["supply"])
            q=d["power"]["loops"][0]
            self.assertEqual(q["capacitors"],[])
            self.assertEqual(q["returns"],["2"])

    def test_tests_require_known_path(self):
        t=dict(prediction="回流距离可能缩短",watch="wire",id="P")
        self.assertEqual(pdn.tests([{"id":"P"}],[t]),[t])
        for rows in ([t,t],[dict(t,id="B")],[dict(t,watch="waive")],[dict(t,x=2)]):
            with self.assertRaises(ValueError):pdn.tests([{"id":"P"}],rows)

    def test_guard_does_not_buy_a_shorter_wire_with_rail_loss(self):
        def row(n,sheet,gap,loop):
            return dict(id=n,metrics=dict(pdn=dict(feeds=[1],worst_squares=sheet,signals=dict(gap_mm=gap),
                     functional=dict(gap_mm=gap)),total=dict(vias=0,mm=10),power_copper=dict(
                     loops=[dict(pin="U.1",projected_mm=loop)],loop_total_mm=loop,unresolved=0)))
        v={q["id"]:q for q in (row("shield",8,0,2),row("mesh",1,1,10),row("traces",3,20,2))}
        self.assertEqual(pdn.choose(v)["id"],"traces")
        self.assertEqual(v["mesh"]["guard"],"return_detour")
        self.assertEqual(v["shield"]["guard"],"supply_loss")

    def test_unmeasured_predictions(self):
        t=dict(prediction="减少缺口",watch="rail",id="P")
        d=dict(paths=[dict(id="P",kind="reset",metric="gap")],tests=[t])
        metric=dict(power_copper=dict(loop_total_mm=0),total=dict(mm=1,vias=0),
            pdn=dict(worst_squares=None,functional=dict(gap_mm=0),paths={"P":dict(length_mm=0,gap_mm=0)}))
        rows=[dict(id=x,status='PASS',metrics=metric) for x in ('shield','traces')]
        self.assertEqual(pdn.compare(rows,d)[0]["tests"][0]["direction"],"unmeasured")
        self.assertEqual(pdn.compare(rows[:1],d),[])
