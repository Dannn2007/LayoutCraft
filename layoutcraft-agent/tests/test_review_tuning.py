import unittest,asyncio,uuid
from copy import deepcopy
from layoutcraft import review_tuning as nt,review_mcp
class WindowTests(unittest.TestCase):
    def setUp(self):
        self.row=['data',0,[0,0],[10_000_000,0],250_000]
        self.args=dict(add_mm=2.5,min_amp_mm=.2,max_amp_mm=1.2,spacing_mm=.7,
                       start=.2,end=.7,side="left",single_sided=True)
        self.before=dict(tracks=[self.row,['other',1,[2,3],[6,7],1]],vias=[["g",[120,320],300,150]],zones=[],items={"x":22})
    def test_window_diagonal_and_reverse(self):
        self.assertEqual(nt.window(self.row,self.args)[2:4],[[2000000,0],[7000000,0]])
        rev=['x',0,[100,100],[0,0],12]
        self.assertEqual(nt.window(rev,self.args)[2:4],[[80,80],[30,30]])
    def test_editor_errors_do_not_expose_paths(self):
        import subprocess
        e=RuntimeError("Traceback\n File /Users/example/private.py\nTimeoutError: No matching KiCad state")
        self.assertEqual(nt.safe_detail(e),"TimeoutError: No matching KiCad state")
        for e in (FileNotFoundError("/Users/name/example"),subprocess.TimeoutExpired(["/Users/name/sub"],42),RuntimeError("cannot open /Users/name/project")):
            self.assertNotIn("/Users/",nt.safe_detail(e))
    def test_bad_geometry(self):
        for change in [dict(start=1.),dict(end=2.),dict(add_mm=-1),dict(add_mm=float('inf')),
                       dict(spacing_mm=0),dict(max_amp_mm=.01),dict(side='custom'),dict(single_sided='no')]:
            with self.assertRaises(ValueError):nt.window(self.row,dict(self.args,**change))
    def test_lock_other_objects(self):
        for name in ['vias','items','zones','tracks']:
            q=deepcopy(self.before)
            if name=='tracks':q[name][1][2][0]+=10
            else:q[name]=['changed']
            with self.assertRaises(ValueError):nt.scope(self.before,q,self.row,self.args)
    def test_outside_removed(self):
        q=deepcopy(self.before)
        q['tracks'][0][2][0]+=1000
        with self.assertRaises(ValueError):nt.scope(self.before,q,self.row,self.args)
    def test_outside_added(self):
        q=deepcopy(self.before)
        q['tracks'].append(['data',0,[4000000,0],[4000000,2100000],250000])
        with self.assertRaises(ValueError):nt.scope(self.before,q,self.row,self.args)
    def test_no_geometry_prebaked(self):
        text='(kicad_pcb\n\t(segment\n\t\t(start 90 90)\n\t\t(end 100 90)\n\t\t(width 0.25)\n\t\t(layer "F.Cu")\n\t\t(net "data")\n\t\t(uuid "'+str(uuid.uuid4())+'")\n\t)\n)'
        res=nt.prepare(text,self.row,self.args,12.5,uuid.uuid4())
        strokes=[nt.parse(m[0]) for m in nt.SEG.finditer(res)]
        self.assertEqual(len(strokes),3)
        self.assertEqual(nt.distance(strokes,'data'),10)
        self.assertTrue(all(a[1]==b[1]==0 for n,z,a,b,width in strokes))
        self.assertEqual(len(list(nt.GEN.finditer(res))),1)
        with self.assertRaises(ValueError):nt.prepare(res,strokes[1],self.args,12.5,uuid.uuid4())
