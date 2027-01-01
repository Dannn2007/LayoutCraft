"""Two bounded host calls. Expand model-selected terminals on a frozen, routed witness."""
from pathlib import Path
import sys
from ....project import digest, nm, save, sha
from .. import board as io
from ..__main__ import execute, preflight
from ..field import measure
from .check import audit, edits
from .experiment import assemble
from .geometry import items
from .library import canonical
from .rails import upgrade
from .solver import optimize
from .window import variants

GRIDS = (50000, 40000, 30000)


def catalog(b, policy):
    """IDs refer to this snapshot only. Every physical pad remains separately addressable."""
    tracks, points = {}, {}
    for i, pad in enumerate(b["pads"]):
        if pad["net"]:
            points[f"p{i}"] = dict(pin=pad["ref"]+"."+pad["pin"], net=pad["net"],
                                  at=pad["at"], layers=[z for z in b["layers"] if pad["shapes"].get(z)])
    for i, t in enumerate(items(b)):
        tag = f"v{i}" if "at" in t else f"t{i}"
        tracks[tag] = dict(net=t["net"], width=t["width"],
                           frozen=t["locked"] or t["net"] in policy["preserve"])
        if "at" in t:
            points[tag] = dict(net=t["net"], at=t["at"], layers=b["layers"])
        else:
            for side in ("a","b"):
                points[tag+"."+side] = dict(net=t["net"], at=t[side], layers=[t["layer"]],width=t["width"])
    return dict(units="nm", copper=tracks, points=points)


def template(b, policy, plan):
    """Resolve symbolic anchors, never accept caller-defined nets, file paths or search grids."""
    index = catalog(b, policy)
    points = index["points"]
    rows = dict(zip(index["copper"], items(b)))
    if set(plan)-{"path","idea","remove","vias","links","guides"}:
        raise ValueError("Unknown local plan fields")
    remove, vias, links = (plan.get(k, []) for k in ("remove","vias","links"))
    if not all(isinstance(a,list) for a in (remove,vias,links)) or not (links or vias):
        raise ValueError("Expected links or vias")
    if len(remove)>256 or len(links)>64 or len(vias)>32 or len(set(remove))!=len(remove):
        raise ValueError("Invalid local scope")
    if any(index["copper"][k]["frozen"] for k in remove):
        raise ValueError("Frozen copper")
    added, requests = [], []
    layers = b["layers"]
    guides=plan.get("guides",[])
    if not isinstance(guides,list) or len(guides)>32:
        raise ValueError("Invalid waypoints")
    for i,(anchor,dx,dy,face) in enumerate(guides):
        if face not in layers:raise ValueError("Unknown face")
        src=points[anchor]
        xy=[x+nm(d) for x,d in zip(src["at"],(dx,dy))]
        points[f"g{i}"]=dict(net=src["net"],at=xy,layers=[face])
    for i,(anchor,dx,dy) in enumerate(vias):
        src = points[anchor]
        n = src["net"]
        if n in policy["preserve"] or n in policy["same_face"]:
            raise ValueError("No via allowed for "+n)
        xy = [x+nm(d) for x,d in zip(src["at"],(dx,dy))]
        points[f"x{i}"] = dict(net=n,at=xy,layers=layers)
        added.append(dict(net=n,at=xy,width=560000,drill=300000))
    for link in links:
        if not isinstance(link,list) or not 2<=len(link)<=4:
            raise ValueError("Expected [from,to,face?,width_mm?]")
        a,c = (points[k] for k in link[:2])
        n = a["net"]
        if c["net"]!=n or n in policy["preserve"]:
            raise ValueError("Cross-net or protected link")
        side = link[2] if len(link)>2 else None
        common = [z for z in a["layers"] if z in c["layers"]]
        if side is not None and side not in common:
            raise ValueError("Anchor not on requested face")
        faces = [side or (common or t["layers"])[0] for t in (a,c)]
        if n in policy["same_face"] and faces!=[layers[0]]*2:
            raise ValueError("Top-only link")
        floor = 260000 if n in policy["supply"] else 130000
        width = nm(link[3]) if len(link)==4 else max(floor,a.get("width",0),c.get("width",0))
        if not floor<=width<=10000000:
            raise ValueError("Unsupported local width")
        start,end = [t["at"]+[layers.index(z)] for t,z in zip((a,c),faces)]
        if start==end or max(abs(x-y) for x,y in zip(start[:2],end[:2]))>50000000:
            raise ValueError("Expected a local link")
        requests.append(dict(net=n,a=start,c=end,w=width,origin=a["at"],stay=side is not None))
    return dict(remove=[rows[k] for k in remove],add=added,requests=requests)


def prepare(root, req, p):
    src = root.parent/"input.kicad_pcb"
    d = root/"construction"
    base = d/"baseline"
    if req["open"]:
        # A failed construction is evidence, not a veto on a designer's own topology.
        code = execute(src,root/"policy.json",d,req["seed"])
        work = base if code else (d/io.read(d/"result.json")["selected"]).parent
    else:
        # Already connected: never destroy good copper just to obtain a routing witness.
        preflight(src,p)
        work = base
        io.clone(src,work)
        b = io.load(work)
        if b["layers"]!=["F.Cu","B.Cu"] or any(t["arc"] for t in b["tracks"]):
            raise ValueError("Unsupported stack or arc")
        if io.drc(work)["unconnected_items"] or io.continuity(work)[1]:
            raise ValueError("Disconnected snapshot")
    if io.sha(io.pcb(base))!=req["parent"]:
        raise ValueError("Different baseline")
    b = io.read(work/"board.json")
    before = io.read(base/"board.json")
    nets = {t["net"] for t in before["pads"]}
    if not set(p["preserve"]+p["same_face"]+p["supply"])<=nets:
        raise ValueError("Unknown protection net")
    for step in GRIDS:
        file = base/f"r{step}.json"
        if not file.exists():
            io.write(file,measure(before,p,step)[0])
        if any(not v for v in io.read(file).values()):
            raise ValueError("Disconnected protection pair")
    witness = dict(board=io.sha(io.pcb(work)),geometry=sha(work/"board.json"),
                   request=digest(req),directory=str(work.relative_to(root)))
    save(root/"witness.json",witness)
    view = dict(token=digest(witness),policy=p,**catalog(b,p))
    view["splits"]=io.continuity(work)[1]
    if req["open"] and work==base:
        view["construction"]=io.read(d/"result.json")
        regions=d/"route-01"/"regions.json"
    else:regions = work.parent/"regions.json"
    if regions.is_file():view["regions"]=io.read(regions)
    view["original_mohm"]=io.read(base/"r50000.json")
    view["witness_mohm"]=io.read(work/"r50000.json")
    save(root/"anchors.json",view)
    return dict(status="READY",token=view["token"],board=witness["board"],
                still_open=bool(req["open"] and work==base))


def finish(root, req, p):
    binding = io.read(root/"witness.json")
    work = root/binding["directory"]
    base = root/"construction"/"baseline"
    reply = io.read(root/"plans.json")
    if (binding["request"]!=digest(req) or digest(binding)!=reply["token"]
            or sha(work/"board.json")!=binding["geometry"] or io.sha(io.pcb(work))!=binding["board"]
            or io.sha(io.pcb(base))!=req["parent"]):
        raise ValueError("Stale construction")
    b,o = io.read(work/"board.json"),io.read(base/"board.json")
    seen = {canonical(items(o))}
    history, pool = [], []

    def record(folder, result, label):
        row = dict(origin=label,accepted=result["accept"],opens=result["opens"],
                   parity=result["parity"],blocked=[k for k in ("frozen","project","power","same_face","width")
                                                   if not result[k]],
                   new=result["new"][:5],fail=result["fail"],lost=result["lost"],
                   splits=result["splits"],clusters=result["geometry"]["clusters"][:3])
        if result["accept"]:
            current = io.read(folder/"board.json")
            geometry = canonical(items(current))
            if geometry in seen:
                row.update(accepted=False,duplicate=True)
            else:
                seen.add(geometry)
                row.update(board=result["board"],pcb=str(io.pcb(folder).relative_to(root)),
                           planes=result["planes"],mohm={k:io.read(folder/f"r{k}.json") for k in GRIDS})
        history.append(row)

    if work!=base:
        record(work,audit(base,work,p,GRIDS),"construction")
    for i,plan in enumerate(reply["alternatives"]):
        label = f"local-{i}"
        folder = root/label
        folder.mkdir()
        try:
            spec = template(b,p,plan)
            save(folder/"template.json",dict(spec,sha=req["parent"],witness=binding["board"]))
            for trial in variants(o,b,p,spec,assemble,folder):
                dest = folder/"direct"
                io.patch(base,dest,edits(o,trial))
                result = audit(base,dest,p,GRIDS)
                record(dest,result,label)
                pool.append(trial)
        except Exception as exc:
            history.append(dict(origin=label,error=str(exc)[:220]))
    # The joint master can recombine whole nets. It never replaces the direct trials.
    try:
        target = io.read(base/"r50000.json")
        # If global construction failed, a new direct trial must supply the witness.
        if req["open"] and work==base:
            good = next((v for v in history if v.get("accepted")),None)
            if not good:raise ValueError("No connected witness. Revisit open terminals or placement.")
            b=io.read((root/good["pcb"]).parent/"board.json")
        upgraded = [upgrade(t,o,p,target) for t in [b,*pool]]
        result = optimize(base,upgraded[0],root/"eco",p,[b,*pool,*upgraded[1:]],rounds=3)
        for choice in result["history"]:
            if choice["ok"]:
                dest=root/"eco"/choice["path"]
                record(dest,io.read(dest/"accept.json"),"joint/"+choice["path"])
        if not result["best"]:
            history.append(dict(origin="joint",error="No accepted assignment",
                                failures=[r["fail"] for r in result["history"]]))
    except Exception as exc:
        history.append(dict(origin="joint",error=str(exc)[:220]))
    return dict(status="REVIEW",history=history,baseline={k:io.read(base/f"r{k}.json") for k in GRIDS})


if __name__=="__main__":
    root = Path(sys.argv[1])
    action = sys.argv[2]
    req = io.read(root/"request.json")
    if sha(root.parent/"input.kicad_pcb")!=req["parent"] or sha(root.parent/"input.kicad_pro")!=req["process"]:
        raise ValueError("Stale project")
    save(root/"policy.json",req["policy"])
    try:
        result = {"prepare":prepare,"finish":finish}[action](root,req,req["policy"])
    except Exception as exc:
        result = dict(status="UNVERIFIED",error=type(exc).__name__,reason=str(exc)[:240])
    save(root/(action+".json"),result)
