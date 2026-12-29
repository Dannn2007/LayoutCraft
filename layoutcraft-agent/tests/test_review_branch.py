"""Bounded branch regression. No live model calls and no hardware claims."""
import unittest

class PlaneEvidence(unittest.TestCase):
    def test_plane_failure_identifies_only_one_land(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from layoutcraft import router
        pads=[dict(plated=False,pin=str(x),ref="U0") for x in range(3)]
        space=SimpleNamespace(net="return",new_vias=[],share=False,
            terminals=lambda q:{(int(q["pin"]),0,0)},via=lambda a:True,
            available=lambda:None,xy=lambda a:a[:2])
        with patch.object(router,"search",side_effect=[[(0,0,0)],router.NoRoute("blocked","return")]):
            with self.assertRaises(router.NoRoute) as ctx:
                router.route_one(space,pads,True,0,10**12,0)
        self.assertEqual(ctx.exception.blocked_pad,["U0","1"])
        self.assertEqual(ctx.exception.earlier_plane_vias,1)

    def test_plane_contact_detour_bound(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from collections import Counter
        from layoutcraft import router
        pads=[dict(ref="T",plated=False,pin="0"),dict(ref="T",plated=True,pin="1")]
        def test_case(limit):
            space=SimpleNamespace(net="plane",new_vias=[],share=True,retry_shared=True,plane_reach=limit,step=10,
                terminals=lambda q:{(int(q["pin"])*2,0,0)},stats=Counter(),width=5,
                xy=lambda a:(a[0]*10,a[1]*10),policy={},outline=None,
                free=lambda a,b:abs(a[0]-b[0])<2)
            answer=[(0,0,0),(1,1,0),(2,0,0)]
            with patch.object(router,"search",side_effect=[router.NoRoute("blocked","plane"),answer]),\
                 patch.object(router,"simplify",side_effect=lambda s,p:p),patch.object(router,"reject_step",return_value=None):
                return router.route_one(space,pads,True,0,10**12,0)
        with self.assertRaises(router.NoRoute):test_case(22)
        self.assertEqual(len(test_case(30)[0]),2)
