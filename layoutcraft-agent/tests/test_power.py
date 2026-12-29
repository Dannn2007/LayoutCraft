"""Negative controls and synthetic two-layer fixtures for the power planner."""
import unittest
from copy import deepcopy
from layoutcraft import power,power_metrics as metrics,objectives
from layoutcraft.rulebook import MM,OFFSET

def rect(x,y,u,v):
    return [[[[int(i*MM)+OFFSET,int(j*MM)+OFFSET] for i,j in ((x,y),(u,y),(u,v),(x,v))]]]

def fixture():
    def pad(ref,x,pin="1",net="M",y=3):
        return dict(ref=ref,pin=pin,net=net,at=[x*MM+OFFSET,y*MM+OFFSET],drill=[0,0],
                    shapes={"F.Cu":rect(x-.3,y-.3,x+.3,y+.3)})
    a,b=pad("U",1),pad("J",6)
    return dict(layers=["F.Cu","B.Cu"],pads=[a,b],vias=[],planes=[],
        tracks=[dict(net="M",layer="F.Cu",a=a["at"],b=b["at"],arc=False,width=300000,length=5000000)])

def intent():return dict(phase=["M"],supply=[],loops=[])

def pair():return dict(net="M",base=[2*MM,3*MM],extra=[3*MM,3*MM])

class PowerTests(unittest.TestCase):
    def test_pin_function_with_passive_bypass(self):
        d=dict(items={"Q":dict(fp="IC",pins={"1":"N","2":"G"},functions={"1":"VMB_1"}),
                      "D":dict(fp="Capacitor_SMD:X",pins={"1":"N","2":"G"}),
                      "C":dict(fp="Resistor_SMD:R",pins={"1":"N","2":"G"})},
               nets={"N":[["Q","1"],["D","1"],["C","1"]]},c=dict(critical=[]),
               joint=dict(groups=dict(ground=["G"],supply=["N"],phase=[],diff=[],clock=[],sense=[],pump=[],analog=[])))
        self.assertEqual(power.identify(d)["loops"][0]["capacitors"],[["D","1","2"]])
        d["items"]["D"]["pins"]["2"]="OTHER"
        self.assertEqual(power.identify(d)["loops"],[])

    def test_filled_sheet_lowers_geometric_cost(self):
        b=fixture()
        a=metrics.measure(intent(),b)
        b["planes"].append(dict(net="M",layer="F.Cu",polygons=rect(.8,2.25,6.2,3.75)))
        c=metrics.measure(intent(),b)
        self.assertLess(c["phase_total"],a["phase_total"])
        self.assertEqual(a["additional_mm2"],0)
        self.assertGreater(c["additional_mm2"],5)
        self.assertLess(c["additional_mm2"],8.1)

    def test_pair_requires_common_copper_on_both_faces(self):
        b=fixture()
        p=dict(net="M",layer="F.Cu",polygons=rect(1,2,4,4))
        b["planes"]=[p]
        def check():return metrics.measure(intent(),b,pairs=[pair()])["bridges"][0]["connected"]
        self.assertFalse(check())
        b["planes"].append(dict(p,layer="B.Cu",polygons=rect(1,2,2.4,4)+rect(2.6,2,4,4)))
        self.assertFalse(check())
        b["planes"][-1]=dict(p,layer="B.Cu")
        self.assertTrue(check())

    def test_no_return_over_a_plane_break(self):
        b=fixture()
        m=intent()
        m["loops"]=[dict(device="U",pin="1",returns=["2"],ground="G",net="M",capacitors=[["J","1","2"]])]
        for pad in list(b["pads"]):
            p=deepcopy(pad)
            p.update(pin="2",net="G")
            b["pads"].append(p)
        b["planes"].append(dict(net="G",layer="F.Cu",polygons=rect(0,2,2,4)+rect(4,2,7,4)))
        self.assertEqual(metrics.measure(m,b)["unresolved"],1)
        b["planes"][0]["polygons"]=rect(0,2,7,4)
        self.assertAlmostEqual(metrics.measure(m,b)["loop_total_mm"],10)

    def test_no_zone_across_keepout(self):
        d=dict(c=dict(edge=MM,planes=[],clearance=200000,keepouts=[]),power=intent(),
               policy={"M":dict(track_gap=200000,pad_gap=200000,pair_gaps={},layers=["F.Cu"],width=300000)})
        p=dict(size=[10*MM,10*MM])
        w=dict(tracks=[["M",0,[2*MM,3*MM],[6*MM,3*MM],300000]])
        self.assertEqual(len(power.pours(d,p,w,[])),1)
        d["c"]["keepouts"]=[[4*MM,3*MM,5*MM,5*MM]]
        self.assertEqual(power.pours(d,p,w,[]),[])

    def test_via_cap_and_prohibited_via(self):
        w=dict(vias=[["M",[MM,MM]]])
        d=dict(power=intent(),policy={"M":dict(via_allowed=True,max_vias=1)})
        self.assertEqual(power.parallel(d,{},w,[]),[])
        d["policy"]["M"].update(via_allowed=False,max_vias=None)
        self.assertEqual(power.parallel(d,{},w,[]),[])

    def test_accounting_and_unauthorized_copper(self):
        self.assertEqual(power.validate_plan({}, {}, {}),["unauthorized_power"])
        d=dict(c=dict(edge=MM,planes=[],clearance=200000,keepouts=[]),power=dict(supply=[],phase=[]))
        p=dict(size=[10*MM,10*MM])
        w=dict(vias=[],tracks=[],routing=dict(power=dict(initial_vias=2,final_vias=0,eliminated=0,pairs=[])))
        self.assertIn("via_accounting",power.validate_plan(d,p,w))
        w["local_zones"]=[{"net":"UNKNOWN"}]
        self.assertIn("unexpected_pour",power.validate_plan(d,p,w))


    def test_guard_against_hidden_regulator_detour(self):
        from tests.test_joint import board,synthetic
        def arm(label,driver,regulator):
            m=objectives.measure(synthetic(),board())
            m["power_copper"]=dict(phase_total=10,additional_mm2=0,bridges=[],loop_total_mm=driver+regulator,
                    unresolved=0,loops=[dict(pin="U8.4",net="VM",projected_mm=driver),
                                        dict(pin="U7.3",net="VB",projected_mm=regulator)])
            return dict(id=label,status="PASS",metrics=m)
        # The total drops sharply, but the second bank becomes longer.
        local=arm("local",8,17)
        raw=arm("traces",31,14)
        self.assertEqual(objectives.rank([local,raw])["id"],"local")
        self.assertEqual(objectives.rank_copper([local,raw])["id"],"traces")
        self.assertEqual(local["guard"],"return_detour")
        self.assertEqual(objectives.rank_copper([arm("local",12,13),raw])["id"],"local")

    def test_regulator_vi_pin_is_a_bypass_target(self):
        d=dict(items={"R":dict(fp="SOT",pins={"3":"VB","1":"G"},functions={"3":"VI_3","1":"GND_1"}),
                      "C":dict(fp="Capacitor_SMD:0603",pins={"1":"VB","2":"G"})},
               nets={"VB":[["R","3"],["C","1"]]},c=dict(critical=[]),
               joint=dict(groups=dict(ground=["G"],supply=["VB"],phase=[],diff=[],clock=[],sense=[],pump=[],analog=[])))
        self.assertEqual(power.identify(d)["loops"][0]["device"],"R")

