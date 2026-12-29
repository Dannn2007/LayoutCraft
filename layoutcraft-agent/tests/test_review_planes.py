"""Synthetic plane branch tests. No board or layout decisions and no model/network."""
import unittest
from collections import Counter
from types import SimpleNamespace
from shapely import box
from layoutcraft.review_planes import islands,source_for
from layoutcraft.router import route_one
class IslandTest(unittest.TestCase):
    def setUp(self):
        self.space=SimpleNamespace(net='P',width=2,step=1,radius=2,via=lambda n:True,
            free=lambda a,b:True,available=lambda:None,new_vias=[],stats=Counter(),
            share=False,launch=None)
        self.pads=[dict(ref=ref,pin='1',plated=False,copper={0:box(x-2,8,x+2,12)}) for x,ref in ((10,'A'),(40,'B'))]
        self.old=dict(drill=2,tracks=[['P',0,[x,10],[x+10,10],2] for x in (10,40)],
                      vias=[['P',[20,10]],['P',[50,10]]],moved=[])
    def check(self,expect):
        t,v,k=islands(self.space,self.pads,self.old)
        self.assertEqual(k,set(expect))
        self.assertEqual(t,[self.old['tracks'][i] for i in expect])
        self.assertEqual(v,[tuple(self.old['vias'][i][1]) for i in expect])
    def test_only_reverified_islands(self):
        self.check([0,1])
        self.old['moved']=['A']
        self.check([1])
        self.space.free=lambda a,b:a[0]<40
        self.check([])
    def test_invalid_via_or_missing_contact(self):
        self.space.via=lambda n:n[0]<50
        self.check([0])
        self.old['vias'].pop(0)
        self.check([])
    def test_dangling_stale_stub(self):
        self.old['tracks'].append(['P',0,[13,10],[13,25],2])
        self.check([1])
    def test_no_orphan_or_overlap(self):
        self.old['tracks'].append(['P',0,[10,10],[12,10],2])
        self.check([1])
        self.old['tracks'][1][2]=[44,10]
        self.check([])
    def test_reaches_via_on_matching_face_only(self):
        self.old['tracks'][0][1]=1
        self.check([1])
        self.space.available=lambda:0
        self.check([])
    def test_seed_routes_only_a_plane(self):
        self.space.plane_seed=self.old
        t,v=route_one(self.space,self.pads,True,0,999999999,0)
        self.assertEqual((t,v),(self.old['tracks'],self.old['vias']))
        self.assertEqual(self.space.stats['seeded_plane_contacts'],2)
    def test_unserved_pad_still_requires_search(self):
        from layoutcraft.router import NoRoute
        self.old['moved']=['A']
        self.space.plane_seed=self.old
        def block(q):raise NoRoute("no entry","P")
        self.space.terminals=block
        with self.assertRaises(NoRoute) as error:route_one(self.space,self.pads,True,0,999999999,0)
        self.assertEqual(error.exception.blocked_pad,['A','1'])
    def test_reject_nonplane_locked_and_trial(self):
        w=SimpleNamespace(manifest={},state=lambda job:(None,{'partial_map':True},{'c':{'planes':['P','Q']}},{}))
        for nets,trial in [(['P'],{'x':1}),(['P','P'],None),(['Q'],None),(['data'],None)]:
            with self.assertRaises(ValueError):source_for(w,2,{'search':['P','data']},nets,trial)


class PlaneSourceTests(unittest.TestCase):
    def test_follow_nearest_parent_and_skip_unrelated_sibling(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from layoutcraft.review_session import save
        contract={'c':{'planes':['P','Q'],'via_nm':[20,10]}}
        target={'poses':{'A':[11,22,90]}}
        with TemporaryDirectory() as tmp:
            jobs={}
            for i,parent,order in [(1,0,['P','Q']),(2,1,['P','Q']),(3,1,['P'])]:
                f=Path(tmp)/str(i)
                f.mkdir()
                board={'poses':{'A':[11,22,0]}} if i==1 else target
                jobs[i]=f,{'partial_map':True},contract,board
                wire={'vias':[],'tracks':[]}
                save(f/'partial.json',wire)
                save(f/'failure.json',{'progress':dict(partial_copper=wire,order=order,completed=len(order))})
                save(f/'request.json',dict(kind='resume' if parent else 'route',parent=parent,payload={}))
            w=SimpleNamespace(state=jobs.__getitem__,manifest={})
            info=dict(layout=3,search=['P','Q'])
            x=source_for(w,3,info,['P','Q'],None)['by_net']
            self.assertEqual(x['P']['job'],3)
            self.assertEqual(x['Q']['job'],1)
            self.assertEqual(x['Q']['moved'],{'A'})
            save(jobs[1][0]/'partial.json',dict(vias=[['Q',[1,2]]],tracks=[]))
            with self.assertRaisesRegex(ValueError,'Unverified plane history'):
                source_for(w,3,info,['Q'],None)
