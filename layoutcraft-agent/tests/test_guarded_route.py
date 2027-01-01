"""Offline regression checks. No board-specific routes, service access or external applications."""
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import numpy as np

from layoutcraft.agent import Agent
from layoutcraft.guarded_route import assess, freeze_dsn, lost_pairs, static_digest
from layoutcraft.patch_maze import Maze, compact
from layoutcraft.freerouting import parse, only


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.a = dict(context='x',groups={'T':[('p',),('q',)],'P':[('a','b'),('c','d')]},
                      physical={'T':{'p':['p'],'q':['q']},'P':{'u':['u','v'],'v':['u','v']}},
                      opens={'T':1,'P':1},errors={},poses={},min_width_um={},zones={},
                      pour_hash={'P':'hash'},violations=[],schematic_parity=[],unconnected_items=[])
        self.b = deepcopy(self.a)
        self.b['groups']['T']=[('p','q')]
        self.b['physical']['T']={'p':['p','q'],'q':['p','q']}
        self.b['opens']['T']=0

    def guard(self):
        return assess(self.a,self.b,'T',['P'])

    def test_accept_and_detect_swap(self):
        self.assertTrue(self.guard()['passed'])
        self.b['groups']['P']=[('a','c'),('b','d')]
        result=self.guard()
        self.assertFalse(result['passed'])
        self.assertEqual(result['lost_pairs'],[('P','a','b'),('P','c','d')])

    def test_physical_split_or_changed_pour(self):
        self.b['physical']['P']['v']=['v']
        self.assertFalse(self.guard()['passed'])
        self.b['physical']['P']['v']=['u','v']
        self.b['pour_hash']['P']='other'
        self.assertFalse(self.guard()['passed'])

    def test_error_moved_or_target_still_open(self):
        self.a['violations']=[dict(type='clearance',severity='error',items=[dict(uuid='x')])]
        self.b['violations']=[dict(type='clearance',severity='error',items=[dict(uuid='y')])]
        self.assertFalse(self.guard()['passed'])
        self.b['violations']=[]
        self.b['opens']['T']=1
        self.assertFalse(self.guard()['passed'])

    def test_fixed(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"a.kicad_pcb"
            s='(kicad_pcb\n\t(segment\n\t\t(net "T")\n\t)\n\t(zone\n\t\t(filled_polygon\n\t\t\t(pts)\n\t\t)\n\t)\n)'
            p.write_text(s)
            h=static_digest(p,'T')
            p.write_text(s.replace('(pts)','(pts (xy 2 3))'))
            self.assertEqual(h,static_digest(p,'T'))
            p.write_text(s.replace('"T"','"OTHER"'))
            self.assertNotEqual(h,static_digest(p,'T'))

    def test_lock(self):
        d='(pcb x\n(network (net T)(net Y)(class default T Y (rule (width 100))))(wiring (wire (net Y)(type route))))'
        x=parse(freeze_dsn(d,'T'))
        self.assertEqual(only(only(only(x,'wiring'),'wire'),'type')[1],'protect')
        with self.assertRaises(ValueError):
            freeze_dsn(d,'Y')

    def test_maze(self):
        def square(x,y,w):
            return [[[[x,y],[x+w,y],[x+w,y+w],[x,y+w]]]]
        data=dict(outline=square(0,0,8),zones=[['P',0,square(3,3,2),.2,.2]],
                  items=[['pad',i,'T',str(i),square(1+5*i,3.5,1)] for i in range(2)])
        rules=dict(clearance=.2,diameter=.56,drill=.3,edge=.35,hole=.33,holes=.5)
        m=Maze(data,'T',rules,.05)
        route,_=m.route(.15,['P'],[],'0',3,0,[])
        self.assertEqual(sum(t[0]==2 for t in route),1)
        self.assertTrue(all(t[0]!=0 or max(t[1][0],t[2][0])<3 for t in route))

    def test_no_shortcut(self):
        path=[(0,0,0),(0,1,0),(0,2,1),(0,2,2)]
        allowed=np.ones((2,3,3),bool)
        allowed[0,1,1]=False
        result=compact(path,allowed)
        self.assertIn((0,1,0),result)

    def test_planner_is_exclusive(self):
        with self.assertRaises(ValueError):
            Agent.repair_signal('unused','unused','T',engine='freerouting',planner='deepseek-flash')
