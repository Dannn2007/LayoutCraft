"""No live models. Exercise the real client, host dispatch, and evidence boundaries."""
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from layoutcraft import review_native as rn, review_native_project as project
from layoutcraft import review_native_peer as peer, review_native_measure as meter
from layoutcraft.project import digest, save, sha

SCH, PCB = project.SCH, project.PCB

class ProjectTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.src = self.root / "source.kicad_sch"
        self.src.write_text('(kicad_sch (title_block (comment 1 "PRIVATE") (title "F1")))')
        self.work, self.out = self.dirs("a")
        self.info,_ = project.prepare(self.src,self.out,self.work,[],"only user facts",None,None,True)
        for path in (self.work, self.out):
            shutil.copyfile(self.src,path/SCH)
        self.board = self.work / PCB
        self.board.write_text('(kicad_pcb (segment))')

    def dirs(self, name):
        work = self.root / name / "work"
        out = self.root / name / "out"
        work.mkdir(parents=True)
        out.mkdir()
        return work,out

    def archive(self):
        self.info["versions"] = {"V001":sha(self.board)}
        ver = self.out / "versions/V001"
        ver.mkdir(parents=True)
        for d in (self.out,ver):
            shutil.copyfile(self.board,d/PCB)
        (self.work/project.NOTES).write_text("A-PRIVATE")
        self.info["reviews"]["old"] = {"score":42}
        save(ver/"measured.json",dict(hash=sha(self.board),hard_native=0,parity_checked=True))
        self.assertEqual(project.finish(self.info,self.work,self.out,self.board.read_bytes(),True,True),"NATIVE_NO_ERRORS")
        self.assertEqual(self.info["engineering"],"UNVERIFIED")
        save(self.out/"end.json",dict(project_digest=digest(self.info)))

    def test_explicit_lineage_and_recheck(self):
        self.archive()
        work,out = self.dirs("b")
        state,_ = project.prepare(self.src,out,work,[],None,self.out,"V001",True)
        self.assertEqual(state['id'],self.info['id'])
        self.assertEqual((work/PCB).read_bytes(),self.board.read_bytes())
        self.assertEqual((work/project.NOTES).read_text(),"A-PRIVATE")
        self.assertEqual(state["facts"]["objective"],"only user facts")
        self.assertIn("old",state["reviews"])
        self.src.write_text("(kicad_sch (new_sheet_data))")
        work,out = self.dirs("c")
        state,_ = project.prepare(self.src,out,work,[],"changed",self.out,None,True)
        self.assertEqual(set(state["recheck"]),{"schematic","objective"})
        self.assertEqual(state["reviews"],{})
        self.assertNotIn("only user facts",project.brief(state,None))
        self.assertNotEqual(project.state_key(state,"same"),project.state_key(self.info,"same"))

    def test_same_schematic_no_inference(self):
        self.archive()
        work,out = self.dirs("other")
        state,_ = project.prepare(self.src,out,work,[],None,None,None,True)
        self.assertNotEqual(state['id'],self.info['id'])
        self.assertFalse(list(work.iterdir()))
        self.assertEqual(state['reviews'],{})
        other = self.root / "other.kicad_sch"
        shutil.copyfile(self.src,other)
        with self.assertRaises(ValueError):
            project.prepare(other,out,work,[],None,self.out,None,True)

    def test_tampering_and_mismatched_file_fail_closed(self):
        self.archive()
        (self.out/"versions/V001"/PCB).write_text("(stale)")
        work,out = self.dirs("b")
        with self.assertRaises(ValueError):
            project.prepare(self.src,out,work,[],None,self.out,"V001",True)
        self.assertEqual(project.finish(self.info,self.work,self.out,b"x",True,True),"UNVERIFIED")
        (self.out/PCB).write_text("(other)")
        self.assertEqual(project.finish(self.info,self.work,self.out,b"x",True,True),"UNVERIFIED")

    def test_hierarchy_missing_or_changed(self):
        self.src.write_text('(kicad_sch (sheet (property "Sheetfile" "child.kicad_sch")))')
        with self.assertRaises(ValueError):project.source_facts(self.src,[])
        child=self.root/"child.kicad_sch"
        child.write_text("(kicad_sch)")
        facts=project.source_facts(self.src,[])
        self.assertIn(child.name,facts["sheets"])
        child.write_text("(changed)")
        with self.assertRaises(ValueError):project.stage(self.src,self.out/SCH,facts)

    def test_isolation_and_fresh_host(self):
        (self.work/project.NOTES).write_text("PRIVATE")
        (self.work/"blind.json").write_text("PRIVATE")
        (self.work/"geometry.jsonl").write_text('{"layers":["F.Cu"]}\n')
        (self.work/"surfaces.jsonl").write_text("[]")
        self.info.update(notes="PRIVATE",reviews={"previous":"PRIVATE"})
        with patch.object(peer,"views",return_value={}):
            ctx,files=peer.packet(self.work,self.info,sha(self.board))
        self.assertEqual(set(files),{SCH,PCB,"geometry.jsonl","surfaces.jsonl"})
        self.assertNotIn("PRIVATE",repr([files,ctx]))
        self.assertEqual(ctx["objective"],"only user facts")
        env={}
        here,args=peer.readonly(self.root,["claude","--tools","","--output-format","json","-p"],files,env)
        self.assertEqual(args[args.index("--tools")+1],"Read")
        self.assertNotEqual(str(here),env["HOME"])
        self.assertIn("deny file-write*",args[2])
        self.assertEqual(set(x.name for x in here.iterdir()),set(files))

    def test_receipt_requires_successful_reads(self):
        events=[dict(type="system",subtype="init",model="m",tools=["Read"])]
        for idx,name in enumerate([SCH,PCB]):
            events.append(dict(type="assistant",message=dict(content=[
                dict(type="tool_use",id=idx,name="Read",input={"file_path":str(self.work/name)})])))
            events.append(dict(type="user",message=dict(content=[
                dict(type="tool_result",content="read",tool_use_id=idx)])))
        events.append(dict(type="result",result="{}"))
        def read():
            return peer.receipt("\n".join(map(json.dumps,events)),self.work,{SCH:b"",PCB:b""},"m")
        self.assertEqual(read()["opened"],sorted([SCH,PCB]))
        events[-2]["message"]["content"][0]["is_error"]=True
        with self.assertRaises(ValueError):read()
        events[0]["tools"].append("Write")
        with self.assertRaises(ValueError):read()

    def test_empty_advice_unavailable_and_malformed_are_distinct(self):
        def review():
            return peer.review(self.work,self.info,sha(self.board),"fake",time.time()+30)
        with patch.object(peer,"packet",return_value=({},{})),patch("layoutcraft.review_blind.independent_call") as call:
            call.return_value=({"coverage":"partial","findings":[]},[SCH,PCB])
            self.assertEqual(review()["status"],"NO_FINDINGS")
            call.return_value=({"coverage":"all","findings":[{"approve":True}]},[])
            self.assertEqual(review()["status"],"UNVERIFIED")
            call.side_effect=TimeoutError()
            self.assertEqual(review()["error"],"TimeoutError")

    def test_changed_layout_and_copper(self):
        x=dict(poses={"C":[1,1,0,"F.Cu"],"J":[5,5,0,"F.Cu"]},pads=[],hard_native=0,
               copper="x",outline="x",version="V001")
        y=dict(x,copper="y")
        self.assertFalse(meter.physical_changes(x,y)["arrangement"])
        self.assertTrue(meter.physical_changes(x,y)["copper"])
        y["poses"]={"C":[2,2,0,"F.Cu"],"J":[6,6,0,"F.Cu"]}
        self.assertFalse(meter.physical_changes(x,y)["arrangement"])
        y["poses"]["J"][2]=90
        self.assertTrue(meter.physical_changes(x,y)["arrangement"])

    def test_draft_reply_after_board_change_is_not_current(self):
        old=sha(self.board)
        now=time.time()
        with patch.object(rn,"knowledge",return_value={}):
            observer=rn.Observer(self.work,self.out,"project",{},"fake",now,now+30,self.info)
        def reply(folder,*args):
            self.board.write_text("(different)")
            (folder/"F.Cu.png").write_bytes(b"view")
            return dict(status="NO_FINDINGS",hash=old)
        with patch.object(rn,"analyze",return_value=dict(hash=old,poses={},hard_native=1)), \
             patch.object(peer,"review",side_effect=reply):
            observer.sample()
            observer.pool.submit(lambda:None).result(3)
            observer.request(old)
            self.assertTrue((observer.shared/"V001-F.Cu.png").exists())
            self.assertFalse((observer.shared/(sha(self.board)+".peer")).exists())
            self.assertNotIn(project.state_key(self.info,sha(self.board)),self.info["reviews"])
            observer.close()

    def test_readonly_process_sends_fresh_facts_not_history(self):
        from layoutcraft import review_blind as blind
        from types import SimpleNamespace
        policy=SimpleNamespace(manifest={"phase6":{"host":"claude","model":"m"}},remaining=lambda:60)
        roots=[]
        def fake(args,**kwargs):
            folder=kwargs["cwd"]
            roots.append(folder)
            self.assertNotIn("PRIVATE",kwargs["input"])
            self.assertEqual(set(x.name for x in folder.iterdir()),{SCH,PCB})
            self.assertNotEqual(kwargs["env"]["HOME"],str(folder))
            self.assertIn("--no-session-persistence",args)
            self.assertIn("--bare",args)
            events=[dict(type="system",subtype="init",model="m",tools=["Read"])]
            for i,f in enumerate([SCH,PCB]):
                events.append(dict(type="assistant",message={"content":[dict(type="tool_use",id=i,name="Read",input={"file_path":str(folder/f)})]}))
                events.append(dict(type="user",message={"content":[dict(type="tool_result",tool_use_id=i,content="ok")]}))
            events.append(dict(type="result",result='{"findings":[]}'))
            return SimpleNamespace(returncode=0,stdout="\n".join(map(json.dumps,events)))
        with patch("layoutcraft.review_run.provider",return_value=("mock","m","dummy")),patch("subprocess.run",side_effect=fake):
            for i in range(2):
                result,opened=blind.independent_call(policy,dict(objective="current"),files={SCH:b"facts",PCB:b"board"})
                self.assertEqual(opened,sorted([SCH,PCB]))
        self.assertNotEqual(*roots)

    def test_entry_and_client_on_draft_reuse_and_rework(self):
        # Substitute the host only. The observer, client subprocess and archives run end to end.
        real = subprocess.Popen
        real_check = subprocess.check_output
        out = self.root/"project"
        host = self.root/"host"
        host.mkdir()
        def launch(args,*extra,**kwargs):
            if "--system-prompt" not in args:
                return real(args,*extra,**kwargs)
            self.assertNotIn("--max-turns",args)
            self.assertNotIn("12 次",args[-1])
            self.assertNotIn("96 次",args[-1])
            work=kwargs['cwd']
            for n,flag in enumerate(["--review","--review","--again","--review"]):
                board=work/PCB
                board.write_text("(draft)" if n<3 else "(after)")
                result=real_check([sys.executable,kwargs["env"]["PCB_REVIEW"],flag],cwd=work,
                                  timeout=8,text=True)
                self.assertIn("ADVISORY",result)
                self.assertIn(sha(board),result)
                self.assertIn("proposal"+str([1,1,2,3][n]),result)
            (work/project.NOTES).write_text("reviewed; unresolved")
            return real([sys.executable,"-c",'print(\'{"type":"result","is_error":false}\')'],**kwargs)
        def analyze(folder,*,evidence):
            h=sha(folder/PCB)
            return dict(hash=h,hard_native=int((folder/PCB).read_text()=="(draft)"),parity_checked=True,
                        poses={"C":[0,0,0,"F.Cu"],"J":[1,1,0,"F.Cu"]},copper=h,outline="x",pads=[])
        def review(folder,info,h,model,deadline):
            return dict(hash=h,status="ADVISORY",key=project.state_key(info,h),findings=["proposal"+str(mock.call_count)])
        with patch("layoutcraft.review_run.provider",return_value=("unused","offline","dummy-secret")), \
             patch.object(rn.tempfile,"mkdtemp",return_value=str(host)), \
             patch.object(rn,"knowledge",return_value={}),patch.object(rn,"analyze",side_effect=analyze), \
             patch.object(peer,"review",side_effect=review) as mock, \
             patch("subprocess.check_output",return_value="offline"),patch("subprocess.Popen",side_effect=launch), \
             patch("sys.stdout",new_callable=io.StringIO):
            # This host terminates in 'understand' without a bound intent or a selected version.
            self.assertEqual(rn.main([str(self.src),str(out),"--objective","current","--review"]),2)
        info=project.read(out/"project.json")
        self.assertEqual(info["decisions"]["state"],"EVIDENCE_GAP")
        self.assertIn("NO_BOUND_CHOICE",info["flow_gaps"])
        self.assertEqual(mock.call_count,3)
        self.assertEqual(len(info["reviews"]),2)
        self.assertEqual(info["native"],"NATIVE_NO_ERRORS")
        self.assertIn("unresolved",info["notes"])
        self.assertEqual(info["selected"],"V002")
        self.assertEqual(project.read(out/"end.json")['project_digest'],digest(info))
