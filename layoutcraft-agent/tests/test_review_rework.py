"""Offline tests for the notebook checkpoint path."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from layoutcraft.project import sha
from layoutcraft import review_rework as rr


class ReworkTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.sch = self.root/"sch/test.kicad_sch"
        self.sch.parent.mkdir()
        self.sch.write_text("source")
        self.manifest = {"source_data":"test"}
        self.out = self.root/"cad/out"
        self.out.mkdir(parents=True)
        (self.root/"cad/start.kicad_pcb").write_text("a")
        (self.root/"cad/start.kicad_pro").write_text("{}")
        self.events = []
        p = patch.object(rr,"measure",side_effect=self.fake)
        p.start()
        self.addCleanup(p.stop)
        self.r = rr.Rework(self)

    def event(self,k,v):
        self.events.append((k,v))

    def remaining(self):
        return 500

    def fake(self,pcb,*args):
        args[-1].write_text("{}")
        intact = [["a","b"]]
        broken = [["a"],["b"]]
        a = pcb.read_text()=="a"
        return dict(groups=dict(X=intact if a else broken,Y=broken if a else intact,
                                Z=[["a","b"],["c"]] if a else [["a"],["b","c"]]),
                    errors={} if a else {"clearance":2},opens={"Y":1} if a else {"X":1},
                    contract=["input"],poses={},zones={},min_width_um={})

    def test_rollback_and_stale(self):
        def notebook(*args):
            (self.out/"trial.kicad_pcb").write_text("b")
            return {"code":1}
        delta = self.r.execute(notebook,"","",1)["rework"]["checkpoints"][0]["delta"]
        self.assertEqual((delta["fixed"],delta["broken"]),(["Y"],["X"]))
        self.assertIn("Z",delta["merged"])
        self.assertIn("Z",delta["split"])
        self.assertEqual(delta["new_errors"],{"clearance":2})
        r = rr.Rework(self)
        for name in ("trial","../x","", "x/y"):
            with self.assertRaises(ValueError):
                r.use("restore",0,name=name,reason="test")
        self.assertEqual(r.state["head"],1)
        back = r.use("restore",0,name="back",reason="lost X")
        self.assertEqual(back["delta"]["fixed"],["X"])
        self.assertEqual(sha(self.out/"back.kicad_pcb"),sha(r.start))
        self.assertEqual(sha(self.out/"back.kicad_pro"),sha(r.rules))
        self.assertEqual(r.harvest()["checkpoints"],[])
        self.assertEqual((self.out/"trial.kicad_pcb").read_text(),"b")
        (r.db/"1/board.kicad_pcb").write_text("corrupt")
        with self.assertRaises(ValueError):
            r.use("restore",1,name="bad",reason="replay")
        self.assertFalse((self.out/"bad.kicad_pcb").exists())

    def test_contract_and_source(self):
        self.r.rules.write_text("changed")
        with self.assertRaises(ValueError):
            self.r.get(0)
        self.r.rules.write_text("{}")
        self.sch.write_text("other")
        with self.assertRaises(ValueError):
            rr.Rework(self)

    def test_siblings_and_missing_data(self):
        for name in ["b","c"]:
            (self.out/(name+".kicad_pcb")).write_text(name)
        d = self.r.harvest()
        self.assertEqual([a["base"] for a in d["checkpoints"]],[0,0])
        self.assertEqual(d["head"],0)
        self.r.use("select",2,reason="compare other branch")
        self.assertEqual(self.r.state["head"],2)
        (self.out/"evil.kicad_pcb").symlink_to(self.sch)
        self.assertEqual(self.r.harvest()["checkpoints"][0]["status"],"UNVERIFIED")
        self.assertEqual(self.r.state["head"],2)

    def test_invalid_input_not_promoted(self):
        (self.out/"tmp.kicad_pcb").write_text("x")
        with patch.object(rr,"measure",side_effect=ValueError("invalid")):
            self.assertEqual(self.r.harvest()["checkpoints"][0]["status"],"UNVERIFIED")
        self.assertEqual(len(self.r.state["versions"]),1)

    def test_dsn(self):
        dsn=self.out/"c.dsn"
        dsn.write_text('(unit um) (class Power B (rule (width 200))) (plane A) (wire (path F.Cu 100))')
        info=rr.router_inputs(dsn,{"Power":900})
        self.assertEqual(info["changed_defaults_um"],{"Power":[900,200]})
        self.assertEqual(info["plane_records"],1)
        self.assertEqual(self.r.harvest()["router_inputs"]["c.dsn"]["wire_records"],1)
        self.assertEqual(self.r.harvest()["router_inputs"],{})
