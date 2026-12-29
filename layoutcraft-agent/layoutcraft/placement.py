"""Reversible placement search over anchors, orientations, mechanical alternatives."""
from collections import Counter, defaultdict
from math import sqrt,ceil,hypot
from .project import MM,digest
from .floorplan import fast_plans,inside
from .geometry import transform,feasible,rotate,errors,evaluate

VARIANTS=("horizontal","vertical","compact","reverse")
def relationships(d):
    graph=defaultdict(Counter)
    for n,nodes in d["nets"].items():
        refs=sorted(set(r for r,p in nodes))
        weight=(3 if n in d["c"]["critical"] else 1)/max(1,len(refs)-1)
        for a in refs:
            for b in refs:
                if a!=b: graph[a][b]+=weight
    return graph

def understand(d):
    roles={}
    for r,item in d["items"].items():
        role={"J":"port","C":"capacitor","D":"diode","R":"resistor","U":"controller",
              "L":"inductor","Y":"oscillator","Q":"transistor"}.get(r[0],"unknown")
        roles[r]=dict(role=d["c"]["roles"].get(r,role),
                      evidence="contract" if r in d["c"]["roles"] else "ref_prefix_only")
    graph=relationships(d)
    blocks=dict(d["c"]["blocks"])
    used={r for members in blocks.values() for r in members}
    free=set(roles)-used
    while free:
        anchor=max(sorted(free),key=lambda r:(r.startswith("U"),sum(graph[r].values())))
        members=[anchor]
        free.remove(anchor)
        while free and len(members)<6:
            score,r=max((sum(graph[s][v] for v in members),s) for s in sorted(free))
            if not score: break
            members.append(r)
            free.remove(r)
        blocks["auto_"+anchor]=members
    while len(blocks)>8:
        autos=[k for k in blocks if k not in d["c"]["blocks"]]
        if len(autos)<2: break
        a=min(autos,key=lambda k:len(blocks[k]))
        b=max((k for k in autos if k!=a),key=lambda k:sum(graph[r][s] for r in blocks[a] for s in blocks[k]))
        blocks[b].extend(blocks.pop(a))
    return dict(roles=roles,blocks=blocks)

def sizes(d,variant):
    c=d['c']
    if c["size"]: return [c["size"]]
    extents=[(it["bbox"][2]-it["bbox"][0],it["bbox"][3]-it["bbox"][1]) for it in d["items"].values()]
    side=ceil(sqrt(sum((w+MM)*(h+MM) for w,h in extents)*2.1)/MM)+4
    aspect={"horizontal":1.38,"vertical":.83,"compact":1,"reverse":1.2}[variant]
    minw=max([12*MM]+[max(x,y)+c['edge']*2 for x,y in extents])
    needed=[minw,minw]
    for r,p in c["fixed"].items():
        b=transform(d["items"][r]["bbox"],p)
        for k in range(2): needed[k]=max(needed[k],b[k+2]+c["edge"])
    out=[]
    for scale in (1,1.25,1.6,2):
        size=[min(c["max_size"][k],max(needed[k],ceil(side*factor*scale)*MM))
              for k,factor in enumerate((aspect,1/aspect))]
        if size not in out: out.append(size)
    return out

def points(lo,hi,mid):
    if lo>hi: return []
    step=max(MM, (hi-lo)//19)
    return sorted(set([lo,hi,max(lo,min(mid,hi)),*range(lo,hi,step)]))

def place(d,plan,variant,size,focus=(),keep=None,floor=None):
    c=d["c"]
    items=d["items"]
    graph=relationships(d)
    from .rulebook import active, OFFSET, early, blocks
    hard=[(r["metric"],b) for r,b,level in active(d) if level=="MUST" and "refs" in b] if "rules" in d else []
    poses=dict(c["fixed"])
    if keep: poses.update(keep)
    boxes={r:transform(items[r]["bbox"],p) for r,p in poses.items()}
    if any(feasible(c,size,r,b,boxes) for r,b in boxes.items()): return
    groups=plan["blocks"]
    group_idx={r:i for i,rs in enumerate(groups.values()) for r in rs}
    owner={r:g for g,rs in groups.items() for r in rs}
    if floor and any(not inside(b,floor["slots"][owner[r]]) for r,b in boxes.items()): return
    pairs=plan["near"]
    for a,b in pairs:
        graph[a][b]+=3
        graph[b][a]+=3
    from .circuits import local_links,on_side
    sides=d.get("circuit_policy",{}).get("sides",[])
    links_by_ref=local_links(d)
    anchors=d.get("circuit_policy",{}).get("anchors",[])
    order=list(dict.fromkeys([*focus,*plan["priority"],*anchors]))
    offsets={}
    budget=[max(80,len(items)*6)]
    pad_cache={}
    for r,item in items.items():
        for a in (0,90,180,270):
            offsets[r,a]={v["pin"]:rotate(v["x"],v["y"],a) for v in item["pads"]}
            pad_cache[r,a]=[(item["pins"].get(v['pin']),*rotate(v["x"],v["y"],a)) for v in item["pads"]]
    def domain(r):
        idx=group_idx.get(r,0)
        fraction=(2*idx+1)/max(2,2*len(groups))
        if variant=="reverse": fraction=1-fraction
        tx=int(size[0]*(.5 if variant=="vertical" else fraction))
        ty=int(size[1]*(fraction if variant=="vertical" else .5))
        slot=floor["slots"][owner[r]] if floor else [0,0,*size]
        if floor:
            tx,ty=(slot[0]+slot[2])//2,(slot[1]+slot[3])//2
            members=groups[owner[r]]
            pos=members.index(r)
            if variant=="horizontal": tx=slot[0]+(slot[2]-slot[0])*(2*pos+1)//(2*len(members))
            if variant=="vertical": ty=slot[1]+(slot[3]-slot[1])*(2*pos+1)//(2*len(members))
            if variant=="reverse": tx=slot[2]-(slot[2]-slot[0])*(2*pos+1)//(2*len(members))
        side=c["sides"].get(r)
        # Port positions are suggestions until specified as hard edge constraints.
        if r in plan.get("ports",{}) and not side:
            pref=plan["ports"][r]
            if pref in ("left","right"): tx=0 if pref=="left" else size[0]
            else: ty=0 if pref=="top" else size[1]
        connected=defaultdict(list)
        for s,(x,y,a) in poses.items():
            for name,dx,dy in pad_cache[s,a]:
                if name: connected[name].append((x+dx,y+dy))
        options=[]
        preferred=floor["directions"][owner[r]] if floor else 0
        for angle in (preferred,preferred+180,(preferred+90)%180,(preferred+90)%180+180):
            if any(angle not in row["angles"] for metric,row in hard if metric=="rotation" and r in row["refs"]):continue
            q=transform(items[r]["bbox"],[0,0,angle])
            links=[(dx,dy,connected[n],(3 if n in c["critical"] else 1))
                   for n,dx,dy in pad_cache[r,angle] if n in connected]
            targets=[]
            for k,s,j,weight in links_by_ref.get(r,[]):
                if s not in poses:continue
                u,v,o=poses[s]
                dx,dy=offsets[r,angle][k]
                i,jy=offsets[s,o][j]
                targets.append((u+i-dx,v+jy-dy,weight))
            relations=[]
            for s in sides:
                keys=[*s["axis"],s["pad"]]
                participants=[k.rsplit(".",1) for k in keys]
                if not any(t==r for t,j in participants) or not all(t==r or t in poses for t,j in participants):continue
                fixed={}
                moving={}
                for key,(t,j) in zip(keys,participants):
                    if t==r:moving[key]=offsets[r,angle][j]
                    else:
                        u,v,o=poses[t]
                        dx,dy=offsets[t,o][j]
                        fixed[key]=(u+dx,v+dy)
                relations.append((s,fixed,moving))
            edge=c['edge']
            xs=points(max(edge,slot[0])-q[0],min(size[0]-edge,slot[2])-q[2],tx)
            ys=points(max(edge,slot[1])-q[1],min(size[1]-edge,slot[3])-q[3],ty)
            if targets:
                # Include pad-aligned origins and exact courtyard/gap contacts, not just the coarse grid.
                ux,uy=set(xs),set(ys)
                for (k,s,j,_),(px,py,_) in zip((row for row in links_by_ref[r] if row[1] in poses),targets):
                    b=boxes[s]
                    ux.update((px,b[0]-q[2]-c["gap"],b[2]-q[0]+c["gap"]))
                    uy.update((py,b[1]-q[3]-c["gap"],b[3]-q[1]+c["gap"]))
                xs=sorted(x for x in ux if xs and xs[0]<=x<=xs[-1])
                ys=sorted(y for y in uy if ys and ys[0]<=y<=ys[-1])
            for metric,row in hard:
                if metric=="position" and r in row["refs"]:
                    x0,y0=[round(t*MM)-OFFSET for t in row["at"]]
                    if slot[0]<=x0+q[0] and x0+q[2]<=slot[2]:xs=sorted(set(xs+[x0]))
                    if slot[1]<=y0+q[1] and y0+q[3]<=slot[3]:ys=sorted(set(ys+[y0]))
            if side in ("left","right"): xs=xs[:1] if side=="left" else xs[-1:]
            if side in ("top","bottom"): ys=ys[:1] if side=="top" else ys[-1:]
            for x in xs:
                for y in ys:
                    b=[x+q[0],y+q[1],x+q[2],y+q[3]]
                    if feasible(c,size,r,b,boxes): continue
                    if any((x-poses[o][0])**2+(y-poses[o][1])**2>limit**2 for i,j,limit in c["limits"]
                           if r in (i,j) for o in [j if r==i else i] if o in poses): continue
                    reject=False
                    for metric,row in hard:
                        if r not in row["refs"]:continue
                        if metric=="position":
                            reject=hypot(x+OFFSET-row["at"][0]*MM,y+OFFSET-row["at"][1]*MM)>row["limit"]*MM
                        if metric in ("distance_min","distance_max"):
                            other=next(v for v in row["refs"] if v!=r)
                            if other in poses:
                                distance=hypot(x-poses[other][0],y-poses[other][1])/MM
                                reject=distance<row["limit"] if metric=="distance_min" else distance>row["limit"]
                        if reject:break
                    if reject:continue
                    score=sum(mult*min(hypot(x+dx-u,y+dy-v) for u,v in connected_pts)
                              for dx,dy,connected_pts,mult in links)
                    score+=sum(w*hypot(x-u,y-v) for u,v,w in targets)
                    for rel,known,moving in relations:
                        pts={**known,**{k:(x+u,y+v) for k,(u,v) in moving.items()}}
                        if not on_side(rel,pts):score+=10*MM
                    weight=4 if r in plan.get('ports',{}) else (.18 if variant=="compact" else .65)
                    score+=weight*hypot(x-tx,y-ty)
                    score+=sum(hypot(x-poses[s][0],y-poses[s][1]) for pair in pairs
                               if r in pair for s in pair if s!=r and s in poses)
                    if variant=="vertical": score+=abs(x-tx)*.4
                    elif variant!="compact": score+=abs(y-ty)*.4
                    score+=10000*int(angle%180!=preferred)
                    options.append((score,[x,y,angle],b))
        options.sort()
        # Keep alternatives that occupy distinct space, including both orientations.
        seen=set()
        for _,p,b in options:
            key=(p[0]//(2*MM),p[1]//(2*MM),p[2]%180)
            if key in seen: continue
            seen.add(key)
            yield p,b
            if len(seen)==10: break
    def visit():
        if len(poses)==len(items):
            return not any(blocks(v) for v in early(d,dict(poses=poses,size=size)))
        if budget[0]<=0: return False
        def priority(r):
            w=items[r]["bbox"]
            return (r in c["sides"],r in order,-order.index(r) if r in order else 0,
                    sum(w for k,s,j,w in links_by_ref.get(r,[]) if s in poses),
                    r in plan.get("ports",{}),sum(graph[r][s] for s in poses),
                    (w[2]-w[0])*(w[3]-w[1]),sum(graph[r].values()))
        r=max(sorted(set(items)-set(poses)),key=priority)
        for p,b in domain(r):
            budget[0]-=1
            poses[r]=p
            boxes[r]=b
            if visit(): return True
            del poses[r], boxes[r]
            if budget[0]<=0: break
        return False
    if visit():
        candidate=dict(size=size,poses=poses,variant=variant,affinities=pairs,floor=floor,blocks=groups)
        if not errors(d,candidate):
            candidate["id"]="P-"+digest([size,poses])[:12]
            candidate.update(evaluate(d,candidate,pairs))
            return candidate

def alternatives(d,plan,variants=VARIANTS,focus=(),base=None,region=False):
    for v in variants:
        keep=None
        if region and base:
            keep={r:p for r,p in base["poses"].items() if r not in focus}
        for wh in ([base['size']] if base else sizes(d,v)):
            floors,conflicts=fast_plans(d,plan,wh,v)
            detailed=[]
            for floor in floors:
                sol=place(d,plan,v,wh,focus,keep,floor)
                if sol: detailed.append(sol)
            if detailed:
                best=min(detailed,key=lambda s:s["cost"])
                best["search"]=dict(status="solved_feasible",stage_b=len(floors),feasible=len(detailed),
                                    rejected_partitions=conflicts[:2])
                yield best
                break

def compare(pool):
    def dominates(a,b):
        return all(x<=b[k] for k,x in a.items()) and any(x<b[k] for k,x in a.items())
    return [dict(id=p["id"],variant=p["variant"],size_mm=[v/MM for v in p["size"]],
                 cost=p["cost"],circuit_cost=p.get("circuit_cost",0),**p["metrics"],
                 pareto=not any(dominates(q["metrics"],p["metrics"]) for q in pool))
            for p in sorted(pool,key=lambda x:(x["cost"],x["id"]))]
