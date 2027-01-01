"""Offline checks: no router, model or EDA invocation."""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from layoutcraft import review_native as native
from layoutcraft import review_native_layout as layouts
from layoutcraft.project import save, sha
from layoutcraft.review_native_project import PCB


def measured():
    return dict(poses={"M":[0,0,0,"F.Cu"], "N":[3,1,0,"F.Cu"], "P":[5,8,0,"F.Cu"]},
                layers=["F.Cu","B.Cu"], pads=[["M.1","n"]], outline="shape",
                layout=dict(identity="pkg",locked=[],issues=["base"],extra_copper=False),
                parity_checked=True, hard_native=5, errors=1, parity=0, open=4,
                tracks=0, vias=0, planes=[], copper_by_net={}, locks=[],filename=PCB)


class CompareTest(unittest.TestCase):
    def test_nonplacement_changes(self):
        a = measured()
        for change in (dict(tracks=1),dict(vias=1),dict(planes=[["F.Cu","n"]]),
                       dict(copper_by_net={"n":"changed"}),dict(locks=["connector"]),
                       dict(parity_checked=False),dict(pads=[]),dict(outline="different"),
                       dict(layers=["F.Cu"]),dict(layout=dict(a["layout"],extra_copper=True)),
                       dict(layout=dict(a["layout"],identity="other")),
                       dict(layout=dict(a["layout"],issues=["unexpected"]))):
            b=deepcopy(a)
            b["poses"]["M"][0]=9
            b["poses"]["P"][0]=4
            b.update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):
                layouts.compare_layout(a,b,["M","N"],{})

    def test_no_op_single_rigid_motion_and_unrelated(self):
        a=measured()
        for refs in ([],["P"],["M"],["M","N"],["M","N","P"]):
            b=deepcopy(a)
            for ref in refs:b["poses"][ref][1]+=2
            with self.subTest(refs=refs), self.assertRaisesRegex(ValueError,"NO_CORE"):
                layouts.compare_layout(a,b,["M","N"],{})

    def test_no_resume_or_incompatible_mode(self):
        for opts in ({},dict(resume="old",allow_editor=True),dict(resume="old",allow_simulation=True),
                     dict(mode="bare",resume="old")):
            with self.assertRaises(ValueError):
                native.run("src","out",layout_only=True,**opts)

    def fixture(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        pool = ThreadPoolExecutor(1)
        self.addCleanup(pool.shutdown)
        versions = {}
        for v in ("V001","V002"):
            folder=root/"versions"/v
            folder.mkdir(parents=True)
            (folder/PCB).write_text(v)
            versions[v]=sha(folder/PCB)
            row=measured()
            if v=="V002":
                row["poses"]["M"][1]+=4
                row["poses"]["P"][2]=90
            save(folder/"measured.json",dict(row,hash=versions[v],version=v))
        (root/PCB).write_text("V001")
        shared=root/"support"
        shared.mkdir()
        info=dict(restored=versions["V001"],versions=versions,facts={"objective":"仅器件布局"})
        w=SimpleNamespace(out=root,work=root,pool=pool,info=info,sample=lambda:None,shared=shared)
        loop=layouts.LayoutComparison(w)
        loop.begin()
        (root/PCB).write_text("V002")
        with patch.object(layouts,"views",return_value={}):
            loop.next('@layout {"idea":"different grouping","core":["M","N"]}')
        self.assertEqual(loop.phase,"layout_choice")
        self.assertEqual(set(loop.pair),{"X","Y"})
        return loop

    def test_both_directions_without_copper(self):
        for version in ("V001","V002"):
            loop=self.fixture()
            vote=dict(choice=next(k for k,r in loop.pair.items() if r["version"]==version),
                      X="first",Y="second",why="comparison",risk="unknown",transfer="incompatible boundaries")
            loop.next("@pick "+json.dumps(vote))
            self.assertEqual(loop.report["state"],"LAYOUT_SELECTED")
            self.assertEqual((loop.w.work/PCB).read_text(), version)
            self.assertEqual(loop.report["chosen_hash"],loop.info["versions"][version])

    def propose(self, loop, version="V001"):
        key=next(k for k,r in loop.pair.items() if r["version"]==version)
        vote={"choice":key,"X":"one","Y":"two","why":"tradeoff","risk":"outlet",
              "try":{"focus":["P"],"alternative":"borrow spacing while preserving control path"}}
        return "@pick "+json.dumps(vote)

    def child(self, loop, **changes):
        root=loop.w.out
        folder=root/"versions"/"V003"
        folder.mkdir()
        (folder/PCB).write_text("third")
        (root/PCB).write_text("third")
        h=sha(folder/PCB)
        loop.info["versions"]["V003"]=h
        row=measured()
        row["poses"]["P"][2]=90
        row.update(changes)
        save(folder/"measured.json",dict(row,hash=h,version="V003"))
        with patch.object(layouts,"views",return_value={}):
            loop.next("a local change")

    def test_real_local_trial_and_all_three_final_choices(self):
        for tag in "XYZ":
            loop=self.fixture()
            loop.next(self.propose(loop))
            self.assertEqual(loop.phase,"fusion")
            self.assertEqual((loop.w.work/PCB).read_text(),"V001")
            self.child(loop)
            self.assertEqual(loop.phase,"layout_choice")
            self.assertEqual(loop.book.history[0]["impact"]["moved"],["P"])
            self.assertEqual(loop.book.history[0]["sources"],{"P":"V002"})
            self.assertEqual(loop.book.history[0]["benefit"],"UNVERIFIED")
            loop.next("@pick "+json.dumps(dict(choice=tag,X="a",Y="b",Z="c",why="decision",risk="untested")))
            self.assertEqual(loop.report["state"],"LAYOUT_SELECTED")
            self.assertEqual(sha(loop.w.work/PCB),loop.pair[tag]["hash"])

    def test_invalid_local_or_no_change_restores_provisional_winner(self):
        for changes in (dict(tracks=1),dict(locks=["N"]),dict(poses=measured()["poses"])):
            loop=self.fixture()
            loop.next(self.propose(loop))
            self.child(loop,**changes)
            self.assertIn("rejected",loop.book.history[-1])
            self.assertNotIn("Z",loop.pair)
            self.assertEqual((loop.w.work/PCB).read_text(),"V001")

    def test_no_silent_loss_of_transfer_and_no_repeated_fusion(self):
        loop=self.fixture()
        loop.next('@pick {"choice":"X","X":"a","Y":"b","why":"decision","risk":"risk"}')
        self.assertEqual(loop.phase,"layout_choice")
        self.assertEqual(loop.report["attempts"],["EXPLAIN_TRANSFER_OR_TRY"])
        loop.next(self.propose(loop))
        self.child(loop)
        loop.next('@pick {"choice":"Z","X":"a","Y":"b","Z":"z","why":"decision","risk":"r","try":{}}')
        self.assertEqual(loop.report["attempts"][-1],"FUSION_ALREADY_TRIED")
        self.assertEqual(len(loop.book.history),1)

    def test_fresh_is_opt_in_advice_only_and_sees_no_design_history(self):
        loop=self.fixture()
        w=loop.w
        w.info.update(fresh_review=True,basis="id",circuit={},notes="PRIVATE")
        w.model,w.deadline,w.used="fake",9999999999,0
        vote=self.propose(loop)
        sides={k:dict(hash=r["hash"],version=r["version"]) for k,r in zip("YX",loop.pair.values())}
        reply=dict(status="ADVISORY",sides=sides,answer=dict(choice="X",X="sensor",Y="driver",judgment="check reference"))
        with patch("layoutcraft.review_native_peer.compare_boards",return_value=reply) as fresh:
            second=loop.next(vote)
            self.assertIn('"recommendation": "'+loop.pair["Y"]["version"]+'"',second)
            self.assertEqual(loop.phase,"layout_choice")
            self.assertEqual(set(fresh.call_args.args[1]),{"facts","basis","circuit","versions"})
            loop.next(vote)
            self.assertEqual(loop.phase,"fusion")
            self.assertEqual(fresh.call_count,1)
            self.assertEqual(w.info["fresh_result"]["status"],"ADVISORY")

    def test_optional_review_gap_never_claims_approval_or_blocks_trial(self):
        loop=self.fixture()
        w=loop.w
        w.info.update(fresh_review=True,basis="id",circuit={})
        w.model,w.deadline,w.used="fake",9999999999,0
        with patch("layoutcraft.review_native_peer.compare_boards",return_value={"status":"UNVERIFIED"}):
            loop.next(self.propose(loop))
        self.assertEqual(loop.phase,"fusion")
        self.assertEqual(w.info["fresh_result"]["status"],"UNVERIFIED")

    def test_changed_after_comparison_or_no_vote(self):
        loop=self.fixture()
        loop.next("no choice")
        loop.next("no choice")
        self.assertEqual(loop.report["state"],"UNVERIFIED")
        for relative in (PCB,"versions/V001/"+PCB):
            loop=self.fixture()
            (loop.w.work/relative).write_text("unseen")
            loop.next('@pick {"choice":"X","X":"a","Y":"b","why":"because","risk":"unknown"}')
            self.assertEqual(loop.report["state"],"UNVERIFIED")
