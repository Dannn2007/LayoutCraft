import unittest
from layoutcraft import mcu_rules as mr, router
from layoutcraft.project import MM


def fixture():
    items = {
        "IC9": dict(value="STM32F103C8Tx", fp="Package_QFP:LQFP-48_7x7mm_P0.5mm",
                    pins={"5":"xa", "6":"xb", "8":"GND", "15":"SCK"}),
        "X2": dict(fp="Crystal:custom", pins={"1":"xa", "2":"GND", "3":"xb", "4":"GND"}),
    }
    pol = dict(layers=None, width=200000, track_gap=200000, track_edge=500000, pad_gap=200000,
               hole_gap=200000, pair_gaps={}, max_vias=None, via_allowed=True)
    d = dict(items=items, policy={n:dict(pol) for n in items["IC9"]["pins"].values()},
             c=dict(planes=[], keepouts=[], via_nm=[600000,300000]))
    mr.bind(d)
    b = dict(parts=[dict(ref=k, angle=0, at=[10*MM]*2, layer="F.Cu") for k in items],
             tracks=[dict(net=n, layer="F.Cu") for n in ("xa","xb")], vias=[])
    return d, b


class McuRuleTests(unittest.TestCase):
    def test_router_blocks_body_holes_but_allows_surface_routing(self):
        d, b = fixture()
        p = dict(size=[20*MM]*2, poses={"IC9":[10*MM,10*MM,0]})
        def space(n):return router.Space(d,p,n,[],[],[],100000)
        g = space("GND")
        self.assertFalse(g.via((100,100,0)))
        self.assertFalse(g.via((138,100,0)))
        self.assertTrue(g.via((139,100,0)))
        self.assertTrue(g.free((100,100,0),(101,100,0)))
        p["poses"]["IC9"]=[5*MM,5*MM,90]
        self.assertTrue(space("GND").via((100,100,0)))
        self.assertFalse(space("GND").via((50,50,0)))

    def test_reject_annulus_tangent_and_check_corner_distance(self):
        d, b = fixture()
        via = dict(net="GND", width=600000, at=[13800000,10000000])
        b["vias"]=[via]
        self.assertEqual(mr.audit(d,b)["violations"][0]["id"],mr.BODY)
        via["at"][0]+=1
        self.assertEqual(mr.audit(d,b)["status"],"PASS")
        via["at"]=[13750000,13750000]
        self.assertEqual(mr.audit(d,b)["status"],"PASS")
        via["widths"]={"In1.Cu":800000}
        self.assertEqual(mr.audit(d,b)["status"],"FAIL")

    def test_renamed_signals_and_case_ground(self):
        d,b=fixture()
        for n in ("xa","xb"):
            self.assertEqual(d["policy"][n]["layers"],["F.Cu"])
            self.assertFalse(d["policy"][n]["via_allowed"])
            self.assertEqual(d["policy"][n]["max_vias"],0)
        for n in ("GND","SCK"):
            self.assertTrue(d["policy"][n]["via_allowed"])
        d["policy"]["xa"]["layers"]=["B.Cu"]
        with self.assertRaises(ValueError):mr.bind(d)

    def test_untrusted_postroute_copper(self):
        d,b=fixture()
        d.pop("mcu_rules")
        d["net_aliases"]={"xa":"renamed"}
        b["tracks"][0]["net"]="renamed"
        self.assertEqual(mr.audit(d,b)["status"],"PASS")
        b["tracks"].append(dict(net="renamed",layer="B.Cu"))
        self.assertEqual(mr.audit(d,b)["violations"][0]["id"],mr.CLOCK)
        b["tracks"].pop()
        b["vias"].append(dict(net="xb",at=[MM,MM],width=600000))
        self.assertEqual(mr.audit(d,b)["violations"][0]["id"],mr.CLOCK)
        b["vias"].clear()
        b["parts"][1]["layer"]="B.Cu"
        self.assertEqual(mr.audit(d,b)["status"],"FAIL")
        b["parts"][1]["layer"]="F.Cu"
        b["tracks"].pop()
        self.assertEqual(mr.audit(d,b)["status"],"FAIL")

    def test_rotated_rect_and_unrelated_board(self):
        d,b=fixture()
        d["items"]["IC9"]["body_box_nm"]=[-MM,-2*MM,MM,2*MM]
        b["vias"]=[dict(net="GND",at=[11800000,10000000],width=600000)]
        self.assertEqual(mr.audit(d,b)["status"],"PASS")
        b["parts"][0]["angle"]=90
        self.assertEqual(mr.audit(d,b)["status"],"FAIL")
        d["items"].pop("IC9")
        mr.bind(d)
        self.assertNotIn("mcu_rules",d)
        self.assertEqual(mr.audit(d,b)["status"],"N/A")
