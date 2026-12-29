import asyncio
from copy import deepcopy
from unittest import TestCase,skipUnless
from layoutcraft import review_repair as repair, router
from layoutcraft.review_mcp import build
from layoutcraft.review_run import TOOLS

class TransformTests(TestCase):
    old={"A":[10,10,90],"B":[13,11,270],"C":[22,22,0]}

    def test_pivot_then_board_axes(self):
        new=repair.transform(self.old,["A","B"],"A",3,-1,90,{"B":[.25,-.5,90]})
        self.assertEqual(new,{"A":[13,9,180],"B":[14.25,5.5,90]})
        self.assertEqual(self.old["B"],[13,11,270])

    def test_invalid_members(self):
        for refs,pivot in [([],"A"),(["A"],"C"),(["A","A"],"A"),(["A","U"],"A")]:
            with self.assertRaises(ValueError):
                repair.transform(self.old,refs,pivot,0,0,0,{})

    def test_invalid_motion(self):
        for args in [(0,0,45,{}),(0,0,0,{"C":[0,0,0]}),(float("nan"),0,0,{}),(0,0,0,{"A":[0,0,1]})]:
            with self.assertRaises(ValueError):
                repair.transform(self.old,["A"],"A",*args)

    def test_order_direction_and_multiplicity(self):
        a=dict(tracks=[["A",0,[1,2],[3,4],10],["B",1,[5,6],[7,8],20]],vias=[["A",[1,2]]])
        b=deepcopy(a)
        b["tracks"].reverse()
        b["tracks"][1][2:4]=[[3,4],[1,2]]
        plan={"locked":repair.signatures(a),"source":1,"reasons":{},"moved":[]}
        self.assertEqual(repair.check(plan,b)["retained"],2)
        b["tracks"].append(b["tracks"][0])
        with self.assertRaises(ValueError):repair.check(plan,b)
        b["tracks"].pop()
        b["vias"][0][1][0]+=1
        with self.assertRaises(ValueError):repair.check(plan,b)

    def test_mcp(self):
        self.assertEqual(set(TOOLS),{t.name for t in asyncio.run(build(None).list_tools())})
        self.assertTrue({"move_group","resume"}<=set(TOOLS))
