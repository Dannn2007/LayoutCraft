"""Isolated KiCad Python worker for the uniform two-layer routing profile."""

import hashlib
from pathlib import Path
import os
import shutil
import subprocess
import sys
import time
from collections import Counter

if not __debug__:
    raise RuntimeError("Run with assertions enabled")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from layoutcraft.patch_board import k, polygons, place, refill, point, LAYERS  # noqa: E402
from layoutcraft.unified.acceptance import read, write  # noqa: E402
from layoutcraft.unified.clearance import local_mm  # noqa: E402

KC = os.environ.get("KICAD_CLI", "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")


def sha(f):
    return hashlib.sha256(Path(f).read_bytes()).hexdigest()


def drc(folder):
    out = folder / "drc.json"
    subprocess.run(
        [
            KC,
            "pcb",
            "drc",
            "--refill-zones",
            "--all-track-errors",
            "--severity-all",
            "--format",
            "json",
            "-o",
            out,
            folder / "board.kicad_pcb",
        ],
        check=True,
        timeout=50,
        capture_output=True,
    )
    return read(out)


def project():
    rules = dict(
        max_error=0.005,
        min_clearance=0.2,
        min_track_width=0.14,
        min_via_diameter=0.56,
        min_via_annular_width=0.13,
        min_through_hole_diameter=0.30,
        min_hole_clearance=0.33,
        min_hole_to_hole=0.5,
        min_copper_edge_clearance=0.35,
    )
    nc = dict(
        name="Default",
        clearance=0.2,
        track_width=0.14,
        via_diameter=0.56,
        via_drill=0.30,
        microvia_diameter=0.3,
        microvia_drill=0.1,
        diff_pair_gap=0.25,
        diff_pair_width=0.2,
        diff_pair_via_gap=0.25,
    )
    return dict(
        board=dict(design_settings=dict(rules=rules, meta=dict(version=2))),
        meta=dict(filename="board.kicad_pro", version=1),
        net_settings=dict(classes=[nc], meta=dict(version=3), netclass_patterns=[]),
    )


def pads(b):
    for fp in b.GetFootprints():
        for p in fp.Pads():
            yield p


def pid(p):
    return p.m_Uuid.AsString()


def physical(b):
    refill(b)
    c = b.GetConnectivity()
    groups = {}
    for p in pads(b):
        n = p.GetNetname()
        if not n or not p.GetNumber():
            continue
        g = frozenset(
            [pid(p)]
            + [
                pid(q)
                for q in c.GetConnectedItems(p)
                if isinstance(q, k.PAD) and q.GetNetname() == n and q.GetNumber()
            ]
        )
        groups.setdefault(n, {})[pid(p)] = sorted(g)
    return groups


def state(b):
    return sorted(
        [
            [
                f.GetReference(),
                point(f.GetPosition()),
                f.GetOrientationDegrees(),
                f.GetLayer(),
                sorted(
                    [
                        [
                            p.GetNumber(),
                            p.GetNetname(),
                            point(p.GetPosition()),
                            point(p.GetSize()),
                            p.GetOrientationDegrees(),
                            p.GetLayerSet().FmtHex(),
                            point(p.GetDrillSize()),
                            int(p.GetShape()),
                        ]
                        for p in f.Pads()
                    ]
                ),
            ]
            for f in b.GetFootprints()
        ]
    )


def geom(b):
    outline = k.SHAPE_POLY_SET()
    assert b.GetBoardPolygonOutlines(outline, False)
    items = []
    for fp in b.GetFootprints():
        assert not len(fp.Zones()), "fp zones"
        for p in fp.Pads():
            n = p.GetNetname()
            if n and not p.GetNumber():
                raise ValueError("unnumbered electrical pad")
            if max(p.GetDrillSize()):
                h = k.SHAPE_POLY_SET()
                p.TransformHoleToPolygon(h, 0, 1000, k.ERROR_OUTSIDE)
                items.append(["hole", -1, n, pid(p), polygons(h)])
            for i, layer in enumerate(LAYERS):
                if p.IsOnLayer(layer):
                    shape = k.SHAPE_POLY_SET()
                    p.TransformShapeToPolygon(shape, layer, 0, 1000, k.ERROR_OUTSIDE)
                    items.append(["pad", i, n, pid(p), polygons(shape)])
        for g in fp.GraphicalItems():
            assert g.GetLayer() not in LAYERS, "fp copper"
    for d in b.GetDrawings():
        assert d.GetLayer() not in LAYERS, "board copper"
    clearances = {}
    for fp in b.GetFootprints():
        for p in fp.Pads():
            key = pid(p)
            if key in clearances:
                raise ValueError("Repeated pad UUID")
            clearances[key] = local_mm(p)
    return dict(
        items=items,
        outline=polygons(outline),
        pins=physical(b),
        state=state(b),
        clearances=clearances,
    )


def extract(c):
    f = c / "board.kicad_pcb"
    pro = f.with_suffix(".kicad_pro")
    settings = read(pro)
    settings.get("meta", {})["filename"] = pro.name
    if settings != project():
        raise ValueError("Unsupported project. Expected the uniform LC2L profile.")
    b = k.LoadBoard(str(f))
    if not b or b.GetCopperLayerCount() != 2 or b.Zones() or b.GetTracks():
        raise ValueError("Expected two copper layers, no tracks, vias or zones")
    ref = c / "reference"
    ref.mkdir()
    k.SaveBoard(str(ref / f.name), b)
    write(c / "geometry.json", geom(b))
    drc(c)


def constant(f):
    # Freeze the order of everything except top level footprints. No tolerance.
    rest = []
    fps = []
    current = None
    for line in Path(f).read_bytes().splitlines(keepends=True):
        if current is not None:
            current.append(line)
            if line.rstrip(b"\r\n") == b"\t)":
                if current[0].startswith(b"\t(footprint "):
                    fps.append(hashlib.sha256(b"".join(current)).digest())
                current = None
        elif line.startswith(b"\t(footprint ") or line.rstrip(b"\r\n") in (
            b"\t(segment",
            b"\t(via",
            b"\t(arc",
        ):
            current = [line]
        else:
            rest.append(line)
    assert current is None and fps
    return hashlib.sha256(b"".join(rest)).hexdigest(), tuple(sorted(fps))


def convert(c, src):
    grid = read(c / "frame.json")
    w = grid["w"]
    N = w * grid["h"]
    names = [r[0] for r in read(c / "pins.json")]

    def xy(u):
        return [round(grid["x"] + u % w * 0.05, 6), round(grid["y"] + u % N // w * 0.05, 6)]

    lines = {}
    for row in src.read_text().splitlines():
        idx, *path = map(int, row.split())
        if not 1 <= idx <= len(names) or len(path) < 2:
            raise ValueError("Invalid route net or path")
        for u, v in zip(path, path[1:]):
            if not (0 <= u < 2 * N and 0 <= v < 2 * N):
                raise ValueError("Path outside the board grid")
            if u // N != v // N:
                if abs(u - v) != N:
                    raise ValueError("Via must be vertical")
            elif max(abs(u % w - v % w), abs(u % N // w - v % N // w)) != 1:
                raise ValueError("Non-adjacent grid points")
        name = names[idx - 1]
        out = lines.setdefault(name, [])
        a = 0
        while a + 1 < len(path):
            b = a + 1
            while b + 1 < len(path) and path[b + 1] - path[b] == path[a + 1] - path[a]:
                b += 1
            u, v = path[a], path[b]
            assert 0 <= u < 2 * N and 0 <= v < 2 * N
            if u // N != v // N:
                assert abs(u - v) == N
                out.append([2, xy(u), xy(u), 0.56, 0.30])
            else:
                out.append([u // N, xy(u), xy(v), 0.14, 0])
            a = b
    return lines


def sig(v):
    return Counter(
        (x["severity"], x["type"], tuple(sorted(p["uuid"] for p in x["items"])))
        for x in v["violations"]
    )


def judge(c, src, d):
    t = time.monotonic()
    i = c.parent.name
    f = d / "board.kicad_pcb"
    pro = d / "board.kicad_pro"
    g = read(c / "geometry.json")
    b = k.LoadBoard(str(c / f.name))
    assert not b.GetTracks()
    for n, paths in convert(c, src).items():
        assert b.FindNet(n)
        place(b, n, paths)
    k.SaveBoard(str(f), b)
    shutil.copyfile(c / pro.name, pro)
    a = k.LoadBoard(str(f))
    same = state(a) == g["state"] and a.GetCopperLayerCount() == 2 and not a.Zones()
    same_fixed = constant(f) == constant(c / "reference" / f.name)
    links = physical(a)
    assert {n: set(v) for n, v in g["pins"].items()} == {n: set(v) for n, v in links.items()}
    missed = {}
    lost = 0
    multi = 0
    for name, p in links.items():
        if len(p) < 2:
            continue
        multi += 1
        n = len(set(tuple(z) for z in p.values()))
        if n > 1:
            missed[name] = n - 1
        lost += sum(len(set(g["pins"][name][v]) - set(z)) for v, z in p.items()) // 2
    wires = []
    vias = []
    wrong = []
    for tr in a.GetTracks():
        if isinstance(tr, k.PCB_VIA):
            width = tr.GetWidth(k.F_Cu)
            drill = tr.GetDrillValue()
            if (width, drill) != (560000, 300000):
                wrong.append([width, drill])
            vias.append([tr.GetNetname(), point(tr.GetPosition()), width, drill])
        else:
            width = tr.GetWidth()
            if width != 140000:
                wrong.append([width])
            wires.append(
                [
                    tr.GetNetname(),
                    tr.GetLayer(),
                    point(tr.GetStart()),
                    point(tr.GetEnd()),
                    width,
                    tr.GetLength() / 1e6,
                ]
            )
    write(d / "readback.json", dict(links=links, wires=wires, vias=vias, wrong=wrong))
    import_secs = time.monotonic() - t
    v = drc(d)
    delta = sig(v) - sig(read(c / "drc.json"))
    errors = Counter()
    warnings = Counter()
    for (s, knd, item), count in delta.items():
        (errors if s == "error" else warnings)[knd] += count
    opens = len(v["unconnected_items"])
    total = sum(x["severity"] == "error" for x in v["violations"])
    valid = (
        same
        and same_fixed
        and not errors
        and not wrong
        and not lost
        and sha(pro) == sha(c / pro.name)
    )
    complete = not missed and not opens
    report = dict(
        board=i,
        file=sha(src),
        sha=sha(f),
        fixed=same_fixed,
        placement=same,
        errors=total,
        new_errors=dict(errors),
        new_warnings=dict(warnings),
        wrong=len(wrong),
        lost=lost,
        opens=opens,
        missing=missed,
        connected=multi - len(missed),
        nets=multi,
        valid=valid,
        complete=complete,
        success=valid and complete,
        zero=valid and complete and not total,
        mm=sum(w[-1] for w in wires),
        vias=len(vias),
        segments=len(wires),
        import_secs=import_secs,
        judge_secs=time.monotonic() - t,
    )
    report["base_errors"] = sum(
        x["severity"] == "error" for x in read(c / "drc.json")["violations"]
    )
    write(d / "result.json", report)


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        extract(Path(sys.argv[2]))
    elif sys.argv[1] == "verify":
        judge(*map(Path, sys.argv[2:]))
    else:
        raise ValueError("Unknown action")
