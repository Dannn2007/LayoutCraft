import asyncio
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from layoutcraft.review_session import Workspace,save,load
from layoutcraft import review_run,review_mcp,review_research as lib,review_intent as intent

class TestProspective(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        f=self.root/'x.kicad_sch'
        f.write_text('synthetic')
        d=dict(items={k:dict(value='PART30',pins={'1':'N'},bbox=[-1,-1,1,1],
                  pads=[dict(pin='1',x=0,y=0,bbox=[-1,-1,1,1])]) for k in ('X','Y')},nets={'N':[['X','1'],['Y','1']]})
        with patch('layoutcraft.review_session.import_design',return_value=d):
            self.w=Workspace.create(self.root/'case',f,60)
        self.w.manifest["engineering"]=True
        self.p=dict(poses=dict(X=[5000000,5000000,0],Y=[8000000,9000000,0]),size=[10**7,10**7])
        self.goals=[dict(id='A',metric='pad_mm',a='X.1',b='Y.1',op='<=',limit=4,why='prediction'),
                    dict(id='B',metric='vias',net='N',op='<=',limit=1,why='prediction')]
    def read(self):
        import pymupdf as pdf
        with pdf.open() as doc:
            doc.new_page().insert_text((70,70),'PART30 Demo Page')
            doc.new_page().insert_text((70,70),'Example note')
            with patch.object(lib,'fetch',return_value=doc.tobytes()):
                r=lib.research(self.w,'X','ti','PART30',['example'])
        return dict(ref='X',read_id=r['read_id'],page=2,finding='Text',implication='Prediction')
    def seal(self):
        q=self.read()
        return intent.brief(self.w,'function','mechanics','electrical','unknown',[q],self.goals)
    def test_forbid_unsafe_research(self):
        for url in ['https://www.ti.com@localhost/a.pdf','http://www.ti.com/doc.pdf','https://github.com/repo/X.pdf','https://www.ti.com/../x.pdf','https://www.ti.com/doc.pdf?x=1','file:///tmp/x.pdf']:
            self.assertFalse(lib.allowed(url))
        with self.assertRaises(ValueError):lib.link({},'ti','/external')
    def test_cite_only_read_pages(self):
        q=self.read()
        lib.verify_read(self.w,q['read_id'],2,'X',True)
        for pg,ref in [(3,'X'),(2,'Y')]:
            with self.assertRaises(ValueError):lib.verify_read(self.w,q['read_id'],pg,ref)
        next(lib.folder(self.w).glob('*.pdf')).write_bytes(b'altered')
        with self.assertRaises(ValueError):lib.verify_read(self.w,q['read_id'],2,'X')
    def test_compact_profile(self):
        self.assertEqual(intent.task(30),intent.TASK+" 预算 30 秒。")
        self.assertIn("能用两层就不要用四层",intent.task(30,True))
        with self.assertRaises(ValueError):review_run.run(None,None,30,compact=True)
        with self.assertRaises(ValueError):review_run.run(None,None,30,engineering=True,compact=True,objective="prior")
    def test_no_hints(self):
        for kw in [dict(objective="hidden prior answer"),dict(checkpoint=1),dict(strict_continuation="old")]:
            with self.assertRaises(ValueError):review_run.run(None,None,60,engineering=True,**kw)
    def test_immutable(self):
        with self.assertRaises(ValueError):intent.before(self.w,'place',{})
        self.seal()
        with self.assertRaises(ValueError):self.seal()
        f=intent.brief_path(self.w)
        save(f,dict(load(f),electrical='changed'))
        with self.assertRaises(ValueError):intent.frozen(self.w)
    def test_not_measured_is_not_good(self):
        self.seal()
        with patch.object(self.w,'state',return_value=(None,dict(status="READY",layout=1),self.w.source,self.p)):
            with self.assertRaises(ValueError):intent.before(self.w,'route',{'layout':1})
            x=intent.assess(self.w,1)
            self.assertEqual([a['outcome'] for a in x['checks']],['MISSED','UNKNOWN'])
            self.assertEqual(x['checks'][0]['value'],5)
            intent.before(self.w,'route',{'layout':1})
            with self.assertRaises(ValueError):intent.before(self.w,'deliver',dict(job=1))
    def test_invalid_checks(self):
        for args in [dict(a='Y.8'),dict(limit=float('nan')),dict(limit=-1),dict(op='=='),dict(metric='privileged')]:
            with self.assertRaises(ValueError):intent.validate(self.w.source,[dict(self.goals[0],**args)])
    def test_tools(self):
        for enabled in (False,True):
            m=review_mcp.build(SimpleNamespace(manifest={'engineering':enabled}))
            self.assertEqual({x.name for x in asyncio.run(m.list_tools())},set(review_run.TOOLS+(intent.EXTRA if enabled else ())))
    def test_full_review_required(self):
        self.seal()
        with patch.object(intent,'assessed',return_value=dict(status='PASS',readback=True)):
            with self.assertRaises(ValueError):intent.before(self.w,'deliver',dict(job=3))
            self.w.event("review_result",dict(recorded=4))
            with self.assertRaises(ValueError):intent.before(self.w,'deliver',dict(job=3))
            self.w.event("review_result",dict(recorded=3))
            intent.before(self.w,'deliver',dict(job=3))
