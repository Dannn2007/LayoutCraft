"""Measure connectivity on refilled copper. Independent of the requested zone outlines."""
from collections import defaultdict
from math import dist
import numpy as np
import shapely as sh
from scipy.sparse.csgraph import connected_components,laplacian
from scipy.sparse.linalg import spsolve
from .power_metrics import Metal,Network,rect
from .project import MM
from .pdn import reference,return_pin
from .rulebook import FACES

def grounded(m,n,anchors):
    """Flood physical copper polygons. A layer crossing requires a shared plated object."""
    pieces={z:[t for t in sh.get_parts(m.image(n,z)[0]) if t.area>0] for z in m.faces}
    def hits(pt,layers):
        return [(z,i) for z in layers for i,t in enumerate(pieces[z]) if t.covers(sh.Point(pt))]
    edges=defaultdict(set)
    links=[]
    for pt,levels in m.drills[n]:
        nodes=hits(pt,levels)
        if len(nodes)<2:continue
        for a in nodes:edges[a].update(nodes)
        links.append((nodes[0],pt))
    seeds=[hits(t["at"],t["shapes"]) for key in anchors for t in m.pins[key]]
    todo=list(seeds[0]) if seeds else []
    seen=set()
    while todo:
        node=todo.pop()
        if node in seen:continue
        seen.add(node)
        todo.extend(edges[node]-seen)
    copper={z:sh.union_all([t for i,t in enumerate(parts) if (z,i) in seen]) for z,parts in pieces.items()}
    return copper,[pt for node,pt in links if node in seen],sum(not set(s)&seen for s in seeds)

def sheet(graph,source,sink):
    """Unit sheet, centre contacts. Four-neighbour cells, idealized inter-layer connections."""
    a,b=graph.pins([source]),graph.pins([sink])
    if len(a)!=1 or len(b)!=1 or a==b:return None
    a,b=a[0],b[0]
    A=graph.graph.copy()
    if A.shape[0]>100000:return None
    A.data[A.data<1.e-6]=10000
    A=A+A.T
    _,labels=connected_components(A,directed=False)
    if labels[a]!=labels[b]:return None
    L=laplacian(A).tocsr()
    free=labels==labels[a]
    free[[a,b]]=False
    u=np.zeros(len(free))
    u[a]=1
    if free.any():u[free]=spsolve(L[free][:,free],-(L@u)[free])
    I=float((L@u)[a])
    return round(1/I,5) if np.isfinite(I) and I>0 else None

def measure(d,board,aliases=None):
    m=Metal(board,aliases or {})
    n=reference(d,for_pour=True)
    if n is None or len(m.faces) not in (2,4):return None
    if len(m.faces)==4 and (not d.get("fabrication_version") or not set(m.faces)=={"F.Cu","B.Cu","In1.Cu","In2.Cu"}):return None
    pins=sorted((r,k) for r,k in d["nets"][n] if return_pin(d["items"][r],k))
    if not pins:
        from .pdn import analog_returns
        pins=analog_returns(d,n)
    # Check every return terminal, including passives and connector grounds.
    if d.get("fabrication_version"):pins=sorted({tuple(z) for z in d["nets"][n]})
    metal,links,missing=grounded(m,n,pins)
    fill={z:round(m.plane(n,z).intersection(metal[z]).area/MM**2,5) for z in m.faces}
    rail=set(d["joint"]["groups"]["supply"]+d["joint"]["groups"]["logic"])
    nets=set(d["nets"])-rail-{n}
    active={s for p in d["paths"] for s in p["nets"] if s in nets}
    for key in ("clock","diff","analog","sense"):active.update(d["joint"]["groups"][key])
    lines=defaultdict(list)
    voids=defaultdict(list)
    for (net,z),ts in m.tracks.items():
        if net not in nets:continue
        if len(m.faces)==4:
            other={"F.Cu":"In1.Cu","B.Cu":"In2.Cu","In1.Cu":"F.Cu","In2.Cu":"B.Cu"}[z]
        else:other=FACES[1-FACES.index(z)]
        for t in ts:
            line=sh.LineString([t["a"],t["b"]])
            uncovered=line.difference(metal[other])
            if d.get('joint_version') and uncovered.length:voids[net,z].append(uncovered)
            lines[net].append((line.length,uncovered.length,max((p.length for p in sh.get_parts(uncovered)),default=0)))
    def summary(keys):
        data=[r for name in sorted(keys) for r in lines[name]]
        length=sum(t[0] for t in data)
        gap=sum(t[1] for t in data)
        return dict(length_mm=round(length/MM,5),gap_mm=round(gap/MM,5),
            covered_pct=round((1-gap/length)*100,3) if length else None,
            longest_segment_gap_mm=round(max((t[2] for t in data),default=0)/MM,5))
    plane=summary(nets)
    paths={p["id"]:summary(p["nets"]) for p in d["paths"] if p["kind"]!="decouple"}
    stitches=[dict(net=v["net"],at=v["at"],nearest_mm=round(min(dist(v["at"],q) for q in links)/MM,4) if links else None)
                for v in board["vias"] if v["net"] in {d["net_aliases"].get(k,k) for k in nets}]
    feeds=[]
    for net in sorted(rail):
        ports=[(r,k) for r,k in d["nets"][net] if d["items"][r]["fp"].lower().startswith("connector")]
        sinks=[(row["device"],row["pin"]) for row in d["power"]["loops"] if row["net"]==net]
        if not ports or not sinks:continue
        points=[t["at"] for z in m.faces for t,_ in m.pads[net,z]]
        points.extend(t[k] for z in m.faces for t in m.tracks[net,z] for k in ("a","b"))
        window=rect(points,2*MM) if points else None
        graph=Network(m,net,window,False) if window and (window[2]-window[0])*(window[3]-window[1])<9000*MM**2 else None
        for a in ports:
            for b in sinks:
                feeds.append(dict(net=net,port=".".join(a),sink=".".join(b),squares=sheet(graph,a,b) if graph else None))
    worst=max((x['squares'] for x in feeds),default=None) if all(x["squares"] is not None for x in feeds) else None
    extra={}
    if d.get("protected_version"):
        from .protection import important
        monitored=important(d)
        extra['critical']={key:dict(**summary([key]),tier=tier,
            vias=sum(t["net"]==d["net_aliases"].get(key,key) for t in board["vias"]))
            for key,tier in monitored.items()}
        if d.get('joint_version'):
            from .coupled import connected_gap
            for key,row in extra['critical'].items():
                row['connected_gap_mm']=max((connected_gap(voids[key,z]) for z in m.faces),default=0.)
    if d.get("fabrication_version"):
        extra.update(return_terminals=len(pins),reference_method="adjacent-grounded-copper-v17")
    return dict(**extra,reference=n,unreached_returns=missing,ground_fill_mm2=fill,
        ground_trace_mm=round(sum(t["length"] for z in m.faces for t in m.tracks[n,z])/MM,4),
        signals=plane,functional=summary(nets&active),paths=paths,transitions=stitches,
        feeds=feeds,worst_squares=worst,grid_mm=.1,assumptions="Candidate feed ports, unit sheet, idealized vias, no current rating.")
