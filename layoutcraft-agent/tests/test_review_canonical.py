from unittest import TestCase
from layoutcraft.review_repair import canonical_copper
from shapely import LineString,union_all
class CanonicalTest(TestCase):
    def test_split_containment_and_reverse(self):
        for a,b in [(2,8),(8,2),(0,10),(10,0),(5,15),(-2,2),(-10,20)]:
            wire=dict(tracks=[['a',0,[0,0],[10,0],2],['a',0,[a,0],[b,0],2]],vias=[['a',[2,0]]])
            out,proof=canonical_copper(wire,set())
            self.assertEqual(proof[0]["duplicates"],1)
            self.assertEqual(out['vias'],wire['vias'])
            shape=lambda q:union_all([LineString([t[2],t[3]]).buffer(t[4]/2) for t in q['tracks']])
            self.assertTrue(shape(out).equals(shape(wire)))
            self.assertEqual(canonical_copper(out,set()),(out,[]))
    def test_parallel_and_tangent_are_not_duplicates(self):
        wire=dict(tracks=[['a',0,[0,0],[10,10],2],['a',0,[10,10],[20,20],2],['a',0,[0,1],[10,11],2],['a',0,[3,3],[8,8],3],['a',1,[0,0],[10,10],2],['b',0,[0,0],[10,10],2]])
        self.assertEqual(canonical_copper(wire,set()),(wire,[]))
    def test_frozen_identical_and_changed_net(self):
        wire=dict(tracks=[[n,0,[1,0],[2,0],4] for n in ['G','G','S','S']])
        out,proof=canonical_copper(wire,{'G'})
        self.assertEqual(out['tracks'],wire['tracks'][:3])
        self.assertEqual([q['net'] for q in proof],['S'])
        self.assertEqual(len(wire['tracks']),4)
