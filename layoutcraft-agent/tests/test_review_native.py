"""Offline checks for the native KiCad design boundary."""
import hashlib
import json
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from layoutcraft import review_native as rn
from layoutcraft import review_native_measure as meter

class NativeTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.work=self.root/'work'
        self.out=self.root/'out'
        self.work.mkdir()
        self.out.mkdir()
        (self.out/'input.kicad_sch').write_text('test')
        (self.work/'input.kicad_sch').write_text('test')
        self.board=self.work/'input.kicad_pcb'
        self.env={}

    def start(self,mode):
        t=time.time()
        with patch.object(rn,'knowledge',return_value={}):
            self.observer=rn.Observer(self.work,self.out,mode,self.env,'test',t,t+90)
        self.addCleanup(self.observer.pool.shutdown)
        return self.observer

    def test_same_task(self):
        task=rn.prompt('bare','工况',900)
        self.assertNotIn('PCB_REVIEW',task)
        for mode in ['basic','full']:
            self.assertEqual(rn.prompt(mode,'工况',900),task+'\n'+rn.HELP[mode])
            self.assertNotIn('route(',rn.HELP[mode])

    def test_native_default_and_aliases(self):
        for flags,target in (([],'project'),(['--native','basic'],'basic'),(['--engineering'],'full'),(['--minimal'],'basic'),(['--native','bare'],'bare')):
            with patch.object(rn,'run') as run:
                rn.main(['a.kicad_sch','out',*flags])
                self.assertEqual(run.call_args.args[2],target)

    def test_project_review_is_explicit(self):
        for flags,review,fresh in (([],False,False),(["--no-review"],False,False),
                                   (["--fresh-review"],False,True),(["--review"],True,False)):
            with patch.object(rn,"run") as launch:
                rn.main(["a.kicad_sch","out",*flags])
                self.assertEqual(launch.call_args.kwargs["review"],review)
                self.assertEqual(launch.call_args.kwargs["fresh_review"],fresh)

    def test_python_and_cli_share_the_native_boundary(self):
        from layoutcraft import review_run
        with patch.object(rn,'run') as launch:
            review_run.run('out','src',engineering=True,objective='project goals')
            self.assertEqual(launch.call_args.args[:5],('src','out','full',900,'project goals'))
            review_run.run('out','src')
            self.assertEqual(launch.call_args.args[2:4],('project',None))
            with self.assertRaises(ValueError):review_run.run('out','src',checkpoint=1)

    def test_bare_only_hidden_captures(self):
        with patch.object(rn,'analyze') as analyze:
            w=self.start('bare')
            for text in ['(a)','(a)','(b)','(a)']:
                self.board.write_text(text)
                w.sample()
            w.close()
            self.assertFalse(analyze.called)
            self.assertFalse(w.shared.exists())
            self.assertNotIn('PCB_REVIEW',self.env)
            self.assertEqual(w.count,3)
            self.assertEqual((self.out/'versions/V002/input.kicad_pcb').read_text(),'(b)')

    def test_symlink_is_not_a_board(self):
        self.board.symlink_to(self.work/'input.kicad_sch')
        self.assertEqual(rn.raw(self.board),b'')

    def test_arbitrary_names_are_not_automatic_submissions(self):
        w=self.start('basic')
        other=self.work/'独立候选.kicad_pcb'
        other.write_text('(a)')
        def report():
            return rn.subprocess.check_output([rn.sys.executable,self.env['PCB_REVIEW']],text=True,cwd=self.work)
        with patch.object(rn,'analyze',side_effect=self.read):
            w.sample()
            w.pool.submit(lambda:None).result(5)
            self.assertIn(other.name,report())
            self.assertFalse(self.board.exists())
            (self.work/'another.kicad_pcb').write_text('(b)')
            w.sample()
            w.sample()
            w.close()
            self.assertIn('指定要复核',report())
            self.assertEqual(w.count,2)
            self.assertFalse(self.board.exists())

    @staticmethod
    def read(f):
        return dict(hash=rn.sha(f/'input.kicad_pcb'),hard_native=0,pads=[],poses={},mm_mohm={'x':[1,2]})

    def test_basic_read_only_and_recovery(self):
        w=self.start('basic')
        with patch.object(rn,'analyze',side_effect=self.read),patch.object(rn,'blind') as blind:
            for text in ['(one)','(two)']:
                self.board.write_text(text)
                w.sample()
            w.close()
        self.assertFalse(blind.called)
        self.assertEqual(self.board.read_text(),'(two)')
        self.assertEqual((w.shared/'V001.kicad_pcb').read_text(),'(one)')
        data=json.loads((w.shared/(rn.sha(self.board)+'.json')).read_text())
        self.assertIn('diff',data)
        self.assertNotIn('vs_first',data)

    def test_full_first_comparison_and_single_independent_request(self):
        w=self.start('full')
        with patch.object(rn,'analyze',side_effect=self.read),patch.object(rn,'blind',return_value=[]) as blind:
            for text in ['(a)','(b)','(c)']:
                self.board.write_text(text)
                w.sample()
                w.pool.submit(lambda:None).result(5)
            w.close()
        self.assertEqual(blind.call_count,1)
        self.assertEqual(json.loads((w.shared/'blind.json').read_text())['version'],'V001')
        self.assertIn('vs_first',json.loads((w.shared/(rn.sha(self.board)+'.json')).read_text()))
        self.assertEqual(self.board.read_text(),'(c)')

    def test_unverified_does_not_block_edit(self):
        w=self.start('full')
        self.board.write_text('(board)')
        with patch.object(rn,'analyze',side_effect=ValueError),patch.object(rn,'blind') as b:
            w.sample()
            w.close()
        self.assertFalse(b.called)
        self.assertIn('UNVERIFIED',(w.shared/(rn.sha(self.board)+'.json')).read_text())
        self.assertEqual(self.board.read_text(),'(board)')

    def test_deltas_preserve_tradeoffs_and_unknowns(self):
        a=dict(poses={'C':[0]},pads=['ok'],hard_native=0,mm_mohm={'x':[1,.3],'missing':[0,1]})
        b=dict(a,poses={'C':[1]},mm_mohm={'x':[1.2,.1]})
        d=meter.compare(a,b)
        self.assertEqual(d['removed_or_new'],['missing'])
        self.assertEqual(d['moved'],['C'])
        self.assertEqual(d['mm_up'],d['mohm_down'])
        self.assertEqual(meter.compare(a,dict(b,pads=[]))['delta'],'UNVERIFIED')
        self.assertEqual(meter.compare(a,dict(b,hard_native=-1))['delta'],'UNVERIFIED')

    def test_independent_context(self):
        with patch('layoutcraft.review_blind.independent_call',return_value={'findings':[]}) as call:
            rn.blind({'contacts':['a'],'history':'x','intent':'x','score':42},'test',time.time()+9)
        self.assertEqual(call.call_args.args[1],{'contacts':['a']})
