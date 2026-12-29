"""Topological module closure and coordinated module replacement on verified layouts."""
from math import dist
from collections import defaultdict
from . import geometry as geo, regional, electrical, joint_placement as jp
from .project import MM,digest

PROMPT="""
Use mode module with "modules":["..."], "anchor":"...", "form":"fold|orbit|translate",
"turn":0, "radius":80 instead of moves. Pick 1..3 overlapping modules and a movable anchor.
Each includes ALL named members. Fixed mechanical terminals remain boundary conditions.
fold reassigns member sides and rotations by actual pad relationships. orbit rigidly turns
around the anchor then searches translations. translate uses a common shift, turn must be 0.
Use 0/90/180/270 relative turn. Radius 10..160 in 0.05 mm steps limits anchor displacement.
Inspect forecast: tree length is adjusted with observed detours. A displaced route can incur
collateral vias. A return path crossing a new split is not predicted by endpoint distance.
Prefer explicit registerable goals. Do not represent predictions as verification.
"""

def modules(d,p):
    groups=d["joint"]["groups"]
    poses=p["poses"]
    locked=regional.locked(d)
    rails=set(groups["supply"]+groups["ground"])
    pins=regional.pinmap(d)
    caps=defaultdict(set)
    for leg in electrical.assignments(d,poses):
        caps[leg["source"].split(".")[0]].add(leg["cap"].split(".")[0])
    data={}
    def put(kind,key,members,anchor):
        members=set(members)
        moving=members-locked
        if not 2<=len(moving)<=16 or anchor not in moving:return
        if any(t["members"]==sorted(members) for t in data.values()):return
        nets=defaultdict(set)
        for r in sorted(members):
            for k,n in d["items"][r]["pins"].items():
                if n not in groups["ground"] and r+"."+k in pins:nets[n].add(r)
        shared=sorted(n for n,v in nets.items() if len(v)>1)
        reach={anchor}
        for _ in members:
            for n in shared:
                if reach & nets[n]:reach.update(nets[n])
        if reach!=members:return
        data[kind+"-"+key]=dict(members=sorted(members),anchor=anchor,boundary=sorted(members&locked),
            links=shared,role=kind)
    for core,cs in sorted(caps.items()):put("power",core,cs|{core},core)
    for r,it in sorted(d["items"].items()):
        signal=set(it["pins"].values())-rails
        if it["fp"].lower().startswith("crystal"):
            # Oscillator, both load capacitors and resonator. MCU pins are external endpoints.
            put("clock",r,{r}|{c for n in signal for c,i in d["nets"][n] if c.startswith("C")},r)
        if len(it["pins"])<3 or r in locked:continue
        stage={r}|caps[r]
        for n in sorted(signal):
            endpoints={c for c,i in d["nets"][n]}
            if len(endpoints)>6:continue
            passive={c for c in endpoints if len(d["items"][c]["pins"])==2 and c not in locked}
            if passive and len(passive)>=2:
                put("branch",r+"."+min(i for c,i in d["nets"][n] if c==r),passive|{r},r)
            stage.update(passive)
        if len(stage)>=3:put("stage",r,stage,r)
    # Passive paths between ports or active stages, without merging through global rails.
    free={r for r,it in d["items"].items() if len(it["pins"])==2 and r not in locked}
    while free:
        todo=[min(free)]
        seen=set()
        while todo:
            r=todo.pop()
            if r not in free:continue
            free.remove(r)
            seen.add(r)
            for n in sorted(set(d["items"][r]["pins"].values())-rails):
                if len(d["nets"][n])<=4:todo.extend(c for c,i in d["nets"][n] if c in free)
        if len(seen)>=2:put("chain",min(seen),seen,min(seen))
    for key,m in sorted(d["c"]["blocks"].items()):
        if set(m)-locked:put("specified",key,m,min(set(m)-locked))
    return data

def predict(d,p,q):
    """Use the actual base, never the unrelated initial packing of the current phase."""
    from . import consequences
    s=d["workpiece"]["snapshot"]
    wire=s["copper"]
    prior=dict(status="PASS",metrics=d["workpiece"]["measurements"])
    c=q["search"]["coordination"]
    bound=c["mode"]=="trim"
    ref=consequences.hints(d,p,[q],prior,[])["options"][q["id"]]
    impact=consequences.copper_envelope(d,p,[q],prior,wire)["layouts"][q["id"]]
    changes={k:v for k,v in c["loop_delta_mm"].items() if k in d["workpiece"]["loops"].values()}
    # Keep geometric estimates separate from pre-known segment savings.
    loops={}
    pins=regional.pinmap(d)
    for leg in electrical.assignments(d,p["poses"]):
        key=leg["source"]
        if key not in changes or d["workpiece"]["loops"].get(leg["cap"].split(".")[0])!=key:continue
        def back(ps):
            return min((dist(regional.xy(pins[leg["ground"]],ps),regional.xy(pins[t],ps))/MM for t in leg["returns"]),default=0.)
        loops[key]=dict(loop_mm=changes[key],return_mm=round(back(q["poses"])-back(p["poses"]),5))
    delta=-sum(c["trim_mm"].values()) if bound else ref["wire_delta_mm"]
    return dict(wire_mm=round(delta,5),via_conflicts=impact["overlapped_vias"],
         interrupted=impact["untouched_nets_disrupted"][:10],critical=impact["critical_nets_disrupted"][:10],
         gap_at_old_coverage_mm=ref["functional_gap_if_coverage_unchanged"],loop_estimates=loops,
         crossing_change=ref["same_face_crossing_delta"],locked_vias=bound,
         risk="repour" if bound else "exposed" if impact["displaced_tracks"] or impact["overlapped_vias"] else "reroute",
         origin=p["id"])

def build(d,plan,req):
    from .compose import STEP,effects
    from .challenge import allowed
    w=d["workpiece"]
    p=w["snapshot"]["candidate"]
    expected={"kind","mode","base","modules","anchor","form","turn","radius"}
    if set(req)!=expected or req["base"]!=p["id"]:raise ValueError("Stale module plan")
    book=modules(d,p)
    ids=req["modules"]
    if (type(ids)!=list or not 1<=len(ids)<=3 or any(type(k)!=str or k not in book for k in ids)
        or len(set(ids))!=len(ids)):raise ValueError("Unknown or duplicate module")
    refs=set()
    for k in ids:
        group=set(book[k]["members"])-regional.locked(d)
        if refs and not refs&group:raise ValueError("Disjoint stages")
        refs.update(group)
    anchor=req["anchor"]
    turn,form,lim=req["turn"],req["form"],req["radius"]
    if (type(anchor)!=str or anchor not in refs or not 2<=len(refs)<=16 or
        type(turn)!=int or turn not in (0,90,180,270) or form not in ("fold","translate","orbit")
        or (form=="translate" and turn) or type(lim)!=int or not 10<=lim<=160):
        raise ValueError("Invalid module transform")
    base=p["poses"]
    pins=regional.pinmap(d)
    links=defaultdict(list)
    rails=set(d["joint"]["groups"]["ground"])
    for n,rows in sorted(d["nets"].items()):
        if n in rails or len(rows)>12:continue
        ends=[pins[r+"."+k] for r,k in rows if r+"."+k in pins]
        for a in ends:
            if a[0] in refs:
                for b in ends:
                    if a[0]!=b[0]:links[a[0]].append((a,b,(2 if b[0] in refs else 1)/max(1,len(ends)-1)))
    for r,edges in electrical.restraints(d,base).items():
        for a,b,weight,kind in edges:
            i,j=pins[a],pins[b]
            if i[0] in refs:links[i[0]].append((i,j,weight))
            if j[0] in refs:links[j[0]].append((j,i,weight))
    def box(r,v):return geo.transform(d["items"][r]["bbox"],v)
    other={r:v for r,v in base.items() if r not in refs}
    bb={r:box(r,v) for r,v in other.items()}
    def cost(r,v,ps):
        here={**ps,r:v}
        return sum(t*dist(regional.xy(a,here),regional.xy(b,here))/MM for a,b,t in links[r] if b[0] in ps)
    x,y,o=base[anchor]
    # Reserve every member together. No prefix of a placement can be committed.
    states=[]
    for mag in sorted({0,5,10,lim//2,lim}):
        for i,j in ([(0,0)] if not mag else [(1,0),(-1,0),(0,1),(0,-1),(1,1),(-1,1),(1,-1),(-1,-1)]):
            v=[x+i*mag*STEP,y+j*mag*STEP,(o+turn)%360]
            if not geo.feasible(d["c"],p["size"],anchor,box(anchor,v),bb):
                states.append((cost(anchor,v,other),{**other,anchor:v},{**bb,anchor:box(anchor,v)}))
    if not states:return
    if form=="fold":states=sorted(states,key=lambda t:t[0])[:7]
    pending=refs-{anchor}
    while pending:
        r=min(pending,key=lambda r:(-sum(weight for a,b,weight in links[r] if b[0] in refs-pending),
                                    -len(d["items"][r]["pads"]),r))
        pending.remove(r)
        pool=[]
        tx,ty,angle=base[r]
        for score,ps,boxes in states:
            u,v,_=ps[anchor]
            dx,dy=geo.rotate(tx-x,ty-y,turn)
            possible={(u+dx,v+dy,(angle+turn)%360)}
            if form=="fold":
                possible.add(tuple(base[r]))
                # Rebuild adjacent to actual electrical contacts, across all four sides.
                targets=sorted((t for t in links[r] if t[1][0] in ps),key=lambda t:(-t[2],t[1]))[:3]
                for a,b,_ in targets:
                    l,t,h,k=boxes[b[0]]
                    gx,gy=regional.xy(b,ps)
                    for rot in (0,90,180,270):
                        x0,y0,x1,y1=box(r,[0,0,rot])
                        ax,ay=geo.rotate(*a[3:],rot)
                        gap=d["c"]["gap"]+200000
                        possible.update([(l-x1-gap,gy-ay,rot),(h-x0+gap,gy-ay,rot),
                                         (gx-ax,t-y1-gap,rot),(gx-ax,k-y0+gap,rot)])
            for a,b,rot in sorted(possible):
                pose=[a,b,rot]
                rect=box(r,pose)
                if geo.feasible(d["c"],p["size"],r,rect,boxes):continue
                value=score+cost(r,pose,ps)+.04*dist(pose[:2],base[r][:2])/MM
                pool.append((value,{**ps,r:pose},{**boxes,r:rect}))
        states=sorted(pool,key=lambda v:v[0])[:10 if form=="fold" else 40]
        if not states:return
    options=[]
    before=electrical.forecast(d,p)
    for _,ps,_ in sorted(states,key=lambda v:v[0])[:8]:
        moves=jp.move_list(base,ps,{r:"anchor" if r==anchor else "member" for r in refs})
        if len(moves)<2 or (form!="fold" and len(moves)!=len(refs)):continue
        if form=="fold" and not any((ps[r][0]-ps[anchor][0],ps[r][1]-ps[anchor][1],ps[r][2])!=
            (base[r][0]-x,base[r][1]-y,base[r][2]) for r in refs-{anchor}):continue
        entry=dict(kind=req["kind"],mode="module",parent=p["id"],intent=req,source_board=w["pcb"],
            members=sorted(refs),moves=moves,trim_mm={},copper=None)
        q=jp.materialize(d,plan,p,ps,entry)
        if not q or not allowed(d,q["id"]):continue
        entry.update(effects(d,p,ps))
        val=electrical.forecast(d,q)
        penalties=sum(v>0 for v in entry["loop_delta_mm"].values())+sum(v>0 for v in entry["contact_delta_mm"].values())
        priority=(penalties,sum(val[k]>before[k] for k in ("clock","mismatch","critical_crossings")),
                  val["score"],q["id"])
        if d.get("incremental_version")==31 and req["kind"]=="compose":
            from .incremental import placement_penalty
            priority=(penalties,*placement_penalty(d,q),*priority[1:])
        options.append((priority,q))
    if options:return min(options,key=lambda pair:pair[0])[1],None

