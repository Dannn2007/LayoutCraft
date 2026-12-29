"""Recover separated ground islands from a failed, physically refilled two-layer trial."""
from copy import deepcopy
from time import monotonic
import shapely as sh
from .project import MM
from .power_metrics import Metal
from .power import prepare
from .pdn import reference
from .rulebook import FACES,OFFSET
from .router import Space

def propose(d,p,wire,board,deadline):
    net=reference(d)
    if not net or list(board['layers'])!=list(FACES):return None
    m=Metal(board,d.get('net_aliases',{}))
    regions={z:[s for s in sh.get_parts(m.image(net,z)[0]) if s.area>0] for z in FACES}
    parent={(z,i):(z,i) for z,parts in regions.items() for i in range(len(parts))}
    if len(parent)>512:return None
    def find(v):
        while parent[v]!=v:v=parent[v]
        return v
    def piece(z,xy):
        return next(((z,i) for i,s in enumerate(regions[z]) if s.covers(sh.Point(xy))),None)
    for pt,faces in m.drills[net]:
        if not set(FACES)<=set(faces):continue
        a,b=[piece(z,pt) for z in FACES]
        if a and b:parent[find(a)]=find(b)
    terminals={piece(z,pad['at']) for z in FACES for pad,_ in m.pads[net,z]}
    def roots():return {find(v) for v in terminals}
    # Geometry, time and via constraints still bound the larger island graph.
    cap=32 if d.get("fabrication_version") else 9
    if None in terminals or not 2<=len(roots())<=cap:return None
    before=len(roots())
    space=Space(d,p,net,prepare(d,p),[t for t in wire['tracks'] if t[0]!=net],wire['vias'],100000)
    if len(space.faces)!=2 or not space.policy["via_allowed"]:return None
    candidates=[]
    # Only bridge different components carrying real pins. Require copper
    # under the whole annulus on both faces, then run the regular drill rules.
    for i,top in enumerate(regions[FACES[0]]):
        for j,bottom in enumerate(regions[FACES[1]]):
            a,b=(FACES[0],i),(FACES[1],j)
            if find(a)==find(b) or {find(a),find(b)}-roots():continue
            if monotonic()>deadline:return None
            area=top.intersection(bottom).buffer(-space.radius-50000)
            for poly in sh.get_parts(area):
                if poly.is_empty:continue
                at=poly.representative_point()
                x,y=[round((t-OFFSET)/space.step) for t in (at.x,at.y)]
                for dx,dy in ((0,0),(4,0),(-4,0),(0,4),(0,-4),(8,0),(-8,0),(0,8),(0,-8)):
                    node=(x+dx,y+dy,0)
                    xy=space.xy(node)
                    if poly.covers(sh.Point([t+OFFSET for t in xy])) and space.via(node):
                        candidates.append((-poly.area,a,b,node))
                        break
    trial=deepcopy(wire)
    log=[]
    for _,a,b,node in sorted(candidates):
        if find(a)==find(b) or not space.via(node):continue
        limit=space.policy["max_vias"]
        if limit is not None and sum(n==net for n,_ in trial["vias"])>=limit:return None
        pt=space.xy(node)
        space.new_vias.append(pt)
        parent[find(a)]=find(b)
        trial['vias'].append([net,list(pt)])
        log.append(list(pt))
        if len(roots())==1:
            rec=trial['routing']['power']
            rec.update(stitches=dict(net=net,points=log,before=before,source=board['original']),
                       final_vias=len(trial["vias"]))
            return trial
    return None
