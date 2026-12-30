"""Exploratory current feedback may change model decisions, never hard rules."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from unittest import TestCase
from tempfile import TemporaryDirectory
from copy import deepcopy
import asyncio
from scipy.sparse import csr_matrix
import numpy as np
from layoutcraft import review_explore as ex,review_current as dc,review_mcp
from layoutcraft.project import sha


class ReorderTests(TestCase):
    def setUp(self):
        self.p=dict(U=[2,3,0],C=[4,4,90],J=[13,6,270])
        self.groups={"load":["U","C"],"line":["J"]}

    def action(self,**changes):
        return ex.targets(self.p,self.groups,dict(expectation="check",**changes))

    def test_rigid_motion_and_small_nudge(self):
        r=self.action(groups=[dict(refs=list(self.p),turn=90,dx_mm=12,dy_mm=7)])
        self.assertEqual(ex.relative(self.p,r)["kind"],"same")
        self.assertEqual(ex.relative(self.p,dict(self.p,J=[13.1,6,270]))["kind"],"fine")
        self.assertEqual(ex.relative(self.p,dict(self.p,C=[4,4,0]))["kind"],"reoriented")

    def test_relative_motion_and_pivot(self):
        p=self.action(groups=[dict(module="load",to_mm=[8,4],turn=90)],centers=dict(J=[1,1,0]))
        self.assertEqual(p["U"],[7.5,5,90])
        self.assertEqual(p["C"],[8.5,3,180])
        mods=[dict(id=k,refs=v) for k,v in self.groups.items()]
        delta=ex.relative(self.p,p,mods)
        self.assertEqual(delta["kind"],"reordered")
        self.assertEqual(set(delta["modules"]),{"load","line"})
        q=self.action(groups=[dict(module="load",pivot="U",turn=180,to_mm=[9,3],
                        tweaks={"C":[0,.4,90]})])
        self.assertEqual(q,{"C":[7,2.4,0],"U":[9,3,180]})
        self.assertEqual(self.p['U'],[2,3,0])

    def test_reject_ambiguous_or_empty_changes(self):
        for g in ([dict(module="load",turn=90),dict(refs=["U"],dx_mm=1)],
                  [dict(module="load",to_mm=[2,2],dx_mm=4)],
                  [dict(module="load",pivot="J",turn=90)],
                  [dict(module="load",refs=["J"])], [dict(module="load")]):
            with self.assertRaises(ValueError):self.action(groups=g)

    def test_same_position_does_not_hide_distant_swap(self):
        a={k:[i*4,0,0]for i,k in enumerate('ABCD')}
        self.assertEqual(ex.relative(a,dict(a,B=a['C'],C=a['B']))["kind"],"reordered")

    def test_small_rotation_not_an_order_change(self):
        t=self.action(groups=[dict(module="load",turn=90)])
        self.assertNotEqual(ex.relative(self.p,self.p|t)["kind"],"same")


class LossMapTests(TestCase):
    def test_power_by_layer_does_not_count_barrel(self):
        g=SimpleNamespace(x0=0,y0=0,ids={"F.Cu":np.array([[0,1,2]]),
            "B.Cu":np.array([[-1,-1,3,4]])},graph=csr_matrix(
            ([1.,1.,1.e-8,1.],([0,1,2,3],[1,2,3,4])),shape=(5,5)))
        v=dc._network(g,[0],True)(0,4)
        self.assertAlmostEqual(v(0)-v(4),3*17.24/35,places=7)
        peak,other=v.loss_tiles()
        self.assertEqual((peak["layer"],other["layer"]),("F.Cu","B.Cu"))
        self.assertAlmostEqual(peak["loss_pct"],66.667)
        self.assertAlmostEqual(peak["loss_pct"]+other["loss_pct"],100)

    def test_board_relative_tiles_align_with_centres(self):
        from layoutcraft.rulebook import OFFSET
        start=round(OFFSET/dc.STEP)
        graph=csr_matrix(([1.,1.],([0,1],[1,2])),shape=(3,3))
        g=SimpleNamespace(x0=start+19,y0=start+36,
                          ids={"F.Cu":np.array([[0,1,2]])},graph=graph)
        heat=dc._network(g,[0],True)(0,2).loss_tiles()
        self.assertEqual([x['center_mm'] for x in heat],[[1,3],[3,3]])
        self.assertEqual([x['loss_pct'] for x in heat],[50.,50.])

    def test_connected_profile_capacity_and_global_ceiling(self):
        # A linear strip crosses the old cap and has a known closed-form resistance.
        from scipy.sparse import diags
        n=230001
        g=SimpleNamespace(x0=0,y0=0,ids={"F.Cu":np.arange(n).reshape(1,n)},
                          graph=diags([np.ones(n-1)],[1],shape=(n,n),format='csr'))
        with self.assertRaisesRegex(ValueError,"oversized connected"):
            dc._network(g,[0])
        # Inject only between adjacent sites to avoid accumulated solver roundoff.
        solve=dc._network(g,[0],True)
        at=solve(0,1)
        self.assertAlmostEqual(at(0)-at(1),17.24/35,places=6)
        self.assertAlmostEqual(at.loss_tiles()[0]['loss_pct'],100.)
        g.graph=csr_matrix((300001,300001))
        with self.assertRaisesRegex(ValueError,"oversized sheet"):
            dc._network(g,[0],True)

    def test_equal_parallel_split(self):
        # One path on each layer, ideal connections at both ends.
        g=SimpleNamespace(x0=0,y0=0,ids={"F.Cu":np.array([[0,1,2]]),
            "B.Cu":np.array([[3,4,5]])},graph=csr_matrix(
            ([1.,1.,1.,1.,1.e-8,1.e-8],([0,1,3,4,0,2],[1,2,4,5,3,5])),shape=(6,6)))
        v=dc._network(g,[0],True)(0,2)
        self.assertAlmostEqual(v(0)-v(2),17.24/35,places=7)
        self.assertEqual([p["loss_pct"]for p in v.loss_tiles()],[50.,50.])


class AnchorTests(TestCase):
    def test_isolation(self):
        for v in [1,2,3,4]:
            w=SimpleNamespace(manifest=dict(phase6=dict(version=v),engineering=True))
            names={x.name for x in asyncio.run(review_mcp.build(w).list_tools())}
            self.assertEqual('anchor' in names,v==4)

    def test_only_sealed_strict_and_unmodified(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'seal.json').write_text('test')
            board=root/'input.kicad_pcb'
            board.write_text('pass')
            r=dict(status="PASS",variant=".",board_sha256=sha(board),layout=2)
            w=SimpleNamespace(sch=root/'input.kicad_sch',manifest=dict(source="sch"),
                              state=lambda j:(root,r,{},{}))
            with patch.object(ex.intent,'frozen',return_value={}):
                self.assertEqual(ex.snapshot(w,4)['board'],sha(board))
                for k,val in [('trial',True),('duplicate_of',2),('status','BLOCKED')]:
                    with patch.dict(r,{k:val}):
                        with self.assertRaises(ValueError):ex.snapshot(w,4)
                board.write_text('changed')
                with self.assertRaises(ValueError):ex.snapshot(w,4)

    def test_promote_restore_and_detect_modified_log(self):
        hist=[]
        with TemporaryDirectory() as tmp:
            w=SimpleNamespace(root=Path(tmp),event=lambda a,r:hist.append(dict(action=a,record=deepcopy(r))))
            with patch.object(ex.intent,'events',side_effect=lambda w:iter(hist)),patch.object(ex,'snapshot',side_effect=lambda w,j:dict(job=j,board=str(j))):
                ex.remember(w,1,'first','initial')
                ex.remember(w,5,'keep','load drop decreased')
                self.assertEqual(ex.incumbent(w)['job'],5)
                ex.remember(w,1,'restore','return interference unacceptable')
                self.assertEqual(ex.incumbent(w)['job'],1)
                hist[1]['record']['reason']='changed'
                with self.assertRaises(ValueError):ex.incumbent(w)
