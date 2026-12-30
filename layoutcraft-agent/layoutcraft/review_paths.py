"""Read-only point-to-point XY lengths between named pins, including branches and through-running traces."""
import math,heapq
from collections import defaultdict
from shapely import Point,LineString
from .review_session import load,router,geometry


def measure(w,i,links):
    if not 1<=len(links)<=32:raise ValueError("Use 1 to 32 terminal pairs")
    f,r,d,p=w.state(i)
    if r.get("partial_map"):read=load(f/"partial.json")
    elif r.get("variant"):read=load(f/"measured.json")
    else:raise ValueError("Require a copper job")
    if r.get("variant") and w.manifest.get("phase6",{}).get("version",1)>=2:
        from .review_circuit import copper
        from .review_intent import pin
        if any(a==b or not pin(d,a) or pin(d,a)!=pin(d,b) for a,b in links):
            raise ValueError("Use two distinct terminals on a common net")
        details={}
        values,_=copper(w,f,r,d,sorted({(a,b) for a,b in links}),details)
        return dict(rows=[dict(start=a,end=b,net=pin(d,a),projected_mm=values[a,b],
                               contacts_mm=details.get((a,b))) for a,b in links],
                    partial=False, limits="Minimum of all contact paths, 0.1mm refilled mesh including pours. Incomplete=null.")
    pads={}
    for pad in geometry.pads(d,p["poses"]):
        key=(pad["ref"],pad["pin"])
        pads[key]=pad if key not in pads else None
    def graph(net,start,end):
        assert all(pads[k]['net']==net for k in [start,end])
        g=defaultdict(list)
        def arc(x,y,c):
            g[x].append((c,y))
            g[y].append((c,x))
        wire=router.split_taps([t for t in read["tracks"] if t[0]==net])
        # Split a through-running segment at the pad centre projection even if
        # neither end is inside the pad. Include its centre-to-node distance.
        targets={}
        for key in (start,end):
            q=pads[key]
            targets[key]=(Point(q["x"],q["y"]),router.pad_geometry(q,p["poses"][key[0]]))
        for n,z,a,b,width in wire:
            edge=LineString([a,b])
            cuts={0:tuple(a),edge.length:tuple(b)}
            for key,(center,poly) in targets.items():
                if z not in poly:continue
                t=edge.project(center)
                near=edge.interpolate(t)
                if poly[z].covers(near):
                    cuts.setdefault(t,tuple(near.coords[0]))
                    arc((z,*cuts[t]),key,center.distance(near))
            pts=sorted(cuts.items())
            for (j,x),(k,y) in zip(pts,pts[1:]):arc((z,*x),(z,*y),k-j)
        for n,pt,*_ in read["vias"]:
            if n==net:arc((0,*pt),(1,*pt),0)
        finish={end}
        prev=set()
        queue=[(0,start)]
        queue=[(c,str(q),q) for c,q in queue]
        while queue:
            cost,_,x=heapq.heappop(queue)
            if x in finish:return round(cost/1e6,5)
            if x in prev:continue
            prev.add(x)
            for delta,y in g[x]:
                if y not in prev:heapq.heappush(queue,(cost+delta,str(y),y))
        raise ValueError(f"Unresolved {net} {start} {end}")
    rows=[]
    for x,y in links:
        start,end=tuple(x.rsplit(".",1)),tuple(y.rsplit(".",1))
        if not pads.get(start) or not pads.get(end):raise ValueError("Require unambiguous pins")
        n=pads[start]["net"]
        if not n or n!=pads[end]["net"] or n in d["c"]["planes"]:raise ValueError("Use a common routed signal")
        try:result=graph(n,start,end)
        except ValueError:result=None
        rows.append(dict(start=x,end=y,net=n,projected_mm=result))
    return dict(rows=rows,partial=bool(r.get("partial_map")),limits="XY copper-centre paths, unresolved=null. No package, barrel or delay model.")
