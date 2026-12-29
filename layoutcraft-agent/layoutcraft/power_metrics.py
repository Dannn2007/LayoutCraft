"""Geometric comparisons of actual, refilled copper. No assigned stack or current."""
import math
from collections import defaultdict
import shapely as sh
import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import dijkstra,connected_components
from scipy.sparse.linalg import spsolve
from scipy.optimize import linear_sum_assignment
from .rulebook import FACES,MM,OFFSET
from pcb_rules.topology import polygon

STEP=100000

class Metal:
    def __init__(self,b,aliases):
        self.b=b
        self.faces=b["layers"]
        self.tracks=defaultdict(list)
        self.pads=defaultdict(list)
        self.drills=defaultdict(list)
        self.pins=defaultdict(list)
        self.area=defaultdict(list)
        self.rings=defaultdict(list)
        rev={v:k for k,v in aliases.items()}
        def name(t):return rev.get(t["net"],t["net"])
        for t in b["tracks"]:
            self.tracks[name(t),t["layer"]].append(t)
        for t in b["pads"]:
            n=name(t)
            for face,poly in t["shapes"].items():
                if poly:self.pads[n,face].append((t,poly))
            if t["drill"][0]>0 and len(t["shapes"])>1 and n:
                self.drills[n].append((t["at"],list(t["shapes"])))
            if n:self.pins[t["ref"],t["pin"]].append(t)
        for t in b["vias"]:
            self.drills[name(t)].append((t["at"],t["layers"]))
            for face in t["layers"]:
                self.rings[name(t),face].append(sh.Point(t["at"]).buffer(t["widths"][face]/2))
        for z in b["planes"]:
            self.area[name(z),z["layer"]].append(sh.make_valid(polygon(z["polygons"])))
        self.layer_cache={}
    def plane(self,n,z):
        return sh.union_all(self.area[n,z])
    def image(self,n,z):
        if (n,z) not in self.layer_cache:
            ts=self.tracks[n,z]
            if any(t["arc"] for t in ts):raise ValueError("Arc not supported in copper raster")
            lines=[sh.LineString([t["a"],t["b"]]).buffer(t["width"]/2,quad_segs=12) for t in ts]
            base=sh.union_all(lines+[polygon(poly) for t,poly in self.pads[n,z]]+self.rings[n,z])
            fill=self.plane(n,z)
            self.layer_cache[n,z]=(sh.union_all([base,fill]),fill.difference(base).area/MM**2)
        return self.layer_cache[n,z]
    def pins_at(self,r,k):
        return [p["at"] for p in self.pins[r,k] if FACES[0] in p["shapes"]]

class Network:
    """Connected square copper cells, with layer changes only at plated objects."""
    def __init__(self,m,net,rect,diagonal=True,front=False):
        self.m=m
        self.net=net
        x,y,u,v=rect
        self.x0,self.y0=x//STEP-1,y//STEP-1
        xs=np.arange(self.x0,u//STEP+2)*STEP
        ys=np.arange(self.y0,v//STEP+2)*STEP
        faces=[FACES[0]] if front else m.faces
        if len(xs)*len(ys)*len(faces)>4000000:raise ValueError("Power raster window too large")
        self.ids={}
        offset=0
        src=[];dst=[];cost=[]
        for z in faces:
            area=m.image(net,z)[0]
            if area.is_empty:continue
            sh.prepare(area)
            mask=sh.intersects_xy(area,xs,ys[:,None])
            ids=np.full(mask.shape,-1,dtype=np.int32)
            size=mask.sum()
            ids[mask]=np.arange(offset,offset+size)
            self.ids[z]=ids
            offset+=size
            def add(a,b,weight,extra=True):
                valid=(a>=0)&(b>=0)&extra
                src.append(a[valid]);dst.append(b[valid]);cost.append(np.full(valid.sum(),weight))
            add(ids[1:],ids[:-1],1.)
            add(ids[:,1:],ids[:,:-1],1.)
            if diagonal:
                add(ids[1:,1:],ids[:-1,:-1],math.sqrt(2),mask[1:,:-1]|mask[:-1,1:])
                add(ids[:-1,1:],ids[1:,:-1],math.sqrt(2),mask[:-1,:-1]|mask[1:,1:])
        if not front:
            for pt,levels in m.drills[net]:
                nodes=[j for z in levels if (j:=self.point(z,pt))>=0]
                if len(nodes)>1:
                    src.append(nodes[1:]);dst.append(nodes[:-1])
                    # Tiny tie-break only. Board thickness is unknown.
                    cost.append([1.e-8]*(len(nodes)-1))
        self.graph=sparse.csr_matrix((np.concatenate(cost),(np.concatenate(src),np.concatenate(dst))),shape=(offset,offset)) if src else sparse.csr_matrix((offset,offset))
    def point(self,z,pt):
        ids=self.ids.get(z)
        if ids is None:return -1
        i,j=round(pt[0]/STEP)-self.x0,round(pt[1]/STEP)-self.y0
        return int(ids[j,i]) if 0<=j<ids.shape[0] and 0<=i<ids.shape[1] else -1
    def pins(self,ends):
        return sorted({j for r,k in ends for a in self.m.pins_at(r,k) if (j:=self.point("F.Cu",a))>=0})
    def distances(self,ends):
        nodes=self.pins(ends)
        if not nodes:return np.full(self.graph.shape[0],np.inf)
        return dijkstra(self.graph,directed=False,indices=nodes,min_only=True)*STEP/MM
    def to(self,distances,r,k):
        return min((float(distances[j]) for j in self.pins([(r,k)])),default=float("inf"))
    def squares(self):
        # Four-neighbour unit conductances, fixed pin centre potentials 0 and 1.
        terminals=sorted({(t["ref"],t["pin"]) for t,_ in self.m.pads[self.net,"F.Cu"]})
        if len(terminals)!=2:return None
        a,b=[self.pins([t]) for t in terminals]
        if len(a)!=1 or len(b)!=1 or a==b:return None
        A=self.graph+self.graph.T
        _,labels=connected_components(A,directed=False)
        if labels[a[0]]!=labels[b[0]]:return None
        lap=sparse.csgraph.laplacian(A).tocsr()
        free=labels==labels[a[0]]
        free[a+b]=False
        potential=np.zeros(len(free))
        potential[a]=1.
        potential[free]=spsolve(lap[free][:,free],-(lap@potential)[free])
        current=float((lap@potential)[a[0]])
        return round(1/current,4) if current>0 else None

def rect(points,pad):
    x,y=zip(*points)
    return min(x)-pad,min(y)-pad,max(x)+pad,max(y)+pad

def loops(m,meta,exclusive=False):
    groups=defaultdict(list)
    if exclusive:
        # Multiple ICs on one rail share the same population of bypass capacitors.
        # Assign each physical capacitor at most once per rail/return pair.
        from itertools import groupby
        key=lambda q:(q["net"],q["ground"])
        result=[]
        for (n,g),entries in groupby(sorted(meta["loops"],key=key),key=key):
            bank=list(entries)
            if len({t["device"] for t in bank})==1:
                result+=loops(m,dict(loops=bank))
                continue
            caps=sorted(set(tuple(c) for t in bank for c in t["capacitors"]))
            if not caps:continue
            ends=[(t["device"],k) for t in bank for k in [t["pin"],*t["returns"]]]
            ends.extend((r,k) for r,a,b in caps for k in (a,b))
            pts=[p for r,k in ends for p in m.pins_at(r,k)]
            if not pts:continue
            window=rect(pts,6*MM)
            supply=Network(m,n,window)
            ground=Network(m,g,window)
            cost=np.full((len(bank),len(caps)),1.e5)
            legs={}
            for i,t in enumerate(bank):
                dev=t["device"]
                f=supply.distances([(dev,t["pin"])])
                b=ground.distances([(dev,k) for k in t["returns"]])
                for j,(r,x,y) in enumerate(caps):
                    if [r,x,y] not in t["capacitors"]:continue
                    u,v=supply.to(f,r,x),ground.to(b,r,y)
                    if not math.isfinite(u+v):continue
                    cost[i,j]=u+v
                    legs[i,j]=dict(pin=dev+"."+t["pin"],cap=r,net=n,return_net=g,
                        forward_mm=round(u,4),return_mm=round(v,4),projected_mm=round(u+v,4))
            result.extend(legs[i,j] for i,j in zip(*linear_sum_assignment(cost)) if (i,j) in legs)
        return result
    for r in meta["loops"]:groups[r["device"],r["net"],r["ground"]].append(r)
    result=[]
    for (ref,n,ret),bank in groups.items():
        if not bank[0]["returns"] or not bank[0]["capacitors"]:continue
        caps=bank[0]["capacitors"]
        terminals=[(ref,r["pin"]) for r in bank]+[(ref,k) for k in bank[0]["returns"]]
        terminals.extend((r,i) for r,k,t in caps for i in (k,t))
        points=[q for a,b in terminals for q in m.pins_at(a,b)]
        if not points:continue
        window=rect(points,6*MM)
        supply=Network(m,n,window)
        ground=Network(m,ret,window)
        legs=[]
        ground_path=ground.distances([(ref,k) for k in bank[0]["returns"]])
        for row in bank:
            forward=supply.distances([(ref,row["pin"])])
            legs.append([(supply.to(forward,r,k),ground.to(ground_path,r,t)) for r,k,t in caps])
        matrix=np.array([[min(1e5,x+y) for x,y in row] for row in legs])
        # Assign distinct local capacitors when available. Report unresolved pins.
        left,right=linear_sum_assignment(matrix)
        for i,j in zip(left,right):
            if matrix[i,j]>=1e5:continue
            a,b=legs[i][j]
            result.append(dict(pin=ref+"."+bank[i]["pin"],cap=caps[j][0],net=n,return_net=ret,
                      forward_mm=round(a,4),return_mm=round(b,4),projected_mm=round(a+b,4)))
    return result

def measure(meta,board,aliases=None,pairs=(),exclusive=False):
    m=Metal(board,aliases or {})
    nets=sorted(set(meta["supply"]+meta["phase"]))
    gain={}
    filled={}
    phase={}
    for n in nets:
        gain[n]=round(sum(m.image(n,z)[1] for z in FACES),4)
        filled[n]=round(sum(m.plane(n,z).area for z in FACES)/MM**2,4)
        if n in meta["phase"]:
            points=[p["at"] for p,poly in m.pads[n,"F.Cu"]]
            other=any(m.tracks[n,z] for z in m.faces if z!="F.Cu")
            if points and not other:
                phase[n]=Network(m,n,rect(points,4*MM),False,True).squares()
    bridges=[]
    for r in pairs:
        a,b=(sh.Point(np.array(r[k])+OFFSET) for k in ("base","extra"))
        faces=[]
        for z in FACES:
            # The full centre-to-centre span must be within one copper island.
            span=sh.LineString([a,b])
            if any(p.covers(span) for p in sh.get_parts(m.plane(r["net"],z))):faces.append(z)
        bridges.append(dict(net=r["net"],faces=faces,connected=len(faces)==2))
    measured=loops(m,meta,exclusive)
    return dict(step_nm=STEP,local_count=sum(len(m.area[n,z]) for n in nets for z in FACES),
        added_by_net_mm2=gain,additional_mm2=round(sum(gain.values()),4),filled_by_net_mm2=filled,
        phase_squares=phase,phase_total=round(sum(phase.values()),4) if phase and len(phase)==len(set(meta["phase"])) and None not in phase.values() else None,
        loops=measured,unresolved=len(meta["loops"])-len(measured),bridges=bridges,
        loop_total_mm=round(sum(x["projected_mm"] for x in measured),4))

