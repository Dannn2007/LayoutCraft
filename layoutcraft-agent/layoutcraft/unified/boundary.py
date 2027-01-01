"""One-sided geometric certificate from inscribed pad copper, independent of grid paths."""
from collections import defaultdict
from shapely.geometry import Polygon, box
from shapely.affinity import rotate
import shapely as sh

def shape(polys):
    return sh.union_all([Polygon(p[0],p[1:]).buffer(0) for p in polys if len(p[0])>2])

def body_polygon(body):
    x,y = body["center"]
    w,h = body["size"]
    return rotate(box(x-w/2,y-h/2,x+w/2,y+h/2),-body["angle"],origin=(x,y))

def witnesses(facts, minimum):
    """Find fully enclosed pads inside a no-via body. No pad names or net IDs assumed."""
    body=body_polygon(facts["body"])
    inner=[(n,r,shape(p)) for n,r,p in facts["inner_pads"]]
    top=[(n,r,shape(p)) for typ,l,n,r,p in facts["items"] if typ=="pad" and l==0]
    holes=[shape(p) for typ,l,n,r,p in facts["items"] if typ=="hole"]
    clearance=round(minimum-.001,6)
    enclosed=[]
    for net,ref,pad in top:
        if not ref or not net or not body.contains(pad) or pad.is_empty: continue
        if len(facts["groups"].get(net,{}))<2:continue
        # Restrict to foreign, named copper. Inscribed polygon buffers underestimate obstacles.
        foreign=[(r,z) for n,r,z in inner if n and n!=net and z.intersects(body.buffer(1))]
        blocked=sh.union_all([p.buffer(clearance,quad_segs=32) for r,p in foreign])
        for part in sh.get_parts(blocked):
            for hole in part.interiors:
                cell=Polygon(hole)
                if not cell.contains(pad) or not body.contains(cell):continue
                if any(h.intersects(cell) for h in holes):continue
                if any(q.intersects(cell) for n,r,q in top if n==net and r!=ref):continue
                if any(len(group)>1 for group in facts["groups"][net][ref]):continue
                ring=[r for r,p in foreign if p.distance(cell)<=clearance+.0001]
                enclosed.append(dict(net=net,pad=ref,side="F.Cu",rule="MCU-BODY-NO-VIA",
                    method="inner-pad-buffer-enclosure",minimum_mm=minimum,
                    proof_offset_mm=clearance,area_mm2=round(cell.area,6),
                    pad_margin_mm=round(pad.distance(cell.boundary),6),
                    body_margin_mm=round(cell.distance(body.boundary),6),
                    obstacles=ring,polygon=list(cell.exterior.coords)))
    return enclosed
