"""Reference checks for the opt-in resistive ECO master."""
import random
import unittest
from itertools import product
from layoutcraft.unified.resistive.eco.conflict import bounds, Index
from layoutcraft.unified.resistive.eco.geometry import track, rebuild
from layoutcraft.unified.resistive.eco.solver import Master
from layoutcraft.unified.resistive.eco.check import edits

class EcoTest(unittest.TestCase):
    def test_interval_exhaustion(self):
        rng=random.Random(11)
        groups=[[i,i+1,i+2]for i in range(0,12,3)]
        for _ in range(120):
            adj=[set()for _ in range(12)]
            for x in range(12):
                for y in range(x):
                    if x//3!=y//3 and (x%3 or y%3) and rng.random()<.37:
                        adj[x].add(y);adj[y].add(x)
            for fix in (1,2,4,5,7,8,10,11):
                other=[[None]+g for g in groups if fix not in g]
                best=0
                for rows in product(*other):
                    use={j for j in rows if j is not None}|{fix}
                    if all(not (adj[k]&use)for k in use):best=max(best,len(use)-1)
                for cap in (1,4096):
                    low,high,k=bounds(fix,groups,adj,cap)
                    self.assertTrue(0<=low<=len(other)-best<=high<=k)
    def test_conflict_survives_single_substitutions(self):
        # Both other nets have surviving alternatives but they conflict with each other.
        adj=[set()for _ in range(6)]
        for u,v in [(1,2),(1,4),(3,5)]:
            adj[u].add(v);adj[v].add(u)
        self.assertEqual((1,1,2),bounds(1,[[0,1],[2,3],[4,5]],adj))
    def test_changing_width_is_an_edit(self):
        a=track('A','F.Cu',(0,0),(1000000,0),130000)
        original=rebuild({},[dict(a,id='x')])
        self.assertEqual(edits(original,rebuild({},[dict(a,a=a['b'],b=a['a'])]))['remove'],[])
        self.assertEqual(edits(original,rebuild({},[dict(a,width=200000)]))['remove'],['x'])
    def test_joint_swaps_and_cut(self):
        def t(n,y,z='F.Cu'):return track(n,z,[0,y],[1000000,y],130000)
        rows=[t('A',0),t('A',800000),t('B',800000),t('B',0)]
        opts=[dict(net=u['net'],rows=[u],credit=(i%2)*1000000)for i,u in enumerate(rows)]
        master=Master(rebuild({},[rows[1],rows[3]]),rebuild({},rows[::2]),[[0,1],[2,3]],opts)
        self.assertEqual(master.pick()['selected'],[1,3])
        master.remove([1,3],{})
        self.assertEqual(master.pick()['selected'],[0,2])
        ix=Index([rows[0]])
        self.assertFalse(list(ix.hits(t('B',260000))))
        self.assertTrue(list(ix.hits(t('B',259999))))
        self.assertFalse(list(ix.hits(t('B',0,'B.Cu'))))
        self.assertTrue(list(ix.hits(dict(net='B',at=[0,544999],width=560000,drill=300000))))

if __name__=='__main__':unittest.main()
