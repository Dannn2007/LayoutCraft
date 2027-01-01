from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from layoutcraft import (review_mcp, review_minimal as lite,review_spice as rs,
                         review_decision as rd,review_choices as rc)

def board():
    return {"items":{"U1":{"pins":{"1":"P","2":"GND"},
        "pads":[{"pin":x} for x in ("1","2","2")]},
        **{"C"+str(i):dict(pins={"1":"P","2":"GND"},value="10uF",pads=[{"pin":"1"},{"pin":"2"}])
           for i in [1,2]}}}

class ReviewLight(unittest.TestCase):
    def test_invalid_pair_does_not_hide_other_measurements(self):
        from layoutcraft import review_paths as paths
        w=SimpleNamespace(manifest=dict(contact_feedback=1),
                          state=lambda i:(Path('.'),dict(variant='ok'),board(),{}))
        key=("U1.2","C1.2")
        def measure(w,f,r,d,links,details):
            self.assertEqual(links,[key])
            details[key]=[2.5,3.0]
            return {key:2.5},{}
        with patch.object(paths,'load',return_value={}),patch("layoutcraft.review_circuit.copper",side_effect=measure) as engine:
            r=paths.measure(w,1,[["C1.1","C1.2"],key,["U2.1","C1.1"],key])
            self.assertEqual([x["status"] for x in r["rows"]],["INVALID","COMPUTED","INVALID","COMPUTED"])
            self.assertEqual(r["invalid_links"],2)
            self.assertEqual(r["rows"][1]["max_projected_mm"],3.)
            self.assertIsNone(r["rows"][0]["projected_mm"])
            self.assertEqual(paths.measure(w,1,[["C1.1","C1.1"]])["invalid_links"],1)
            engine.assert_called_once()

    def test_through_running_centre_and_radial_distance(self):
        from layoutcraft.review_copper import audit
        pads=[("U.1","P",(1000000,60000)),("K.2","P",(4000000,0))]
        wire=dict(tracks=[("P",0,(0,0),(5000000,0),200000)],vias=[])
        limit=dict(net="P",source="U.1",sink="K.2",max_mm=3.05)
        guard=lambda: audit(dict(path_limits=[limit]),pads,wire)
        self.assertEqual(guard()["links"][0]["measured"]["mm"],3.06)
        self.assertEqual(guard()["failures"],["length:P"])
        limit["max_mm"]=3.06
        self.assertTrue(guard()["passed"])
        pads[0]=("U.1","P",(1000000,100001))
        self.assertFalse(guard()["passed"])
        self.assertIn("unverified",guard()["failures"][0])

    def test_repeated_pins_require_every_path(self):
        from layoutcraft.review_copper import audit
        pins=[("U.1","P",(x,0)) for x in (0,1000000)]+[("C.1","P",(4000000,0))]
        wire=dict(tracks=[("P",0,(0,0),(1000000,0),200000),
                          ("P",0,(1000000,0),(4000000,0),200000)],vias=[])
        spec=dict(net="P",source="U.1",sink="C.1",max_mm=4)
        check=lambda: audit(dict(path_limits=[spec]),pins,wire)
        self.assertTrue(check()["passed"])
        self.assertEqual(check()["links"][0]["measured"]["mm"],4)
        spec["max_mm"]=3.5
        self.assertFalse(check()["passed"])
        spec["max_mm"]=5
        wire["tracks"].pop(0)
        self.assertFalse(check()["passed"])
        self.assertIsNone(check()["links"][0]["measured"])

    def test_interfaces(self):
        for manifest,names in [(dict(minimal=1),lite.TOOLS),(dict(basic_tools=1),lite.BASE)]:
            w=SimpleNamespace(manifest=manifest)
            self.assertEqual(set(review_mcp.build(w)._tool_manager._tools),set(names))
            self.assertFalse({"assess","review","confirm_design","design_brief"}&set(names))
        with self.assertRaises(ValueError):lite.enable(SimpleNamespace(manifest={"phase6":{"version":9}}))

    def test_4_probes_8_rows_same_pin_different_slew(self):
        probes=[dict(supply="U1.1",return_pin="U1.2",capacitor="C"+str(i),step_ma=300,voltage_v=3,rise_ns=x)
                for i,x in ((1,10000),(2,10000),(2,100),(1,100))]
        cs=rs.copper.normalize(board(),probes,physical=True)
        self.assertEqual(len(cs),8)
        zero={"droop_mv":8,"overshoot_mv":0,"pulse_ir_mv":2}
        with patch.object(rs.spice,"port",return_value=(zero,{})),patch.object(rs.copper,"extract",
                return_value=dict(series_mohm=10,projected_mm=5)):
            rows=[rs._row(c,{},object(),{})[0] for c in cs]
        x=dict(job=3,board='abc',conditions='both',ngspice='a',status='COMPUTED',rows=rows,probes=probes)
        y=deepcopy(x)
        x["rows"][-1]["cases"][-1]["droop_mv"]=23.
        x.update(against=1,change=rs.compare(x,y))
        z=rd.feedback([],[],x,dict(pulse=rc.port_change(x)))
        self.assertEqual(len(z["matched_pulse_change"]),8)
        self.assertEqual(z["matched_pulse_change"][-1]["delta_droop_mv"],[0,15])
        for i,r in enumerate(z["pulse_ranges_mv"]):
            self.assertEqual(r["condition"]["rise_ns"],probes[i//2]["rise_ns"])
            self.assertEqual(r["condition"]["capacitor"],r["port"][-1])
            self.assertEqual(r["contacts"]["U1.2"],[i%2,2])
        for key in ["condition","contacts","cases"]:
            bad=deepcopy(y);bad["rows"][-1].pop(key)
            self.assertEqual(rs.compare(x,bad)['status'],'UNVERIFIED')
        y["rows"].reverse()
        self.assertEqual(rs.compare(x,y)['status'],'UNVERIFIED')
        for r in rows:r.pop("condition")
        self.assertEqual(rd.feedback([],[],x)['simulation_status'],'UNVERIFIED')

    def test_no_invented_probes_or_automatic_choice(self):
        w=SimpleNamespace(compare=lambda a,b:dict(states=["PASS","PASS"]))
        seen=[dict(action="simulate_result",record=dict(status="UNVERIFIED",probes=[{}]))]
        with patch.object(lite.review_intent,"events",return_value=seen),patch.object(rs,"run") as run:
            self.assertEqual(lite.compare(w,1,2)["port_check"]["status"],"NOT_REQUESTED")
            run.assert_not_called()
            seen.insert(0,dict(action="simulate_result",record=dict(status="COMPUTED",probes=[1],evidence="old")))
            run.return_value={"status":"UNVERIFIED"}
            self.assertEqual(lite.compare(w,1,2)["port_check"]["status"],"UNVERIFIED")
            run.assert_called_once_with(w,2,[1],1)
