import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import numpy as np
from scipy.sparse import csr_matrix
from layoutcraft import review_spice as rs,spice,spice_bus,spice_copper as c

D=dict(items=dict(U1=dict(pins={"1":"P","2":"N"}),C1=dict(pins={"1":"N","2":"P"},value="100nF")))
P=dict(supply="U1.1",return_pin="U1.2",capacitor="C1",voltage_v=5,step_ma=20,rise_ns=20)


class TestSpice(unittest.TestCase):
    def test_unknown_and_injection(self):
        for bad in [dict(step_ma=True),dict(rise_ns=float("nan")),dict(supply="U1.3"),
                    dict(deck=".control"),dict(sense_pair=["U1.1","U1.2"]),dict(return_pin="U1.1")]:
            with self.assertRaises(ValueError):c.normalize(D,[dict(P,**bad)])
        self.assertAlmostEqual(c.normalize(D,[P])[0]["cap_f"],1e-7)

    def test_discovery_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=SimpleNamespace(root=Path(tmp),manifest=dict(simulation_policy=1),source=D)
            (w.root/"evidence").mkdir()
            f=w.root/"evidence/events.jsonl"
            f.touch()
            q=dict(risk="simple",reason="low risk")
            self.assertEqual(rs.assessment(w,0,0,rs.decision(w,q))["status"],"SKIPPED")
            q.update(risk="complex")
            with self.assertRaises(ValueError):rs.decision(w,dict(q,probes=[P]))
            f.write_text(json.dumps(dict(action="simulators_result",record=dict(backend="test"))))
            with self.assertRaises(ValueError):rs.decision(w,q)
            self.assertTrue(rs.decision(w,dict(q,probes=[P]))["probes"])
            self.assertEqual(rs.assessment(w,0,0,rs.decision(w,dict(q,gap="not supported")))["status"],"UNVERIFIED")

    def test_incomplete_and_non_finite(self):
        for times in [[0,.5,.8],[0,0,1],[0,1,.9],[0,np.nan,1]]:
            with self.assertRaises(spice.Unverified):spice.validate(np.column_stack([times,times]),1,1)

    def test_ideal_barrel_and_ground_transfer(self):
        a=csr_matrix(([1,1.e-8,1],([0,1,2],[1,2,3])),shape=(4,4))
        self.assertEqual(c.unit_sheet(a,0,3,[0,1]),(2.,1.))
        self.assertEqual(c.unit_sheet(a,3,0,[0,1]),(2.,-1.))
        with self.assertRaises(spice.Unverified):c.unit_sheet(a,1,2,[])

    def test_unavailable_or_changed_model(self):
        with patch.object(spice,"engine",return_value=dict(kind="unavailable")):
            self.assertEqual(spice.tps63070()["status"],"UNVERIFIED")
        with patch.object(spice,"MODEL",Path(__file__)):
            self.assertEqual(spice.tps63070()["status"],"UNVERIFIED")

    def test_population_and_unknown(self):
        val=spice_bus.capacitor_bank(dict(D["items"],C2=dict(D["items"]["C1"],dnp=True)),"P","N")
        self.assertEqual(val,{"C1":.1})
        with self.assertRaises(ValueError):spice_bus.capacitor_bank(D["items"],"P","P")

    @unittest.skipIf(spice.engine()["kind"]=="unavailable","requires ngspice")
    def test_real_charge_and_link(self):
        engine=spice.engine()
        r,e=spice.regeneration(24,5,100,100,engine)
        self.assertAlmostEqual(r["rise_v"],5,places=5)
        base=c.normalize(D,[P])[0]
        r,e=spice.port(base,10,10,engine)
        self.assertEqual(r["pulse_ir_mv"],.2)
        self.assertGreater(r["droop_mv"],10)
        self.assertIs(type(r["droop_mv"]),float)
        self.assertEqual(json.loads(json.dumps(r)),r)
