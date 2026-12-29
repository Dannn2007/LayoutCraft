"""P0 checks use old artifacts locally. No network, no design calls, no answers supplied to MCP."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from layoutcraft.review_session import (
    Workspace, diagnostic, load, save, sha, net_summary, legalize, centers,
)



class EvidenceTest(unittest.TestCase):
    def test_conflicting_evidence(self):
        repair = [{"target":"X","blockers":{"Y":3},"protected":["Z"],
                   "trials":[{"ripped":["Y"],"committed":False,"failure":"Y blocked"}]},
                  {"target":"W","protected":["W"]},{"target":"X","chain":[["X",["Y"]]]}]
        row = diagnostic(dict(net="X",progress={"local_repairs":repair,"restarts":[{"net":"X"}]}))
        self.assertEqual(row["trials"][0]["failure"],"Y blocked")
        self.assertEqual(row["conflict_chain"],[["X",["Y"]]])
        self.assertEqual(row["protected"],["Z"])
        self.assertEqual(row["failed_searches"],{"X":1})
        self.assertNotIn("solution",row)

    def test_no_proof(self):
        row = diagnostic({"reason":"timeout"})
        self.assertEqual(row["partial_count"],0)
        self.assertFalse(row["conflict_chain"])
        self.assertFalse(row["protected"])

    def test_summary_split(self):
        self.assertEqual(net_summary(dict(tracks=[["X",1,[0,0],[3000000,4000000],250000]],
                                          vias=[["X",[0,0]]])),{"X":[0.,5.,1,.25]})

    def test_locked_pose(self):
        d=dict(c=dict(size=[15000000]*2,max_size=[20000000]*2,edge=500000,gap=350000,sides={},keepouts=[],limits=[],fixed={}),
               items={r:dict(fp="R",bbox=[-1000000,-500000,1000000,500000]) for r in ("R5","R8")})
        poses,errors=legalize(d,{"R5":[6,6,0],"R8":[6,6,90]},{"R8"},3)
        self.assertTrue(errors)
        self.assertEqual(centers(d,poses)["R5"],[6,6,0])
        self.assertEqual(poses["R8"][2],90)
        self.assertNotEqual(poses["R8"][:2],poses["R5"][:2])


class StoreTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sch=Path(tmp.name)/"t.kicad_sch"
        sch.write_text("fixture")
        with patch("layoutcraft.review_session.import_design",return_value={"source_hash":sha(sch)}):
            self.w=Workspace.create(Path(tmp.name)/"run",sch)
        self.i,self.f=self.w.new("place",0,{})
        save(self.f/"design.json",self.w.source)
        save(self.f/"candidate.json",dict(poses={}))
        self.w.commit(self.f,dict(status="READY",layout=self.i))

    def test_branch_and_restore(self):
        before=self.w.checked(1)
        child,f=self.w.new("route",1,{})
        self.w.commit(f,dict(status="SEARCH_FAILED",layout=1))
        with self.assertRaises(ValueError):
            self.w.deliver(child,"wrong")
        self.assertEqual(before,self.w.checked(1))
        self.assertFalse((self.w.root/"delivery").exists())
        self.assertEqual(self.w.state(child)[3],{"poses":{}})

    def test_tamper_rejected(self):
        save(self.f/"candidate.json",dict(poses={"ref":"substituted"}))
        with self.assertRaises(ValueError):
            self.w.state(1)

    def test_replacing_seal_rejected(self):
        save(self.f/"seal.json",{})
        with self.assertRaises(ValueError):
            self.w.state(1)

    def test_external_path_and_negative_id(self):
        for i in ("../",0,-10,True):
            with self.assertRaises(ValueError):
                self.w.checked(i)

    def test_changed_source(self):
        self.w.sch.write_text("changed")
        with self.assertRaises(ValueError):
            self.w.state(1)
