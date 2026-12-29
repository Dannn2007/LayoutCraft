"""Per-net, per-layer planar junctions in integer nanometres."""
from collections import defaultdict
from math import atan2, degrees, hypot
from shapely import Point, LineString, Polygon, STRtree, unary_union

MM=1_000_000

def polygon(rows):
    return unary_union([Polygon(row[0],row[1:]) for row in rows if row and len(row[0])>=3])

def straight(t):
    return LineString([t["a"],t["b"]])

def analyze(board):
    groups=defaultdict(list)
    pads=defaultdict(list)
    vias=set()
    found=defaultdict(list)
    for p in board["pads"]:
        for layer,shape in p["shapes"].items():
            pads[p["net"],layer].append((p["id"],polygon(shape)))
    for v in board["vias"]:
        for layer in v["layers"]: vias.add((v["net"],layer,tuple(v["at"])))
    for t in board["tracks"]:
        a,b=tuple(t["a"]),tuple(t["b"])
        row=dict(net=t["net"],layer=t["layer"],xy_nm=a,ids=[t["id"]])
        if not t["net"]: found["named"].append(row)
        if t["arc"]:
            found["arc"].append(row)
            continue
        if a==b:
            found["zero"].append(row)
            continue
        angle=degrees(atan2(b[1]-a[1],b[0]-a[0]))%180
        if abs(angle-45*round(angle/45))>0.2:
            found["direction"].append(dict(row,angle_deg=angle))
        groups[t["net"],t["layer"]].append(t)
    for (net,layer),tracks in groups.items():
        points=defaultdict(list)
        segments=[straight(t) for t in tracks]
        tree=STRtree(segments)
        for i,(t,s) in enumerate(zip(tracks,segments)):
            for a,b in [(t["a"],t["b"]),(t["b"],t["a"])]:
                points[tuple(a)].append((b,t))
            for j in tree.query(s,predicate="intersects"):
                if j<=i: continue
                other=segments[j]
                intersection=s.intersection(other)
                shared=dict(net=net,layer=layer,ids=[t["id"],tracks[j]["id"]])
                if intersection.length>0:
                    kind="duplicate" if s.equals(other) else "overlap"
                    found[kind].append(dict(shared,xy_nm=list(intersection.coords[0]),overlap_mm=intersection.length/MM))
                elif intersection.geom_type=="Point":
                    a=tuple(intersection.coords[0])
                    # Split the interior of a through segment at T and X junctions.
                    for q in (t,tracks[j]):
                        if a not in (tuple(q["a"]),tuple(q["b"])):
                            for end in (q["a"],q["b"]):
                                if (end,q) not in points[a]: points[a].append((end,q))
        for a,links in points.items():
            row=dict(net=net,layer=layer,xy_nm=a,ids=sorted({t["id"] for _,t in links}))
            if len(links)>2:
                found["branch"].append(dict(row,degree=len(links)))
                continue
            if len(links)!=2: continue
            (p,t),(q,u)=links
            x,y=p[0]-a[0],p[1]-a[1]
            X,Y=q[0]-a[0],q[1]-a[1]
            angle=degrees(atan2(abs(x*Y-y*X),x*X+y*Y))
            details=dict(row,angle_deg=round(angle,6))
            if (net,layer,a) in vias:
                found["via_joint"].append(details)
                continue
            contained=[pid for pid,shape in pads[net,layer] if shape.covers(Point(a))]
            if contained:
                if angle<134.8: found["pad_turn"].append(dict(details,pads=contained))
                continue
            if angle<134.8: found["turn"].append(details)
            if angle<179.8: found["bends"].append(details)
            elif t["width"]==u["width"]: found["collinear"].append(details)
    return found
