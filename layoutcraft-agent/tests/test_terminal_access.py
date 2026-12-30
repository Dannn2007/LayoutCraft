"""Lateral wire entry from placement to selection, without any historical run data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from layoutcraft import geometry, mating, protection
from layoutcraft.project import MM, digest, save, sha
from layoutcraft.review_session import Workspace, index_source, legalize
from layoutcraft.terminal_access import PROFILES


def fixture(profile=0):
    fp = list(PROFILES)[profile]
    pins = [0, 5080000] if profile == 0 else [0, 5000000, 10000000]
    pads = [dict(pin=str(i+1), x=x, y=0, through=True, bbox=[x-1, -1, x+1, 1])
            for i, x in enumerate(pins)]
    part = dict(fp=fp, value="terminal", pins={}, functions={}, pads=pads,
                bbox=[-2*MM, -MM, 10*MM, 3*MM])
    size = [30*MM, 30*MM]
    c = dict(fixed={}, sides={}, limits=[], edge=MM//2, gap=350000, size=size,
             max_size=size, keepouts=[])
    d = dict(items={"J1":part}, source_hash="source", nets={}, c=c, exploration_version=26)
    return d, dict(poses={"J1":[10*MM, 26*MM, 0]}, size=size)


class WireEntry(TestCase):
    def test_both_profiles_all_rotations(self):
        for index in range(2):
            d,p = fixture(index)
            meta = next(iter(index_source(d)["footprint_mm"].values()))
            self.assertEqual(meta["mouth"], (0,1))
            self.assertEqual(meta["wire_entry"]["status"], "PROFILED")
            for angle,x,y,face in [(0,10,26,"bottom"), (90,26,16,"right"),
                                    (180,16,4,"top"), (270,4,10,"left")]:
                with self.subTest(index=index, angle=angle):
                    p["poses"]["J1"] = [x*MM,y*MM,angle]
                    d["c"]["sides"] = {"J1":face}
                    self.assertFalse(geometry.errors(d,p))
                    row = mating.require_terminals(d,p)["J1"]
                    self.assertEqual((row["face"],row["gap_nm"],row["status"]), (face,MM,"PASS_2D"))

    def test_back_to_edge_and_legacy_mode(self):
        d,p = fixture()
        p["poses"]["J1"] = [10*MM, 2*MM, 0]
        for version in (26,None):
            d["exploration_version"] = version
            self.assertIn("mouth_direction:J1",geometry.errors(d,p))
            edge = protection.mechanical(d,p)["ports"]["J1"]
            self.assertEqual((edge["side"],edge["gap_mm"]), ("bottom",25))

    def test_exact_gap_boundaries_and_requested_side(self):
        d,p = fixture()
        for gap in (499999,500000,1500000,1500001):
            p["poses"]["J1"][1] = 27*MM-gap
            self.assertEqual(bool(geometry.errors(d,p)), not 500000 <= gap <= 1500000)
        p["poses"]["J1"] = [3*MM,26*MM,0]
        d["c"]["sides"]["J1"] = "left"
        self.assertIn("mouth_direction:J1",geometry.errors(d,p))

    def test_full_width_channel_and_keepout(self):
        d,p = fixture()
        # A sliver near the mouth corner, clear of the footprint and outside its centreline.
        d["items"]["L1"] = dict(fp="L:test", pads=[], bbox=[0,0,500000,100000])
        p["poses"]["L1"] = [20*MM-1,29350000,0]
        d["c"]["keepouts"] = [[8*MM,29000001,9*MM,30*MM]]
        self.assertEqual(geometry.errors(d,p), ["insertion_blocked:J1"])
        row = mating.inspect(d,p)["ports"]["J1"]
        self.assertEqual(row["blockers"], ["L1","keepout-0"])
        self.assertEqual(row["channel_nm"], [8*MM,29*MM,20*MM,30*MM])
        p["poses"]["L1"][0] += 1
        d["c"]["keepouts"] = []
        self.assertFalse(geometry.errors(d,p))

    def test_unknown_profile_local_replacement_and_pin_header(self):
        d,p = fixture()
        it = d["items"]["J1"]
        it["pads"][1]["x"] += 1
        self.assertIsNone(mating.axis(it))
        it["fp"] = "Custom:TerminalBlock_Unknown_Vertical"
        self.assertEqual(mating.require_terminals(d,p)["J1"]["status"],"UNVERIFIED")
        it["fp"] = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
        self.assertEqual(mating.require_terminals(d,p), {})

    def test_no_unrequested_turn_or_translation(self):
        d,p = fixture()
        submitted = {"J1":[14,3,0]}
        poses,errors = legalize(d,submitted,{"J1"},0)
        self.assertIn("mouth_direction:J1",errors)
        self.assertEqual(poses["J1"],[10*MM,2*MM,0])
        with self.assertRaisesRegex(ValueError,"mouth_direction:J1"):
            legalize(d,submitted,{"J1"},1)

    def test_old_ready_cannot_route_or_resume(self):
        d,p = fixture()
        p["poses"]["J1"][1] = 2*MM
        w = Workspace.__new__(Workspace)
        w.manifest = {}
        w.state = Mock(return_value=(None,dict(status="READY",layout=1),d,p))
        w.new = Mock()
        for branch in (None,({"source":1},{},{})):
            with self.assertRaisesRegex(ValueError,"WIRE_ENTRY: J1 bottom"):
                w.route(1,"reuse",branch=branch)
        w.new.assert_not_called()

    def sealed(self,d,p):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        w = Workspace.__new__(Workspace)
        w.root = Path(tmp.name)
        w.sch = w.root/"in.kicad_sch"
        w.sch.write_text("schematic")
        w.manifest = {}
        g = w.root/"mesh"
        g.mkdir()
        pcb = g/"in.kicad_pcb"
        pcb.write_text("sealed")
        actual = dict(items={"J1":dict(fp=d["items"]["J1"]["fp"],pose=p["poses"]["J1"],layer="F.Cu")})
        save(g/"readback.json",actual)
        save(g/"verify.json",dict(status="PASS",board_sha256=sha(pcb),readback_hash=digest(actual)))
        save(w.root/"request.json",dict(payload={}))
        r = dict(status="PASS",variant="mesh",layout=1,board_sha256=sha(pcb))
        w.state = Mock(return_value=(w.root,r,d,p))
        return w

    def test_old_pass_rejected_before_export(self):
        d,p = fixture()
        p["poses"]["J1"][1] = 2*MM
        w = self.sealed(d,p)
        with self.assertRaisesRegex(ValueError,"WIRE_ENTRY"):
            w.deliver(2,"old PASS")
        self.assertFalse((w.root/"delivery").exists())
        self.assertFalse((w.root/"selection.json").exists())

    def test_checked_readback_and_unknown_release(self):
        d,p = fixture()
        w = self.sealed(d,p)
        self.assertEqual(w.deliver(2,"ok")["wire_entry"]["J1"]["status"],"PASS_2D")
        w = self.sealed(d,p)
        p["poses"]["J1"][2] = 180
        with self.assertRaisesRegex(ValueError,"readback mismatch"):
            w.deliver(2,"changed")
        d["items"]["J1"]["fp"] = "TerminalBlock:other"
        w = self.sealed(d,p)
        self.assertEqual(w.deliver(2,"unverified")["release"],"CANDIDATE_ONLY")
        w = self.sealed(d,p)
        save(w.root/"mesh/readback.json",{})
        with self.assertRaisesRegex(ValueError,"unbound"):
            w.deliver(2,"stale")
