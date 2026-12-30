"""Contract and physics regressions for version 3 engineering sessions."""
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from copy import deepcopy

from scipy.sparse import csr_matrix
from layoutcraft import pdn,review_circuit as circuit,review_current as dc,review_blind as blind
from layoutcraft import review_terminals as pins
from tests.test_pdn import init
from tests.test_review_phase6b import fixture


class ReferenceCopper(TestCase):
    def test_explicit_width_and_order_keep_tree(self):
        d=init({"U3":[("VDD","P"),("VSS","GND")],"C7":[("","P"),("","GND")]})
        d["reference_overlay"]=True
        d["c"].update(edge=500000,clearance=200000)
        d["policy"]["GND"].update(width=680000,track_edge=400000,pad_gap=200000,
                                      track_gap=200000,hole_gap=200000,pair_gaps={})
        wire=dict(tracks=[["GND",0,[0,0],[10,10],680000]],vias=[],
                  routing=dict(power=dict(pairs=[],initial_vias=0)))
        for widths,critical in [({"GND":680000},[]),({},["GND"]),({"GND":680000},["GND"])]:
            d["c"].update(critical=critical,widths=widths)
            before=deepcopy(wire)
            self.assertIsNone(pdn.reference(d))
            self.assertEqual(pdn.reference(d,for_pour=True),"GND")
            with patch("layoutcraft.power.pours",return_value=[]):
                options=dict(pdn.variants(d,dict(size=[8000000,7000000]),wire,wire))
            self.assertEqual(list(options),["mesh","local","traces"])
            self.assertEqual(options["mesh"]["tracks"],before["tracks"])
            self.assertEqual(wire,before)
            zones=options["mesh"]["local_zones"]
            self.assertEqual({z["layer"] for z in zones},{"F.Cu","B.Cu"})
            self.assertTrue(all(z["minimum"]==680000 for z in zones))
        for key,value in (("keepouts",[[0,0,1,1]]),("thermal",["GND"])):
            x=deepcopy(d);x["c"][key]=value
            self.assertIsNone(pdn.reference(x,for_pour=True))
        d["policy"]["GND"]["layers"]=["F.Cu"]
        self.assertIsNone(pdn.reference(d,for_pour=True))


class ElectricalEvidence(TestCase):
    def test_dc_series_parallel_ideal_barrel_and_disconnection(self):
        # Two two-square conductors in parallel followed by a via and a third square.
        g=SimpleNamespace(graph=csr_matrix(([1.,1.,1.,1.,1.e-8,1.],([0,1,0,2,3,4],[1,3,2,3,4,5])),shape=(7,7)))
        drive=dc._network(g,[0])
        v=drive(0,5)
        self.assertAlmostEqual(v(0)-v(5),2*17.24/35,places=8)
        self.assertAlmostEqual(v(1)-v(2),0,places=8)
        self.assertAlmostEqual(v(3),v(4),places=8)
        for a,b in [(3,4),(1,6)]:
            with self.assertRaises(ValueError):drive(a,b)
        with self.assertRaises(ValueError):v(6)

    def test_control_is_not_a_return(self):
        d=fixture()
        d["items"]["A"]["functions"]["4"]="~{ON}/OFF_4"
        self.assertEqual(pins.role(d["items"]["A"],"4"),"signal")
        self.assertTrue(dc.control_on_return(d,"A.4"))
        for name in ["ON/OFF","EN","SHDN","FB","DISABLE","ENABLE"]:
            d["items"]["A"]["functions"]["4"]=name+"_4"
            with self.assertRaises(ValueError):pins.validate_port(d,"A.1","A.4")
            with self.assertRaises(ValueError):
                dc.validate(d,dict(current_ma=10,nets=["G"],links=[["A.4","C8.2"]]))
        cfg=dict(nets=["G"],links=[["A.2","C8.2"]])
        dc.validate(d,dict(cfg,current_ma=100,sense=["A.3","C8.2"]))
        for value in [0,True,-1,float("nan"),float("inf"),50001]:
            with self.assertRaises(ValueError):dc.validate(d,dict(cfg,current_ma=value))
        for pair in [["A.1","C8.2"],["A.1","C8.1"],["A.2","A.2"]]:
            with self.assertRaises(ValueError):dc.validate(d,dict(cfg,sense=pair))

    def test_transfer_preserves_units_and_incident(self):
        d=fixture()
        pair=("A.2","C8.2");probe=["A.3","C8.2"]
        measured={pair:dict(max_mohm=50.,contacts_mohm=[40.,50.],transfer=[dict(sense=probe,abs_mohm=21.)])}
        rows={r:dict(links=[list(pair)]) for r in ("a","b","@auto")}
        dc.annotate(rows,dict(a=dict(current_ma=10,sense=probe),b=dict(current_ma=40,sense=probe)),measured,d)
        self.assertEqual(rows["a"]["sheet"][0]["transfer"][0]["abs_uv"],210.)
        self.assertEqual(rows["b"]["sheet"][0]["drop_mv"],2.)
        self.assertEqual(rows["@auto"]["sheet"][0]["transfer"],[])
        self.assertNotIn("abs_uv",measured[pair]["transfer"][0])
        new=deepcopy(rows)
        new["a"]["copper_mm"]=1
        new["a"]["sheet"][0].update(max_mohm=60.,transfer=[])
        values=dc.changes(rows,new)
        self.assertEqual([q["trend"] for q in values],["up","unknown"])
        new["a"]["links"]=[["A.3","C8.2"]]
        self.assertEqual(dc.changes(rows,new),[])

    def test_unknown_never_overridden_by_disposition(self):
        w=SimpleNamespace()
        brief=dict(circuit=dict(relations={"loop":dict(sense=["A.3","C8.2"])}),
                   checks=[dict(id="return",a="A.2",b="C8.2")])
        checks=[dict(id="return",outcome="MISSED",limit=3,value=7)]
        rec=dict(checks=checks,circuit=dict(sheet_model="mesh",flags={"goal:return":"MISSED"},
                    measurements=dict(rows={"loop":dict(sheet=[])},board="pcb")))
        item=dict(findings=[dict(ref="A")])
        doc=blind.summary(rec,item)
        self.assertEqual(set(doc["required"]),{"blind:1","tradeoffs"})
        with patch.object(blind,"_scope",return_value=(rec,doc)),patch.object(blind.intent,"frozen",return_value=brief):
            with self.assertRaises(ValueError):blind.disposition(w,1,{})
            result=blind.disposition(w,1,{k:dict(action="accept",reason="A.4 shorter") for k in doc["required"]})
        self.assertTrue(result["hold"])
        self.assertEqual(result["bound"]["unresolved"][0]["targets"],dict(a="A.2",b="C8.2"))
        self.assertEqual(result["bound"]["missing"][0]["sense"],["A.3","C8.2"])

    def test_grouping_is_versioned(self):
        flags={str(i):"MISSED" for i in range(61)}
        rec=dict(circuit=dict(flags=flags))
        item=dict(findings=[dict(ref="A")]*3)
        self.assertEqual(len(blind.summary(rec,item)["required"]),64)
        rec["circuit"]["sheet_model"]="mesh"
        self.assertEqual(len(blind.summary(rec,item)["required"]),4)
        self.assertEqual(len(rec["circuit"]["flags"]),61)
        w=SimpleNamespace(manifest={"phase6":{"version":3}})
        with patch.object(circuit.intent,"frozen",return_value=dict(circuit=dict(relations={}))):
            self.assertIsNone(circuit.forecast(w,"route",1,None))
            w.manifest["phase6"]["version"]=2
            with self.assertRaises(ValueError):circuit.forecast(w,"route",1,None)
