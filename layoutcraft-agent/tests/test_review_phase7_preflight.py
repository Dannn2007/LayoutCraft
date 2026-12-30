"""Pre-placement review is advisory. No old PCB, applicant narrative, or relaxation."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from layoutcraft import review_intent as intent, review_preflight as pre
from layoutcraft import review_mcp, review_blind as blind, review_circuit as circuit
from layoutcraft.review_session import load,save
from layoutcraft.project import digest
from .test_review_phase6 import netlist, MODULES, REL, FINDING


class PrePlacement(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        ev=root/"evidence"
        ev.mkdir()
        def event(name,item):
            with (ev/"events.jsonl").open("a")as f:
                f.write(json.dumps(dict(action=name,record=item))+"\n")
        self.w=SimpleNamespace(root=root,jobs=root/"jobs",source=netlist(),event=event,
            manifest=dict(source="hash",engineering=True,phase6=dict(version=5,model="exam",host="claude")))
        for k,r in self.w.source["items"].items():r.update(functions={},value=k,fp="f")
        self.opts=dict(function="designer private argument",mechanical="placement preference",electrical="private circuit rationale",
            assumptions="private",citations=[dict(ref="A",read_id="doc",page=2,finding="designer finding",implication="private rationale")],
            checks=[dict(id="s",metric="path_mm",a="A.1",b="B.1",limit=10,op="<=",why="designer margin"),
                    dict(id="w",metric="width_mm",net="R",limit=.2,op=">=",why="designer minimum")],
            modules=deepcopy(MODULES),relations=[deepcopy(REL)])
        folder=pre.docs.folder(self.w)
        folder.mkdir(exist_ok=True)
        save(folder/"doc.json",dict(excerpts=[dict(page=2,text="source text"),dict(page=1,text="unrelated")]))
        auth=patch.object(pre.docs,"verify_read")
        auth.start()
        self.addCleanup(auth.stop)
        rev=patch.object(blind,"independent_call",return_value={"findings":[dict(FINDING)]})
        self.review=rev.start()
        self.addCleanup(rev.stop)

    def submit(self):return intent.brief(self.w,**deepcopy(self.opts))

    def test_packet_is_restricted(self):
        self.submit()
        (w,facts)=self.review.call_args.args
        self.assertIs(w,self.w)
        self.assertEqual(self.review.call_args.kwargs["system"],pre.SYSTEM)
        self.assertNotEqual(pre.SYSTEM,blind.SYSTEM)
        self.assertEqual(set(facts),{"parts","datasheets","checks","paths","units"})
        self.assertNotIn("designer",json.dumps(facts))
        self.assertNotIn("unrelated",json.dumps(facts))
        self.assertIn("source text",json.dumps(facts))
        self.assertEqual(facts['checks'][0]['limit'],10)
        self.assertEqual(facts['paths'][0]['links'],REL['links'])

    def test_review_once_and_before_first_layout(self):
        original=self.submit()
        self.assertEqual(self.submit(),original)
        self.assertEqual(self.review.call_count,1)
        self.assertFalse(intent.brief_path(self.w).exists())
        with self.assertRaisesRegex(ValueError,'confirm_design'):
            intent.before(self.w,'place',{})
        self.opts['checks'][0]['limit']=11
        with self.assertRaisesRegex(ValueError,'already reviewed'):self.submit()
        self.assertEqual(self.review.call_count,1)
        pre.confirm(self.w,"scope checked")
        intent.before(self.w,"place",{})
        with self.assertRaises(ValueError):pre.confirm(self.w,"again")

    def test_renegotiate_only_toward_more_demanding_targets(self):
        self.submit()
        for values in ({"s":11},{"w":.19},{"unknown":1},{"w":True},{"w":float("nan")},{"s":-2}):
            with self.assertRaises(ValueError):pre.confirm(self.w,"incorrect",tighten=values)
        self.assertFalse(intent.brief_path(self.w).exists())
        b=pre.confirm(self.w,"shorten sensor and protect return",tighten={"s":5,"w":.4},
                      add_checks=[dict(id="sensor",metric="path_mm",a="A.1",b="D.1",op="<=",limit=8,why="input")],
                      add_relations=[dict(REL,id="surface",links=[["D.1","B.1"]])])
        self.assertEqual(b['goals'],3)
        data=intent.frozen(self.w)
        self.assertEqual([q['limit'] for q in data['checks']],[5,.4,8])
        self.assertIn("surface",data['circuit']['relations'])
        self.assertEqual(load(pre._path(self.w))['draft']['checks'][0]['limit'],10)

    def test_invalid_addition_never_seals(self):
        self.submit()
        for bad in [dict(add_checks=self.opts['checks']),dict(add_relations=[REL]),
                    dict(add_relations=[dict(REL,id="u",links=[["A.1","B.2"]])])]:
            with self.assertRaises(ValueError):pre.confirm(self.w,"reason",**bad)
        self.assertFalse(intent.brief_path(self.w).exists())
        with self.assertRaises(ValueError):pre.confirm(self.w," ")

    def test_timeout_not_silent_and_holds_release(self):
        self.review.side_effect=TimeoutError("timeout")
        self.assertEqual(self.submit()['status'],'UNVERIFIED')
        pre.confirm(self.w,'no review')
        data=intent.frozen(self.w)
        self.assertTrue(data['pre_layout']['unverified'])
        with patch.object(blind,"_scope",return_value=({'circuit':{}},dict(required={},proof="seal"))):
            selected=blind.disposition(self.w,12,{})
            self.assertTrue(selected['hold'])
            self.assertEqual(selected['pre_layout'],data['pre_layout'])

    def test_wrong_ref_not_a_finding(self):
        self.review.return_value={"findings":[dict(FINDING,ref="ghost")]}
        self.assertEqual(self.submit()["status"],"UNVERIFIED")

    def test_open_question_survives_review(self):
        self.submit()
        pre.confirm(self.w,"uncertain",unverified=True)
        self.assertTrue(intent.frozen(self.w)["pre_layout"]["unverified"])

    def test_integrity_of_review_and_references(self):
        self.submit()
        self.w.source["items"]["A"]["value"]="wrong"
        with self.assertRaisesRegex(ValueError,"inputs changed"):pre.confirm(self.w,"changed")
        self.w.source["items"]["A"]["value"]="A"
        pre.confirm(self.w,"ok")
        f=pre._path(self.w)
        item=load(f)
        item["findings"]=[]
        save(f,item)
        with self.assertRaisesRegex(ValueError,"Changed prospective"):intent.frozen(self.w)

    def test_segmented_load_and_two_terminal_sense_are_questions_not_limits(self):
        issues=pre._advisories({"circuit":{"relations":{"r":dict(
            links=[["A.1","B.1"],["B.1","D.1"]],sense=["B.1","A.1"])}}})
        self.assertEqual(len(issues),2)
        self.assertEqual(issues[-1]['ends'],['A.1','D.1'])
        self.assertTrue(all("limit" not in v for v in issues))

    def test_reply_retry_has_one_deadline(self):
        self.review.side_effect=[blind.InvalidReply("syntax"),{"findings":[dict(FINDING)]}]
        v=self.submit()
        self.assertEqual(v['review_attempts'],['INVALID_JSON','REVIEWED'])
        self.assertEqual(v['status'],'REVIEWED')
        self.assertEqual(self.review.call_count,2)
        first,last=self.review.call_args_list
        self.assertLessEqual(last.kwargs['time_limit'],first.kwargs['time_limit'])
        self.assertLessEqual(first.kwargs['time_limit'],42)
        self.assertEqual(first.args[1],last.args[1])
        self.assertNotIn("designer",last.kwargs['system'])
        self.assertEqual(self.submit(),v)
        self.assertEqual(self.review.call_count,2)

    def test_failed_retry_and_malformed_reference_are_unverified(self):
        self.review.side_effect=[dict(findings=[dict(FINDING,ref=['A','B'])]),dict(findings=[dict(FINDING,ref="ghost")])]
        v=self.submit()
        self.assertEqual(v['review_attempts'],['UNKNOWN_REFERENCE','UNKNOWN_REFERENCE'])
        self.assertEqual(v['status'],'UNVERIFIED')
        self.assertEqual(self.review.call_count,2)
        self.assertTrue(pre.confirm(self.w,"manual review remains")['pre_layout']['unverified'])

    def test_no_extra_timeout_or_transport_retries(self):
        self.review.side_effect=TimeoutError()
        v=self.submit()
        self.assertEqual(v['review_attempts'],['TimeoutError'])
        self.assertEqual(v['status'],'UNVERIFIED')
        self.assertEqual(self.review.call_count,1)

    def test_review_timeout_spends_shared_clock(self):
        self.review.return_value={'findings':[dict(FINDING,ref="unrelated")]}
        with patch.object(pre.time,'monotonic',side_effect=[5.,6.,44.,45.]):
            v=self.submit()
        self.assertEqual(v['review_attempts'],['UNKNOWN_REFERENCE'])
        self.assertEqual(v['status'],'UNVERIFIED')
        self.assertEqual(self.review.call_count,1)

    def test_schema_limits(self):
        facts={"parts":{"A":{}}}
        for row,code in [(None,"INVALID_ENVELOPE"),({"findings":[FINDING]*4},"TOO_MANY_FINDINGS"),
                         ({"findings":[{}]},"INVALID_FIELDS"),({"findings":[dict(FINDING,fact="")]},"INVALID_TEXT")]:
            self.assertEqual(pre._classify(row,facts),code)

    def test_prompt_and_protocol_compatibility(self):
        self.assertNotIn("3–6",circuit.design_prompt())
        self.assertIn("anchor",circuit.design_prompt())
        for v in [3,4,5]:
            self.w.manifest["phase6"]["version"]=v
            tools=asyncio.run(review_mcp.build(self.w).list_tools())
            self.assertEqual("confirm_design" in [t.name for t in tools],v>=5)
            self.assertEqual("anchor" in [t.name for t in tools],v>=4)
        self.w.manifest["phase6"]["version"]=4
        self.assertIn('frozen',self.submit())
        self.review.assert_not_called()
        self.assertNotIn("pre_layout",intent.frozen(self.w))
