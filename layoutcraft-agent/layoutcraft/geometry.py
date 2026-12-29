"""Placement transforms, independent checks, estimated routing demand."""
from collections import defaultdict
from math import hypot, dist, ceil, inf
from .project import MM, digest

def rotate(x,y,a):
    return {0:(x,y),90:(y,-x),180:(-x,-y),270:(-y,x)}[a]

def transform(box,pose):
    x,y,a=pose
    x1,y1=rotate(*box[:2],a)
    x2,y2=rotate(*box[2:],a)
    return [x+min(x1,x2),y+min(y1,y2),x+max(x1,x2),y+max(y1,y2)]

def overlap(b,t,gap=0):
    return b[2]+gap>t[0] and t[2]+gap>b[0] and b[3]+gap>t[1] and t[3]+gap>b[1]

def pads(d,poses):
    for ref,(x,y,a) in poses.items():
        item=d["items"][ref]
        for pad in item["pads"]:
            dx,dy=rotate(pad["x"],pad["y"],a)
            yield {**pad,"ref":ref,"x":x+dx,"y":y+dy,
                   "net":item["pins"].get(pad["pin"],""),
                   "bbox":transform(pad["bbox"],(x,y,a))}

def feasible(c,size,r,b,boxes):
    l,t,u,v=b
    sides=dict(left=l,top=t,right=size[0]-u,bottom=size[1]-v)
    if min(sides.values())<c["edge"]:
        return "outside_edge"
    if r in c["sides"] and sides[c["sides"][r]]>c["edge"]+MM:
        return "edge_side"
    for k in c["keepouts"]:
        if overlap(k,b): return "keepout"
    for ref,other in boxes.items():
        if ref!=r and overlap(b,other,c['gap']): return "collision:"+ref

def errors(d,cand):
    c=d["c"]
    poses=cand["poses"]
    size=cand["size"]
    if set(poses)!=set(d["items"]): return ["object_set"]
    out=[]
    if (c["size"] and size!=c["size"]) or any(a>b for a,b in zip(size,c["max_size"])):
        out.append("outline")
    boxes={}
    for ref,p in sorted(poses.items()):
        if p[2] not in (0,90,180,270) or any(type(v)!=int for v in p):
            out.append(f"pose:{ref}")
            continue
        if ref in c["fixed"] and p!=c["fixed"][ref]: out.append(f"lock:{ref}")
        b=transform(d["items"][ref]["bbox"],p)
        failure=feasible(c,size,ref,b,boxes)
        if failure: out.append(f"{ref}:{failure}")
        boxes[ref]=b
    if not out and d.get("protected_version"):
        from .protection import mechanical
        if mechanical(d,cand)["clustered"]:out.append("support_distribution")
    if not out and d.get("exploration_version")==26:
        from .mating import inspect
        out.extend(inspect(d,cand)["errors"])
    for r,s,maxdist in c["limits"]:
        dx,dy=poses[r][0]-poses[s][0],poses[r][1]-poses[s][1]
        if dx*dx+dy*dy>maxdist**2: out.append(f"distance:{r},{s}")
    return out

def mst(points):
    if len(points)<2: return
    remaining=points[1:]
    tree=[points[0]]
    while remaining:
        _,a,b=min((dist(a,b),a,b) for a in tree for b in remaining)
        yield a,b
        tree.append(b)
        remaining.remove(b)

def detour(a,b,rects):
    """Visibility graph along corners of hard rectangular obstacles only."""
    from heapq import heappop,heappush
    def visible(p,q):
        for l,t,r,u in rects:
            lo,hi=0,1
            for start,end,mn,mx in zip(p,q,(l,t),(r,u)):
                if start==end:
                    if not mn<start<mx: lo=hi
                else:
                    x,y=sorted(((mn-start)/(end-start),(mx-start)/(end-start)))
                    lo,hi=max(lo,x),min(hi,y)
            if lo<hi: return False
        return True
    if a==b or visible(a,b): return 1.
    corners=[p for l,t,r,u in rects for p in ((l,t),(l,u),(r,t),(r,u))]
    heap=[(0,a)]
    seen=set()
    while heap:
        cost,p=heappop(heap)
        if p==b: return cost/dist(a,b)
        if p in seen: continue
        seen.add(p)
        for q in corners+[b]:
            if q not in seen and visible(p,q):
                heappush(heap,(cost+dist(p,q),q))
    return None

def hull_area(pts):
    def half(points):
        h=[]
        for x,y in points:
            while len(h)>1:
                a,b=h[-2]; u,v=h[-1]
                if (u-a)*(y-b)>(v-b)*(x-a): break
                h.pop()
            h.append((x,y))
        return h[:-1]
    seq=sorted(set(pts))
    ring=half(seq)+half(seq[::-1])
    return abs(sum(a*v-u*b for (a,b),(u,v) in zip(ring,ring[1:]+ring[:1])))/(2*MM**2)

def nearest_boxes(a,b):
    ends=[[],[]]
    for i in (0,1):
        if a[i+2]<b[i]: x,y=a[i+2],b[i]
        elif b[i+2]<a[i]: x,y=a[i],b[i+2]
        else: x=y=(max(a[i],b[i])+min(a[i+2],b[i+2]))//2
        ends[0].append(x)
        ends[1].append(y)
    return tuple(ends[0]),tuple(ends[1])

def evaluate(d,cand,affinities):
    c=d["c"]
    w,h=cand["size"]
    grouped=defaultdict(list)
    terminals={}
    for p in pads(d,cand["poses"]):
        if p["net"]:
            grouped[p["net"]].append(p)
            terminals[p['ref']+"."+p['pin']]=(p["x"],p["y"])
    cells=defaultdict(float)
    bynet={}
    cell=4*MM
    length=0.
    for n,ps in sorted(grouped.items()):
        if n in c['planes']: continue
        total=0.
        ratios=[]
        policy=d.get("policy",{}).get(n,{})
        pitch=policy.get("width",c["widths"].get(n,c["width"]))+policy.get("track_gap",c["clearance"])
        pts=[(p["x"],p["y"]) for p in ps]
        edges=[nearest_boxes(ps[0]["bbox"],ps[1]["bbox"])] if len(ps)==2 else mst(pts)
        for a,b in edges:
            line=dist(a,b)
            total+=line
            ratios.append(detour(a,b,c["keepouts"]))
            steps=max(1,ceil(2*line/cell))
            for k in range(steps):
                i,j=[int((x+(y-x)*(k+0.5)/steps)//cell) for x,y in zip(a,b)]
                for idx,layer in enumerate(("F.Cu","B.Cu")):
                    # Preferred X on front and Y on back. In1/In2 never contribute capacity.
                    permitted=policy.get("layers")
                    if permitted is not None and layer not in permitted:continue
                    demand=line if permitted is not None and len(set(permitted)&{"F.Cu","B.Cu"})==1 else abs(a[idx]-b[idx])
                    cells[i,j,layer]+=demand/steps*pitch/(cell*cell)
        bynet[n]=dict(mst_mm=round(total/MM,4),max_detour=None if None in ratios else round(max(ratios,default=1),3))
        length+=total*(2 if n in c["critical"] else 1)
    affinity=sum(dist(cand["poses"][a][:2],cand["poses"][b][:2]) for a,b in affinities)
    loops={name:hull_area([terminals[k] for k in members]) for name,members in c["loops"].items()}
    metrics=dict(area_mm2=round(w*h/MM**2,3),wire_mm=round(length/MM,3),
                 peak_load=round(max(cells.values(),default=0),5),affinity_mm=round(affinity/MM,3),
                 loop_mm2=max(loops.values(),default=0),
                 detour_excess=round(sum(max(0,(m['max_detour'] or 1)-1) for m in bynet.values()),4))
    from .circuits import measure
    circuit_cost=measure(d["circuit_policy"],terminals)["pad_cost"] if d.get("circuit_policy",{}).get("links") else 0
    return dict(metrics=metrics,circuit_cost=circuit_cost,
                cost=round(circuit_cost+sum(m*c["weights"][k] for k,m in metrics.items()),5),
                nets=bynet,loops=loops,hotspots=[[i,j,layer,round(v,4)] for (i,j,layer),v in sorted(cells.items(),key=lambda t:-t[1])[:6]])

def check_before_route(d,cand,version,mode="strict"):
    from time import monotonic
    start=monotonic()
    if mode not in ("strict","trial"): raise ValueError("Bad pre-route mode")
    c=d["c"]
    from .rulebook import early, blocks, signature
    hard=errors(d,cand)
    prior=early(d,cand) if not hard else []
    hard.extend(row["id"] for row in prior if blocks(row))
    for n,p in d.get("policy",{}).items():
        if p["layers"] is not None and not set(p["layers"])&{"F.Cu","B.Cu"}:
            hard.append("GEO-010:no outer layer:"+n)
    if c["planes"]:
        margin=c["edge"]
        w,h=cand["size"]
        if any(not (margin<l<r<w-margin and margin<t<u<h-margin) for l,t,r,u in c["keepouts"]):
            hard.append("当前内层平面仅支持完全位于覆铜内部的禁布区。")
    analysis=evaluate(d,cand,cand["affinities"])
    nets=analysis["nets"]
    checks={"PLACE-CRIT-LEN":{n:m["mst_mm"] for n,m in nets.items() if n in c["critical"]},
            "PLACE-DETOUR":{n:m["max_detour"] for n,m in nets.items()},
            "PLACE-CONGEST":{"peak":analysis["metrics"]["peak_load"]},
            "PLACE-LOOP-AREA":analysis["loops"],
            "PLACE-SPLIT-CROSS":None}
    findings=[]
    ranks=("intra_block","block_level","global_replan")
    levels=[]
    for rule,limit in c["hard_limits"].items():
        for key,value in checks[rule].items():
            if value is not None and value<=limit: continue
            wide=sum(row[-1]>limit for row in analysis["hotspots"])>=3 if rule=="PLACE-CONGEST" else False
            level=2 if wide else 0 if rule=="PLACE-LOOP-AREA" else 1
            levels.append(level)
            findings.append(dict(rule=rule,refs=[key],measured=value,limit=limit,severity="contract",
                                 source="hard_limits",threshold_basis="explicit user contract",waivable=False,
                                 hint=ranks[level]))
    if monotonic()-start>2: raise TimeoutError("Pre-route analysis timed out")
    planes={n:{"PLANE-ZONE-ASSIGN":f"In{i+1}.Cu","PLANE-VIA-COVERAGE":
                {"required_smd_escapes":sum(1 for p in pads(d,cand['poses']) if p['net']==n and not p['plated']),
                 "verified":False},"PLANE-THERMAL-VIAS":{"minimum":c["thermal"].get(n),"verified":False}}
                for i,n in enumerate(c["planes"])}
    for n in planes:
        if c["planes"].count(n)>1:
            planes[n]["PLANE-ZONE-ASSIGN"]=[f"In{i+1}.Cu" for i,k in enumerate(c["planes"]) if k==n]
    result={"kernel_version":"planner-0.14" if d.get("protected_version") else "planner-0.13" if d.get("pdn_version") else "planner-0.12" if d.get("causal") else "planner-0.11" if d.get("decision_policy") else "planner-0.10" if d.get("topology") else "planner-0.9" if d.get("power") else "planner-0.8" if d.get("joint") else "planner-0.7","rule_signature":signature(d),"bound_checks":prior,
            "contract_hash":digest(c),"state_version":version,"state_hash":digest(cand),"mode":mode,
            "violations":findings,"hard_errors":hard,"checks":checks,"planes":planes,
            "verdict":"fail" if hard or findings else "pass",
            "retry_target":ranks[max(levels)] if levels else "block_level" if hard else None,
            **analysis,"scope":"Estimated length (2 pads use axis-aligned envelope edges), full planes only. Plane connectivity checked after fill.",
            "split_plane":"not_applicable_unsplit_stack","uncalibrated":"advisory only"}
    result["circuit_hash"]=digest(d.get("circuit_policy"))
    result["route_first"]=d.get("route_first",[])
    if d.get("exploration_version")==26:
        from .mating import inspect
        result["mating"]=inspect(d,cand)
    result["report_hash"]=digest(result)
    return result
