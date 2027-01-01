"""Regression checks independent of the public PCBench layouts."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from layoutcraft.unified import twolayer as router
from layoutcraft.unified.two_grid import prepare, radii


def rect(x, y, w, h):
    return [[[[x, y], [x + w, y], [x + w, y + h], [x, y + h]]]]


class GridTest(unittest.TestCase):
    def test_radii(self):
        self.assertAlmostEqual(radii(True, 0.60)[0], 0.674)
        self.assertAlmostEqual(radii(True, 0.60)[1], 0.884)
        self.assertAlmostEqual(radii(True, 0.07874)[0], 0.404)
        self.assertAlmostEqual(radii(True, 0)[1], 0.654)
        self.assertAlmostEqual(radii(False, 0.07874)[0], 0.274)
        self.assertAlmostEqual(radii(False, 0.6)[1], 0.884)

    def grid(self, d, hole, clearance):
        geometry = dict(
            outline=rect(0, 0, 10, 10),
            pins={"sig": {"A": ["A"], "B": ["B"]}},
            clearances={"H": clearance},
            items=[
                ["pad", 0, "sig", "A", rect(1, 3, 4, 4)],
                ["pad", 0, "sig", "B", rect(7, 3, 1, 1)],
                ["hole", -1, "", "H", hole],
            ],
        )
        router.write(d / "geometry.json", geometry)
        prepare(d)
        return np.fromfile(d / "fixed.bin", dtype=np.int16).reshape(3, 241, 241)

    def test_local_hole_on_both_layers_and_via_plane(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            small = self.grid(d, rect(6, 6, 0.2, 0.2), 0)
            large = self.grid(d, rect(6, 6, 0.2, 0.2), 0.6)
            # Two trace centres 0.5 mm from hole, via centre 0.8 mm.
            for layer in [0, 1]:
                self.assertEqual(small[layer, 142, 130], 0)
                self.assertEqual(large[layer, 142, 130], -1)
            self.assertEqual(small[2, 142, 160], 0)
            self.assertEqual(large[2, 142, 160], -1)

    def test_off_centre_and_blocked_pad(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            self.grid(d, rect(2.4, 4.4, 1.2, 1.2), 0.6)
            _, x, y, _ = router.read(d / "pins.json")[0][1][0]
            self.assertGreater(max(abs(x - 80), abs(y - 120)), 12)
            with self.assertRaisesRegex(ValueError, "No legal contact"):
                self.grid(d, rect(1, 3, 4, 4), 0.6)

    def test_existing_rules_are_never_discarded(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            (d / "pcb.kicad_dru").touch()
            with self.assertRaisesRegex(ValueError, "without custom rules"):
                router.inspect(d / "pcb.kicad_pcb", d / "in")
            self.assertFalse((d / "in").exists())


class SelectionTest(unittest.TestCase):
    def select(self, rows):
        def verify(action, folder, src, check):
            valid, connected, opens, vias = rows[check.name]
            router.write(
                check / "result.json",
                dict(
                    valid=valid,
                    connected=connected,
                    opens=opens,
                    success=valid and not opens,
                    vias=vias,
                    mm=5,
                ),
            )
            for f in ["board.kicad_pcb", "board.kicad_pro", "drc.json", "readback.json"]:
                (check / f).write_text(check.name)

        with tempfile.TemporaryDirectory() as temp, patch.object(router, "worker", verify):
            d = Path(temp)
            for key in rows:
                (d / (key + ".txt")).write_text(key)
            job = router.validate(d, d, dict(choices=list(rows)))
            self.assertEqual((d / "candidate").exists(), job["winner"] is not None)
            return job["status"], job["winner"]

    def test_reject_polish_then_fall_back(self):
        self.assertEqual(
            self.select({"polished": (False, 4, 0, 1), "paths": (True, 4, 0, 3)}), (0, "paths")
        )
        self.assertEqual(self.select({"polished": (False, 4, 0, 0)}), (2, None))

    def test_forest_is_partial(self):
        self.assertEqual(
            self.select({"extended": (True, 3, 1, 5), "paths": (True, 3, 2, 2)}), (3, "extended")
        )
        self.assertEqual(
            self.select({"extended": (True, 2, 3, 1), "paths": (True, 3, 2, 2)}), (3, "paths")
        )

    def test_native_constraints(self):
        cpp = r"""
#include "data.hpp"
#include "select.hpp"
#include "grow.hpp"
#include "detect.hpp"
#include "replay.hpp"
#include "memory.hpp"
#include "negotiate.hpp"
#include "refine.hpp"
int main(){
 assert(refine::improves(3,50,2,55,5));
 assert(!refine::improves(3,50,2,56,8));
 assert(!refine::improves(2,10,1,14,10));
 assert(!refine::improves(2,20,1,22,1));
 assert(!refine::improves(2,20,2,18,10));
 W=H=32; N=W*H; NN=2*N;
 int dirs[]={1,-1,W,-W,W+1,W-1,-W-1,-W+1};
 copy(dirs,dirs+8,moves);
 board.resize(3*N);
 for(int v=0;v<3*N;v++)board[v].fixed=-1;
 for(int x=7;x<=24;++x)for(int side:{0,N})board[16*W+x+side].fixed=0;
 Net n;n.id=1;n.front=0;n.pins={{7,16,1},{24,16,2}};
 assert(splitOnFixedGrid(n));
 int middle=16*W+16;
 board[NN+middle].fixed=0;
 assert(!splitOnFixedGrid(n));
 board[NN+middle].fixed=-1;
 n.pins.push_back({16,16,3});
 assert(!splitOnFixedGrid(n));
 board[N+middle+1].fixed=2;
 assert(splitOnFixedGrid(n));
}
"""
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(
                [
                    "clang++",
                    "-std=c++17",
                    "-I",
                    router.SRC / "native",
                    "-x",
                    "c++",
                    "-",
                    "-o",
                    "test",
                ],
                input=cpp,
                text=True,
                check=True,
                cwd=d,
            )
            subprocess.run(["./test"], cwd=d, check=True)
