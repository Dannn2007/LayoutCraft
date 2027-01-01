import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from layoutcraft import review_native_flow as flow, review_native_options as opt
from layoutcraft import review_native_peer as peer, review_native_project as project
from layoutcraft.project import sha, save


class OptionsTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.rows=[]
        self.info=dict(basis="private-id",facts=dict(schematic="",sheets={},objective="function"),
                       versions={},reviews={},previous_judgments=[],circuit={})
        for i in [0,1]:
            v="V00"+str(i+1)
            f=root/"versions"/v
            f.mkdir(parents=True)
            (f/project.SCH).write_text("(kicad_sch)")
            self.info["facts"]["schematic"]=sha(f/project.SCH)
            (f/project.PCB).write_text('(kicad_pcb (title_block (title "PRIVATE")) (segment '+str(i)+'))')
            h=sha(f/project.PCB)
            self.info["versions"][v]=h
            (f/"geometry.jsonl").write_text('{"layers":["F.Cu","B.Cu"]}\n')
            (f/"surfaces.jsonl").write_text("[]")
            save(f/"capture.json",dict(filename=project.PCB))
            self.rows.append(dict(hash=h,version=v,hard_native=0,parity_checked=True,
                             poses={"A1":[0,0,0,"F.Cu"],"B1":[1+i,0,0,"F.Cu"],"R1":[3,0,0,"F.Cu"]},
                             tracks=4,copper=h,outline="edge",layers=["F.Cu","B.Cu"],open_nets=[]))
        self.root=root
        self.intent=dict(hash="intent",plan={"modules":{"a":["A1"],"b":["B1"]}},
                         paths={"supply":dict(refs=["A1","B1"])})

    def test_reject_rigid_and_unrelated_changes(self):
        a,b=self.rows
        for poses in (a["poses"],dict(a["poses"],R1=[4,5,0,"F.Cu"]),
                      {"A1":[8,8,90,"F.Cu"],"B1":[8,7,90,"F.Cu"],"R1":[8,5,90,"F.Cu"]}):
            self.assertFalse(opt.relative_change(a,dict(b,poses=poses),["A1","B1"]))
        self.assertTrue(opt.relative_change(a,b,["A1","B1"]))
        self.assertEqual(opt.check_locks(b,{"fixed":{"B1":[1,0,0,"F.Cu"]}}),["B1"])

    def test_blind_mapping_and_partial_read(self):
        def compare(reverse,partial):
            def call(w,ctx,files,**kw):
                self.assertNotIn("PRIVATE",str(files))
                self.assertNotIn("V001",str(ctx))
                self.assertNotIn("private-id",str(ctx))
                self.assertEqual(b"segment 1" in files["X/"+project.PCB],reverse)
                return dict(choice="X",X="observed",Y="observed",judgment="usable"),[
                    f for f in files if not partial or not f.startswith("Y/")]
            with patch.object(peer,"views",return_value={}),patch("layoutcraft.review_blind.independent_call",call), \
                 patch("secrets.SystemRandom.sample",return_value=self.rows[::-1] if reverse else self.rows):
                return peer.compare_boards(self.root,self.info,self.rows,"fake",time.time()+99)
        for reverse in (True,False):
            r=compare(reverse,False)
            self.assertEqual(r["status"],"ADVISORY")
            self.assertEqual(r["sides"]["X"]["hash"],self.rows[int(reverse)]["hash"])
        self.assertEqual(compare(True,True)["status"],"UNVERIFIED")

    def test_changed_terminals_include_unmoved_peers_and_duplicate_pads(self):
        a,b=self.rows
        def contacts(side):
            def pad(name,layer):return dict(endpoint=name,net="ref",layers=[layer])
            return {"A1.3":[pad("A1.3","F.Cu")],
                    "B1.1":[pad("B1.1#1",side),pad("B1.1#2",side)]}
        delta=opt.impact(dict(a,pin_contacts=contacts("F.Cu")),dict(b,pin_contacts=contacts("B.Cu")))
        ref=delta["affected"]["ref"]
        self.assertEqual(ref["common_before"],["F.Cu"])
        self.assertEqual(ref["common_after"],[])
        self.assertEqual({p["pin"] for p in ref["after"]},{"A1.3","B1.1#1","B1.1#2"})

    def test_changed_shared_copper_and_unknown_paths_need_explicit_response(self):
        item=dict(forward=[],returns=[],moved=[],unknown=None,open_or_missing=[],changed_nets=[])
        paths=dict(same=item,shared=dict(item,returns=[dict(net="g")]),gap=dict(item,unknown="load"))
        diff=dict(changed_nets=["g"],paths=[])
        facts=dict(tradeoffs=dict(paths=paths,revisit=[]),path_differences={"old":diff})
        self.assertEqual(opt.review_paths(facts),["gap","shared"])
        diff["changed_nets"]=[]
        facts["impact"]={"affected":{"g":{}}}
        self.assertEqual(opt.review_paths(facts),["gap","shared"])
        diff["changed_nets"]=None
        self.assertEqual(set(opt.review_paths(facts)),set(paths))

    def exercise(self,cross,invalid=False,branch=False,fusion=False):
        root=self.root
        pool=ThreadPoolExecutor(1)
        self.addCleanup(pool.shutdown)
        w=SimpleNamespace(work=root,out=root,info=self.info,shared=root/"shared",pool=pool,answers=pool,
                   sample=lambda:None,circuit={"parts":{}},roles={},used=0,model="fake",deadline=time.time()+90,
                   prev={},request=lambda h:None)
        w.shared.mkdir()
        w.sample=lambda:w.prev.update({project.PCB:sha(root/project.PCB)})
        loop=flow.DesignLoop(w)
        if not cross:self.intent["plan"]["modules"]={"one":["A1","B1"]}
        loop.intent=self.intent
        loop.phase="route"
        def install(row):
            (root/project.PCB).write_bytes((root/"versions"/row["version"]/project.PCB).read_bytes())
            w.prev[project.PCB]=sha(root/project.PCB)
        def readback(out,ver,plan,before=None):
            row=next(r for r in self.rows if r["version"]==ver)
            return row,dict(version=ver,hash=row["hash"],intent="intent",paths={},native={"hard_native":row["hard_native"]})
        a,b=self.rows
        if invalid:b["hard_native"]=1
        with patch.object(flow.intent,"inspect_board",readback),patch.object(flow.intent,"read_intent",return_value=self.intent), \
             patch.object(peer,"compare_boards",return_value=dict(status="ADVISORY")) as compare:
            install(a)
            if branch:
                w.services={"incremental":"joint"}
                tools=patch("layoutcraft.review_native_tools.checkpoint",side_effect=[
                    dict(report="x",repair=dict(candidate="x",sha256=b["hash"])),
                    dict(report="y"),dict(report="z")])
                calls=tools.start()
                self.addCleanup(tools.stop)
            prompt=loop.next('@conflict {"refs":["A1","B1"],"issue":"reference disturbed"}' if cross else "ready")
            if branch:
                self.assertEqual(loop.phase,"branch_review")
                self.assertEqual(loop.current(),a["hash"])
                prompt=loop.next("retain the original")
                self.assertEqual(loop.log[-1]["branch_action"],"retained")
                self.assertFalse(calls.call_args.args[-1])
            self.assertEqual(loop.phase,"redesign")
            self.assertIn("实际",prompt)
            self.assertEqual(loop.branch["affected"],["a","b"] if cross else [])
            if cross:self.assertIn("reference disturbed",prompt)
            install(b)
            loop.next("ready")
            self.assertTrue(compare.called)
            self.assertEqual(loop.phase,"judge")
            vote=dict(why="physical evidence",alternative="candidate",cost="unknown thermal",
                      reopen="load",issues={},paths={"supply":"checked"})
            if invalid:
                self.assertTrue(loop.pairs[-1]["diagnostic_only"])
                loop.next(json.dumps(dict(vote,decision="keep")))
                self.assertEqual(loop.phase,"judge")
            if fusion:
                self.intent["paths"]["supply"].update(legs=[],returns=[])
                w.circuit["parts"]["B1"]={}
                self.intent["plan"]["parts"]={"B1":"driver"}
                with patch.object(opt,"inspect_board",readback):
                    loop.next(json.dumps(dict(decision="try",base="V001",kind="layout",
                        sources={"B1":"V002"},focus=["B1"],alternative="change local return")))
                    self.assertEqual(loop.phase,"trial")
                    self.assertEqual(loop.current(),a["hash"])
                    folder=root/"versions"/"V003"
                    folder.mkdir()
                    (folder/project.PCB).write_text("(trial)")
                    save(folder/"capture.json",dict(filename=project.PCB))
                    h=sha(folder/project.PCB)
                    self.info["versions"]["V003"]=h
                    c=dict(a,version="V003",hash=h,copper=h,poses=dict(a["poses"],B1=[4,0,0,"F.Cu"]))
                    self.rows.append(c)
                    install(c)
                    loop.next("checked")
                    self.assertEqual(set(loop.candidates),{"V001","V002","V003"})
                    self.assertEqual(loop.review["inheritance"]["B1"]["actual_poses"]["B1"],c["poses"]["B1"])
            loop.next(json.dumps(dict(vote,decision="restore",version="V001")))
            self.assertEqual(loop.phase,"closed")
            self.assertEqual(loop.info["selection"]["restored"],"V001")
            self.assertEqual(loop.current(),a["hash"])

    def test_full_fusion_from_older_base(self):self.exercise(True,fusion=True)
    def test_single(self):self.exercise(False)
    def test_multiple(self):self.exercise(True,True)
    def test_reject_patch_and_replan(self):self.exercise(True,branch=True)

    def test_open_pairs(self):
        row=dict(self.rows[0],open_links=[dict(refs=["A1","B1"],detail="open")])
        self.assertEqual(opt.feedback(self.intent,row,{},"")["affected"],["a","b"])
