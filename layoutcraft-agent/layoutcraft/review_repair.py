"""Plan immutable, net-granular branches from real copper. No placement decisions."""
from collections import defaultdict
from math import isfinite
from . import coupled, geometry, incremental, mcu_rules, router, pdn
from .project import digest


def transform(old,refs,pivot,dx,dy,turn,tweaks):
    def valid(x,y,a):
        if not all(type(t) in (int,float) and isfinite(t) for t in (x,y,a)) or a not in (0,90,180,270):
            raise ValueError("Use finite mm and CCW 0/90/180/270")
    valid(dx,dy,turn)
    group=set(refs)
    if not group or len(group)!=len(refs) or group-set(old) or pivot not in group or set(tweaks)-group:
        raise ValueError("Use unique known members, a member pivot, and member-only tweaks")
    x0,y0,_=old[pivot]
    result={}
    for ref in sorted(group):
        x,y,a=old[ref]
        x,y=x-x0,y-y0
        for _ in range(int(turn)//90):
            x,y=y,-x
        u,v,b=tweaks.get(ref,[0,0,0])
        valid(u,v,b)
        result[ref]=[x0+x+dx+u,y0+y+dy+v,int(a+turn+b)%360]
    return result


def signatures(wire):
    """Net -> multiset hash, insensitive to KiCad record order and segment direction."""
    rows=defaultdict(list)
    for n,z,a,b,w in wire["tracks"]:
        rows[n].append(("t",z,*sorted((tuple(a),tuple(b))),w))
    for n,p in wire["vias"]:
        rows[n].append(("v",tuple(p)))
    return {n:digest(sorted(items)) for n,items in rows.items()}


def check(plan,wire):
    now=signatures(wire)
    bad=sorted(n for n,h in plan["locked"].items() if now.get(n)!=h)
    if bad:
        raise ValueError("Retained copper changed: "+str(bad))
    return dict(source=plan["source"],retained=len(plan["locked"]),retained_sha256=digest(plan["locked"]),
                removed=sorted(plan["reasons"]),moved=plan["moved"])


def plan(d,old,new,job,wire,completed,release):
    complete=set(completed)
    wanted={n for n,pads in d["nets"].items() if len(pads)>1 or n in d["c"]["planes"]}
    hashes=signatures(wire)
    if len(complete)!=len(completed) or complete-wanted or set(hashes)-complete:
        raise ValueError("Inconsistent checkpoint coverage")
    # Some plane connections consist only of through pads on an inner plane.
    if complete-set(hashes)-set(d["c"]["planes"]):
        raise ValueError("Missing routed copper")
    if set(release)-complete or len(release)!=len(set(release)):
        raise ValueError("Release only previously completed nets, once each")
    moving={r for r,v in old["poses"].items() if v!=new["poses"][r]}
    reasons=defaultdict(list)
    for n in release:
        reasons[n].append("requested")
    if moving:
        for n in sorted(complete):
            on=sorted({r for r,pin in d["nets"][n]} & moving)
            if on:
                reasons[n].append("moved pads: "+",".join(on))
        pads=list(geometry.pads(d,new["poses"]))
        for q in pads:
            q["copper"]=router.pad_geometry(q,new["poses"][q["ref"]])
        tracks,vias=incremental.affected(d,pads,moving,wire)
        for n in sorted(set(tracks)|set(vias)):
            reasons[n].append("new pad clearance")
        radius=d["c"]["via_nm"][0]/2
        for ref,(x,y,u,v) in mcu_rules.regions(d,new):
            if ref in moving:
                for n,(a,b) in wire["vias"]:
                    if max(x-a,0,a-u)**2+max(y-b,0,b-v)**2<=radius**2:
                        reasons[n].append("new body exclusion: "+ref)
        for n in {q["net"] for q in wire.get("local_zones",[])} & complete:
            reasons[n].append("recheck local pour after placement edit")
    for pairs in coupled.bundles(d):
        legs={n for pair in pairs for n in pair}
        if legs-(complete-set(reasons)):
            for n in sorted(legs & complete-set(reasons)):
                reasons[n].append("whole differential channel")
    keep=complete-set(reasons)
    if not keep.intersection(hashes):
        raise ValueError("No reusable tracks or vias. Use route for a full search")
    seed={n:([],[]) for n in completed if n in keep}
    for i,key in enumerate(("tracks","vias")):
        for row in wire[key]:
            if row[0] in keep:
                seed[row[0]][i].append(row)
    zones=[q for q in wire.get("local_zones",[]) if q["net"] in keep]
    report=dict(source=job,moved=sorted(moving),reasons=dict(reasons),previously_open=sorted(wanted-complete),
                search=sorted(wanted-keep),retained=sorted(keep),locked={n:h for n,h in hashes.items() if n in keep},
                local_zones_kept=len(zones),local_zones_removed=len(wire.get("local_zones",[]))-len(zones),
                scope="Tracks and via centers only. Zone fills, clearance and electrical effects require fresh review.")
    # Fill shapes depend on the whole board. Carry provenance, never a stale fill.
    power=wire.get("routing",{}).get("power") or wire.get("resume_power")
    intent=None
    if power:
        intent=dict(mode=power.get("mode","local"),pairs=[r for r in power["pairs"] if r["net"] in keep])
        if power.get("stitches",{}).get("net") in keep:
            intent["stitches"]=power["stitches"]
    if zones and not intent:
        raise ValueError("Local pours missing provenance")
    report["rebuild_pours"]=intent is not None
    return report,seed,intent


def refill(d,p,raw,intent):
    if not intent:
        return
    count=len(raw["vias"])
    initial=count-len(intent["pairs"])-len(intent.get("stitches",{}).get("points",[]))
    ledger=dict(**intent,removed=[],initial_vias=initial,final_vias=count,eliminated=0,before=digest(raw))
    raw["routing"]["power"]=ledger
    raw["local_zones"]=pdn.outlines(d,p,raw,intent["mode"])
    ledger["zone_count"]=len(raw["local_zones"])


def pad_probe(d,p,wire=None,net=None):
    """Matched zero-copper and checkpoint tests with the router's own pad entry rules."""
    from shapely import Point
    step=router.routing_step(d,p,100000)
    pads=list(geometry.pads(d,p["poses"]))
    groups=defaultdict(list)
    for q in pads:
        q["copper"]=router.pad_geometry(q,p["poses"][q["ref"]])
        n=q["net"]
        if n and (net is None or net==n) and len(d["nets"][n])>1 and q["copper"]:
            if n not in d["c"]["planes"] or not q["plated"]:
                groups[n].append(q)

    def test(space,q):
        space.hits.clear()
        try:
            starts=space.terminals(q)
        except router.NoRoute:
            return dict(start_faces=0,straight_exits=0,hits=dict(space.hits))
        if wire is None:
            return dict(start_faces=len(starts))
        count=0
        for x,y,z in starts:
            shape=q["copper"][z]
            for dx,dy in router.DIRECTIONS:
                # Sample the first point a half-width outside this pad, up to 3 mm.
                limit=int(3000000/(step*(dx*dx+dy*dy)**0.5))
                for i in range(1,limit+1):
                    node=x+i*dx,y+i*dy,z
                    if shape.distance(Point(space.xy(node)))>=space.width/2:
                        count+=int(space.free((x,y,z),node))
                        break
        return dict(start_faces=len(starts),straight_exits=count)

    rows=[]
    for n,group in groups.items():
        try:
            blank=router.Space(d,p,n,pads,[],[],step)
            live=router.Space(d,p,n,pads,[t for t in wire["tracks"] if t[0]!=n],
                              [v for v in wire["vias"] if v[0]!=n],step) if wire is not None else None
        except router.NoRoute as exc:
            rows.append(dict(net=n,reason=str(exc)))
            continue
        for q in group:
            empty=test(blank,q)
            if not live and empty["start_faces"]:
                continue
            row=dict(net=n,pad=q["ref"]+"."+q["pin"],width_nm=blank.width,without_traces=empty)
            if not empty["start_faces"]:
                # Include direct centerline-to-pad distances, independent of search hit order.
                pt=Point(q["x"],q["y"])
                row["nearby_pads_at_center_nm"]=[
                    [other["ref"]+"."+other["pin"],round(other["copper"][z].distance(pt)),round(margin)]
                    for other in pads if other["net"]!=n
                    for z in q["copper"].keys() & other["copper"].keys() & blank.faces
                    if other["copper"][z].distance(pt)<=(margin:=blank.width/2+router.npth_margin(other,blank.policy["pad_gap"])+1000)]
            if live:
                row["with_traces"]=test(live,q)
            rows.append(row)
    return dict(grid_nm=step,rows=rows,
                scope="Nominal policy, fixed pads and keepouts. Start faces and straight exits up to 3 mm only. "
                      "No proof of routability. Nearby pads: [pin,center distance to copper,exclusion radius] nm.")

def canonical_copper(wire,locked):
    """Remove only duplicate straight strokes within re-routed nets. Keep frozen objects byte-exact.

    Split at existing collinear endpoints to detect containment and partial overlap.
    A segment is replaced by its own consecutive pieces only on an affected net, layer and width.
    The set of atomic undirected centre lines at each width is the invariant.
    """
    def key(t):
        net,z,a,b,width=t
        return (net,z,width,*sorted((tuple(a),tuple(b))))
    def atomic(items):
        return router.split_taps(items)
    groups=defaultdict(list)
    for t in wire["tracks"]:
        if t[0] not in locked:
            groups[t[0],t[1],t[4]].append(t)
    changed={}
    receipt=[]
    for g,rows in groups.items():
        pieces=atomic(rows)
        unique={}
        for t in pieces:
            unique.setdefault(key(t),t)
        if len(unique)==len(pieces):
            continue
        update=list(unique.values())
        if {key(t) for t in atomic(update)}!=set(unique):
            raise ValueError("Copper support changed on canonicalization")
        changed[g]=update
        receipt.append(dict(net=g[0],layer=g[1],width_nm=g[2],pieces=len(pieces),duplicates=len(pieces)-len(update),
                            support=digest(sorted(unique))))
    if not changed:return wire,[]
    out=[]
    for t in wire["tracks"]:
        g=(t[0],t[1],t[4])
        if g not in changed:out.append(t)
        elif changed[g]:
            out.extend(changed[g])
            changed[g]=[]
    return dict(wire,tracks=out),receipt

