import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from layoutcraft import review_blind as blind, review_circuit as circuit, review_intent as intent
from layoutcraft import review_mcp, review_run
from layoutcraft.review_session import Workspace, load, save
from layoutcraft.review_branch import batch


def netlist():
    source=dict(items={},nets={})
    for ref,nets in {"A":["S","R"],"B":["S","R"],"D":["S","X"],"E":["X"]}.items():
        pins={str(i+1):n for i,n in enumerate(nets)}
        source["items"][ref]=dict(pins=pins,pads=[dict(pin=i) for i in pins])
        for i,n in pins.items():
            source["nets"].setdefault(n,[]).append([ref,i])
    return source


MODULES=[dict(id="drive",refs=["A","D"],function="supply"),
         dict(id="load",refs=["B","D","E"],function="sense")]
REL=dict(id="loop",priority="P0",role="transient",failure="voltage droop",
         verify="load step",basis="schematic",links=[["A.1","B.1"],["A.2","B.2"]])
PLAN=dict(goal="compact",side_effect="return risk",rollback="recover parent",expect={"loop":"down"})
FINDING=dict(ref="A",fact="observable",risk="noise",verify="load step")


class Contract(unittest.TestCase):
    def graph(self,mods=MODULES,rels=None,reads=()):
        return circuit.graph(netlist(),mods,[REL] if rels is None else rels,reads)

    def test_overlaps_and_cross_module(self):
        graph=self.graph()
        self.assertEqual(graph["cross_module"]["S"],["drive","load"])
        self.assertEqual(graph["relations"]["loop"]["modules"],["drive","load"])

    def test_membership(self):
        for mods in [[], MODULES[:1], MODULES+[MODULES[0]], [dict(MODULES[0],refs=["A","Z"]),MODULES[1]]]:
            with self.subTest(mods=mods), self.assertRaises(ValueError):
                self.graph(mods)

    def test_roles_and_evidence(self):
        for edit in [dict(links=[]),dict(links=[["A.1","B.2"]]),dict(links=[["A.1","B.7"]]),
                     dict(links=[["A.1","B.1"],["B.1","A.1"]]),dict(verify=" "),
                     dict(failure=" "),dict(priority="P3"),dict(priority="P2"),dict(basis="opaque")]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                self.graph(rels=[dict(REL,**edit)])
        with self.assertRaises(ValueError):
            self.graph(rels=[dict(REL,basis="abc")],reads=[dict(ref="D",read_id="abc")])
        self.graph(rels=[dict(REL,basis="abc")],reads=[dict(ref="A",read_id="abc")])

    def test_blind_validation(self):
        facts={"parts":{"A":{}}}
        for value in [None,{}, {"findings":[dict(FINDING,ref="ghost")]},
                      {"findings":[FINDING]*9},{"findings":[dict(FINDING,verify="")]}]:
            with self.assertRaises(ValueError):
                blind.validate(facts,value)
        self.assertEqual(blind.validate(facts,dict(findings=[])),[])

    def test_known_growth_even_with_better_total(self):
        row=dict(links=REL["links"],copper_mm=8,copper_legs=[5,3])
        new=dict(row,copper_mm=7,copper_legs=[3,4])
        diff=circuit.compare_rows({"q":row},{"q":new},"copper_mm")["q"]
        self.assertEqual((diff["trend"],diff["longer_legs"]),("down",[1]))
        unknown=dict(row,copper_mm=None,copper_legs=[None,4])
        self.assertEqual(circuit.compare_rows({"q":row},{"q":unknown},"copper_mm")["q"]["trend"],"unknown")

    def test_tools_isolation(self):
        w=SimpleNamespace(manifest=dict(phase6={"version":1},engineering=True))
        names={x.name for x in asyncio.run(review_mcp.build(w).list_tools())}
        self.assertEqual(names,set(review_run.TOOLS+intent.EXTRA+circuit.TOOLS))
        self.assertNotIn("eda",names)

    def test_credentials_available_before_design(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(Path,"home",return_value=Path(tmp)):
            f=Path(tmp)/".claude"/"settings.json"
            f.parent.mkdir()
            provider=dict(ANTHROPIC_BASE_URL="https://api.deepseek.com/anthropic",ANTHROPIC_MODEL="deepseek-demo")
            save(f,dict(env=provider))
            with self.assertRaisesRegex(ValueError,"isolated reviewer"):
                review_run.provider(isolated_server=True)
            save(f,dict(env=dict(provider,ANTHROPIC_API_KEY="fixture")))
            self.assertEqual(review_run.provider(isolated_server=True)[2],"fixture")

    def test_provider_is_tool_free_and_has_no_prior_context(self):
        w=SimpleNamespace(manifest={"phase6":{"host":"claude","model":"deepseek-demo"}},remaining=lambda:65)
        reply=SimpleNamespace(returncode=0,stdout=json.dumps(dict(type="result",result='{"findings":[]}')))
        with patch.object(review_run,"provider",return_value=("https://example.invalid","deepseek-demo" ,"key")), \
             patch("layoutcraft.review_blind.subprocess.run",return_value=reply) as start:
            self.assertEqual(blind.independent_call(w,dict(parts=["A"])),dict(findings=[]))
        args=start.call_args.args[0]
        kw=start.call_args.kwargs
        self.assertEqual(args[args.index("--tools")+1],"")
        self.assertEqual(kw["env"]["HOME"],kw["cwd"])
        self.assertNotIn("key",args)
        self.assertNotIn("--resume",args)
        self.assertEqual(json.loads(kw["input"]),{"parts":["A"]})
        self.assertIn("--no-session-persistence",args)
        self.assertEqual(json.loads(args[args.index("--mcp-config")+1]),{"mcpServers":{}})
        w.manifest["offline_only"]=True
        with self.assertRaises(ValueError):
            blind.independent_call(w,{})


class Branches(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)
        source=path/"test.kicad_sch"
        source.write_text("example")
        with patch("layoutcraft.review_session.import_design",return_value=netlist()):
            self.w=Workspace.create(path/"fixture",source,100)
        self.w.manifest.update(phase6={"model":"offline"},engineering=True)
        with patch("layoutcraft.review_research.verify_read"):
            intent.brief(self.w,"use","mech","elec","assumptions",
                         [dict(ref="A",read_id="read",page=1,finding="fact",implication="evidence")],
                         [dict(id="a",metric="pad_mm",a="A.1",b="B.1",limit=8,op="<=",why="goal")],
                         modules=MODULES,relations=[REL])

    def add(self,kind="place",parent=0,status="READY",plan=None):
        j,f=self.w.new(kind,parent,{},forecast=plan)
        return self.w.commit(f,dict(layout=j,status=status))["job"]

    def test_prospective(self):
        self.add()
        for plan in [None,dict(PLAN,expect={"bad":"down"}),dict(PLAN,side_effect=""),dict(PLAN,expect={})]:
            with self.assertRaises(ValueError):
                self.add("place",1,plan=plan)
        self.assertFalse(self.w.folder(2).exists())
        self.add("route",1,"PASS",PLAN)
        events=list(intent.events(self.w))
        self.assertTrue([e for e in events if e["action"]=="forecast_sealed" and e["record"]["job"]==2])
        path=self.w.folder(2)/"request.json"
        data=load(path)
        data["forecast"]["goal"]="post hoc"
        save(path,data)
        with self.assertRaises(ValueError):
            self.w.checked(2)

    def test_predicted_probe_is_real_and_parent_bound(self):
        self.add()
        loop=dict(device="A",pin="1",returns=["2"],capacitors=[["B","1","2"]])
        d={"power":{"loops":[loop]}}
        key="@"+next(iter(circuit.opportunities(d)))
        plan=dict(PLAN,expect={key:"down"})
        with patch.object(self.w,"state",return_value=(None,None,d,None)):
            self.assertEqual(circuit.forecast(self.w,"place",1,plan),plan)
            with self.assertRaises(ValueError):
                circuit.forecast(self.w,"place",1,dict(PLAN,expect={"@probe-fiction":"down"}))
        with patch.object(self.w,"state",return_value=(None,None,{},None)), self.assertRaises(ValueError):
            circuit.forecast(self.w,"place",1,plan)

    def test_forecast_edit_before_seal(self):
        self.add()
        j,f=self.w.new("place",1,{},forecast=PLAN)
        req=load(f/"request.json")
        req["forecast"]["expect"]["loop"]="flat"
        save(f/"request.json",req)
        self.w.commit(f,dict(layout=j,status="READY"))
        with self.assertRaisesRegex(ValueError,"pre-action forecast"):
            self.w.checked(j)

    def test_origin_cannot_be_hidden_by_other_branch(self):
        self.add()
        self.add("route",1,"PASS",PLAN)
        self.add("place",1,"READY",PLAN)
        self.add("route",3,"PASS",PLAN)
        f=self.w.folder(2)/"result.json"
        save(f,dict(load(f),status="BLOCKED"))
        with self.assertRaisesRegex(ValueError,"baseline status"):
            circuit.baselines(self.w,4,True)

    def test_branch_uses_ancestor_and_origin(self):
        self.add()
        self.add("route",1,"PASS",PLAN)
        self.add("place",2,"READY",PLAN)
        self.add("route",3,"PASS",PLAN)
        self.add("route",3,"PASS",PLAN)
        self.add("resume",4,"PASS",PLAN)
        self.assertEqual(circuit.baselines(self.w,6,True),[4,2])
        self.assertEqual(circuit.baselines(self.w,3,False),[1])

    def test_batch_requires_individual_forecasts(self):
        w=self.w
        fake=dict(poses={})
        with patch.object(w,"state",return_value=(None,dict(status="PASS"),{},fake)), \
             patch("layoutcraft.review_session.centers",return_value={"A":[0,0,0]}), \
             patch.object(w,"place",side_effect=ValueError("stop here")) as place:
            args=dict(groups=[dict(refs=["A"],pivot="A",dx_mm=1)],expectation="try")
            batch(w,3,[dict(args,forecast=PLAN)])
        self.assertEqual(place.call_args.kwargs["forecast"],PLAN)

    def test_no_downgrade_to_legacy_run(self):
        with patch.object(review_run,"Workspace",return_value=self.w), self.assertRaisesRegex(ValueError,"phase 6"):
            review_run.resume_own_work(self.w,self.w.root,"offline")

    def test_review_pass_then_different_facts(self):
        rec={"job":1,"circuit":{"flags":{"priority:loop":"RECHECK_FUNCTION"}}}
        facts={"parts":{"A":{}}}
        with patch.object(intent,"assessed",return_value=rec), \
             patch.object(blind,"packet",return_value=facts), \
             patch.object(blind,"independent_call",return_value={"findings":[]}):
            blind.blind(self.w,1)
            decision=blind.disposition(self.w,1,{"priority:loop":dict(action="accept",reason="verified")})
            self.w.event("review_result",dict(recorded=1,disposition=decision))
            chosen=blind.verify(self.w,1)
            self.assertTrue(chosen["accept"])
            self.assertFalse(chosen["hold"])
            facts["size_nm"]=[20000000,10000000]
            with self.assertRaisesRegex(ValueError,"evidence changed"):
                blind.verify(self.w,1)

    def test_blind_outage_not_a_pass(self):
        with patch.object(intent,"assessed",return_value={"job":2}), \
             patch.object(blind,"packet",return_value={"parts":{"A":{}}}), \
             patch.object(blind,"independent_call",side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                blind.blind(self.w,2)
            with self.assertRaises(ValueError):
                blind.verify(self.w,2)

    def test_binding_restore_and_unknown(self):
        rec={"job":1,"circuit":{"flags":{"missing":"UNKNOWN"}}}
        with patch.object(intent,"assessed",return_value=rec), \
             patch.object(blind,"packet",return_value={"parts":{"A":{}}}), \
             patch.object(blind,"independent_call",return_value={"findings":[FINDING]}) as ask:
            b=blind.blind(self.w,1)
            self.assertEqual(blind.blind(self.w,1),b)
            self.assertEqual(ask.call_count,1)
            with self.assertRaises(ValueError):
                blind.verify(self.w,2)
            answers={k:dict(action="accept",reason="checked") for k in b["required"]}
            with self.assertRaises(ValueError):
                blind.disposition(self.w,1,answers)
            answers["missing"]["action"]="unverified"
            def record():
                self.w.event("review_result",dict(recorded=1,disposition=blind.disposition(self.w,1,answers)))
            record()
            self.assertTrue(blind.verify(self.w,1)["hold"])
            rec["comparison"]="changed"
            with self.assertRaises(ValueError):
                blind.verify(self.w,1)
            self.assertEqual(blind.blind(self.w,1)["proof"],b["proof"])
            self.assertEqual(ask.call_count,1)
            rec.pop("comparison")
            answers["blind:1"]["action"]="restore"
            record()
            with self.assertRaises(ValueError):
                blind.verify(self.w,1)
            doc=blind._folder(self.w)/(b["proof"]+".json")
            save(doc,{"fake":True})
            with self.assertRaises(ValueError):
                blind.verify(self.w,1)
