"""Runs only in KiCad Python. Rebuild and verify a branch from an immutable clean input."""
import sys, json, math, csv, os, subprocess, hashlib, shutil
from pathlib import Path
from collections import defaultdict, Counter
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from layoutcraft.patch_board import facts, refill, point, polygons, place, k, pad_name
from layoutcraft.unified.clearance import local_mm

root = Path.cwd()
profile = json.loads(Path("profile.json").read_text())
source = next(Path("input").resolve().glob("*.kicad_pcb"))
cli = os.environ["KC"]


def sha(s):
    return hashlib.sha256(s).hexdigest()


def fixed(p):
    # Ignore only top-level routed objects and zone fill caches in canonical KiCad text.
    skip = None
    buf = []
    for s in p.read_bytes().splitlines(keepends=True):
        if skip:
            if s == skip:
                skip = None
        elif s in (b'\t(segment\n', b'\t(via\n'):
            skip = b'\t)\n'
        elif s == b'\t\t(filled_polygon\n':
            skip = b'\t\t)\n'
        else:
            buf.append(s)
    assert not skip
    return sha(b''.join(buf))


def write(p, obj):
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def inventory(board):
    dev = board.FindFootprintByReference(profile["mcu"]["ref"])
    assert dev and dev.GetLayer() == k.F_Cu
    return dict(center=point(dev.GetPosition()), angle=dev.GetOrientationDegrees(),
                size=profile["mcu"]["size_mm"])


def audit(folder):
    out = Path(folder).resolve()
    dest = out / source.name
    base = dest == source
    assert sha(source.read_bytes()) == profile["input_sha256"]
    board = k.LoadBoard(str(source))
    assert len(board.GetTracks()) == 0 and board.GetCopperLayerCount() == 2
    if not base:
        for f in source.parent.iterdir():
            if f.suffix in (".kicad_pro", ".kicad_sch", ".kicad_dru"):
                shutil.copyfile(f, out / f.name)
        for net, routes in json.loads((out / "tracks.json").read_text()).items():
            assert board.FindNet(net)
            place(board, net, routes)
        refill(board)
        k.SaveBoard(str(dest), board)
        shutil.copyfile(source.with_suffix(".kicad_pro"), dest.with_suffix(".kicad_pro"))
    subprocess.run([cli, "pcb", "drc", "--refill-zones", "--all-track-errors",
                    "--format", "json", "-o", out / "check.json", dest],
                   check=True, capture_output=True, timeout=100)
    d = json.loads((out / "check.json").read_text())
    b = k.LoadBoard(str(dest))
    refill(b)
    g = facts(b, "", base)
    body = inventory(b)
    if base:
        # Use inscribed copper for the impossibility witness, circumscribed for routing.
        g["body"] = body
        g["inner_pads"] = []
        g["clearances"] = {}
        for fp in b.GetFootprints():
            for pad in fp.Pads():
                # A logical pad may have multiple physical copies. Use the
                # largest required clearance for all its shapes.
                ref = pad_name(pad)
                g["clearances"][ref] = max(g["clearances"].get(ref, 0), local_mm(pad))
                if pad.IsOnLayer(k.F_Cu):
                    s = k.SHAPE_POLY_SET()
                    pad.TransformShapeToPolygon(s, k.F_Cu, 0, 1000, k.ERROR_INSIDE)
                    g["inner_pads"].append([pad.GetNetname(),fp.GetReference()+"."+pad.GetNumber(),polygons(s)])
        write(root / "blank.json", g)
    write(out / "physical.json", g["physical"])
    nets = {}
    for name, nodes in g["physical"].items():
        groups = set(map(tuple, nodes.values()))
        nets[name] = dict(physical=len(nodes), groups=len(groups),
                          pins=len(g["groups"][name]), terminals=sorted(g["groups"][name]))
    multi = {name: row for name, row in nets.items() if row["pins"] > 1}
    with (out / "nets.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        w = csv.writer(stream)
        w.writerow(["网络","逻辑引脚","物理焊盘","连通组","端点"])
        for n, row in sorted(multi.items()):
            w.writerow([n,row["pins"],row["physical"],row["groups"]," ".join(row["terminals"])])
    copper = defaultdict(list)
    bad_vias = []
    vias = 0
    for tr in b.GetTracks():
        via = isinstance(tr, k.PCB_VIA)
        l = 2 if via else (k.F_Cu, k.B_Cu).index(tr.GetLayer())
        u, v = point(tr.GetStart()), point(tr.GetEnd())
        width = (tr.GetWidth(k.F_Cu) if via else tr.GetWidth())/1e6
        copper[tr.GetNetname()].append([l,u,v,width,tr.GetDrillValue()/1e6 if via else 0])
        if via:
            vias += 1
            x,y = [a-b for a,b in zip(u,body["center"])]
            r = math.radians(body["angle"])
            a, b1 = math.cos(r), math.sin(r)
            dx = max(0,abs(x*a-y*b1)-body["size"][0]/2)
            dy = max(0,abs(x*b1+y*a)-body["size"][1]/2)
            if math.hypot(dx,dy) <= width/2:
                bad_vias.append([tr.GetNetname(),u])
    pours = [[n,l,pg] for n,rows in g["pours"].items() for l,pg in rows]
    write(out/"check-copper.json",dict(tracks=copper,pours=pours))
    def sig(violations):
        return Counter((v["severity"],v["type"],tuple(sorted(t["uuid"] for t in v["items"]))) for v in violations)
    delta = sig(d["violations"]) - sig(json.loads((source.parent/"check.json").read_text())["violations"])
    errors = sum(v["severity"]=="error" for v in d["violations"])
    old = json.loads((source.parent/"physical.json").read_text())
    assert {n:set(x) for n,x in old.items()} == {n:set(x) for n,x in g["physical"].items()}
    lost = sum(len(set(links)-set(g["physical"][net][u])) for net,pins in old.items() for u,links in pins.items())//2
    missing = {n:r["groups"]-1 for n,r in multi.items() if r["groups"]!=1}
    summary = dict(sha256=sha(dest.read_bytes()),kicad=d["kicad_version"],
                   fixed_sha256=fixed(dest), same_fixed=fixed(source)==fixed(dest),
                   footprints=len(b.GetFootprints()), physical=sum(r["physical"] for r in nets.values()),
                   multi=len(multi), connected=len(multi)-len(missing),missing=missing,lost_pairs=lost,
                   opens=len(d["unconnected_items"]), errors=errors,warnings=len(d["violations"])-errors,
                   added_errors=sum(c for (s,_,_),c in delta.items() if s=="error"),
                   added_warnings=sum(c for (s,_,_),c in delta.items() if s!="error"),
                   new=[(s,t,ids,c) for (s,t,ids),c in delta.items()],
                   body_vias=bad_vias, top_only_breaks=sum(l!=0 for n in profile["top_only"] for l,*_ in copper.get(n,[])),
                   vias=vias, tracks=len(b.GetTracks())-vias,
                   length_mm=round(sum(math.dist(u,v) for ts in copper.values() for _,u,v,*_ in ts),5))
    write(out/"status.json",summary)
    print(folder,summary["connected"],summary["opens"],errors,summary["added_errors"],summary["same_fixed"],flush=True)


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        audit(arg)
