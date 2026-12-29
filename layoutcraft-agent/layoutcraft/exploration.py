"""Bounded, reversible joint placement and route-derived soft constraints (v26)."""
from collections import Counter,defaultdict
from math import dist
from . import electrical,regional,joint_placement as jp
from .geometry import transform,rotate,errors,mst
from .project import MM,digest
from .compact import subtract

PROMPT="""
joint_moves with kind=expand or relieve record legal, provisional steps, not routed outcomes.
A route_constraint uses the failed net, its pin tree, restart counts and observed blockers.
Prefer an alternative relieving the measured bottleneck without losing the incumbent.
Projected pressure is a search proxy. Do not declare the issue repaired until rerouting."""

def feedback(d,row,causes=None):
    if not row or row["status"]!="NO_ROUTE":return
    log=row.get("search_log") or {}
    repairs=log.get("local_repairs") or []
    counts=Counter(s.get("net") for s in log.get("restarts") or [])
    def eligible(n):
        return n not in d["c"]["planes"] and len(d["nets"].get(n,()))>=2
    n=next((k for k in [*(causes or {}).get("promote",[]),row.get("net"),log.get("target"),*(k for k,_ in counts.most_common())] if eligible(k)),None)
    if not n:return
    obstacles=Counter()
    protected=set()
    for s in repairs:
        if s.get("target")==n:
            obstacles.update(s.get("blockers") or {})
            protected.update(s.get("protected") or [])
    return dict(parent=row["id"],net=n,blockers=dict(obstacles.most_common(5)),
                protected=sorted(protected),restarts={k:v for k,v in counts.items() if eligible(k)},
                basis="reduce obstructed pad tree and span, then reroute",evidence=digest(log))

def exempt(d):
    headers={r for r in regional.locked(d) if "pinheader" in d["items"][r]["fp"].lower()
             and "vertical" in d["items"][r]["fp"].lower()}
    return (regional.locked(d)-headers)|set(d["c"]["fixed"])|set(d["c"]["sides"])

def explore(d,plan,p,check,*,constraint=None,branch=None):
    """Expand from actual pin links, offending nets and physical neighbours.
    The second frontier always starts at the intermediate pose. No state is written.
    """
    pins=regional.pinmap(d)
    c=d["c"]
    poses=p["poses"]
    w,h=p["size"]
    skip=exempt(d)
    nets=defaultdict(list)
    for key,data in sorted(pins.items()):nets[data[2]].append(key)
    families=list(jp.groups(d,poses))
    edges=[t for rows in electrical.restraints(d,poses).values() for t in rows]
    roles={r:v for _,_,g,_ in reversed(families) for r,v in g.items()}
    target=constraint and constraint["net"]
    if target:
        if len(nets[target])<2:return []
        start={pins[k][0] for k in nets[target]}
        core=target
    elif branch:
        core=branch["search"]["coordination"]["core"]
        start=next(set(g) for a,_,g,_ in families if a==core)
    elif families:
        core,_,g,_=families[0]
        start=set(g)
    else:return []
    refnets={r:set(it["pins"].values()) for r,it in d["items"].items()}
    ground=set(d["joint"]["groups"]["ground"])
    related=set.union(*(refnets[r] for r in start))-ground
    def box(r,pos):return transform(d["items"][r]["bbox"],pos)
    def spread(r,pos):
        a,b,u,v=box(r,pos)
        return min(a,b,w-u,h-v)
    def paircost(t,state):return electrical.edge_cost(pins,state,[t])
    def reach(key,state):return regional.xy(pins[key],state)
    def tree(n,state):
        return list(mst([reach(k,state) for k in nets[n]]))
    def segment(pt,a,b):
        x,y=pt
        dx,dy=b[0]-a[0],b[1]-a[1]
        u=max(0,min(1,((x-a[0])*dx+(y-a[1])*dy)/max(1,dx*dx+dy*dy)))
        return dist(pt,(a[0]+dx*u,a[1]+dy*u))/MM
    # Frozen failed-net constraint, re-evaluated at every trial pose.
    obstacles=[]
    if target:
        for n,weight in constraint["blockers"].items():
            for key in nets[n]:
                obstacles.append((key,1+min(3,weight/100)+(n in constraint["protected"])))
    def pressure(state):
        if not target:return 0
        segments=tree(target,state)
        demand=sum(dist(a,b)/MM for a,b in segments)
        for k,weight in obstacles:
            gap=min(segment(reach(k,state),a,b) for a,b in segments)
            demand+=weight*max(0,1.4-gap)
        return round(demand,5)
    def grow(scope,state):
        ranks=Counter()
        for a,b,weight,role in edges:
            r,s=pins[a][0],pins[b][0]
            if (r in scope)!=(s in scope):
                ranks[s if r in scope else r]+=10+paircost((a,b,weight,role),state)
        if target:
            for n,weight in constraint["blockers"].items():
                for k in nets[n]:ranks[pins[k][0]]+=min(80,weight*.3)
            for n,count in constraint["restarts"].items():
                for k in nets[n]:ranks[pins[k][0]]+=count*2
        for r in sorted(set(poses)-scope-skip):
            closest=min(dist(state[r][:2],state[s][:2]) for s in scope)/MM
            common=related&refnets[r]
            coupling=sum(12/max(2,len(nets[n])) for n in sorted(common))
            if common or closest<8:ranks[r]+=coupling+14/(1+closest)
        candidates=sorted(set(ranks)-scope-skip,key=lambda r:(-ranks[r],r))
        if not candidates:return set()
        more=set(candidates[:3])
        for _,_,group,_ in families:
            if more.intersection(group) and not scope.intersection(group):
                more.update(sorted(set(group)-skip)[:4])
                break
        return more-scope-skip
    initial=branch["poses"] if branch else poses
    more=grow(start,initial)
    active=(start|more)-skip
    if not active:return []
    links=[t for t in edges if {pins[t[0]][0],pins[t[1]][0]}&active]
    affected=sorted({n for r in active for n in refnets[r]-ground if 1<len(nets[n])<=6})
    def value(state):
        wire=sum(dist(a,b)/MM for n in affected for a,b in tree(n,state))
        spans=electrical.edge_cost(pins,state,links)
        relief=pressure(state)
        return dict(score=round(.45*wire+spans+14*relief,5),link_cost=round(spans,5),
                    fanout_mm=round(wire,5),pressure=relief)
    def rank(r):
        return (-sum(paircost(t,initial) for t in links if r in (pins[t[0]][0],pins[t[1]][0])),r)
    def variants(state,r):
        e=c["edge"]
        free=[(e,e,w-e,h-e)]
        for rect in c["keepouts"]:free=subtract(free,rect,0)
        for other in sorted(state):
            if other!=r:free=subtract(free,box(other,state[other]),c["gap"])
        x,y,angle=state[r]
        header=r in regional.locked(d)
        related_edges=[]
        for a,b,_,_ in links:
            if pins[a][0]==r:related_edges.append((a,b))
            elif pins[b][0]==r:related_edges.append((b,a))
        if target:
            for k in nets[target]:
                if pins[k][0]==r:
                    others=[u for u in nets[target] if pins[u][0]!=r]
                    if others:related_edges.append((k,min(others,key=lambda u:dist(reach(u,state),reach(k,state)))))
        proposals=set()
        for a in (angle,(angle+180)%360,(angle+90)%360,(angle+270)%360):
            l,t,u,v=box(r,[0,0,a])
            goals=[(x,y)]
            if a==angle:
                goals.extend((x+i*MM,y+j*MM) for i,j in ((1,0),(-1,0),(0,1),(0,-1),(3,0),(-3,0),(0,3),(0,-3)))
            for own,other in related_edges[:5]:
                i,j=rotate(*pins[own][3:],a)
                tx,ty=reach(other,state)
                goals.append((tx-i,ty-j))
            for gx,gy in goals:
                possible=((min(max(gx,L-l),U-u),min(max(gy,T-t),V-v),a)
                    for L,T,U,V in free if U-L>=u-l and V-T>=v-t)
                q=min(possible,key=lambda v:dist(v[:2],(gx,gy)),default=None)
                if q is None or list(q)==state[r]:continue
                if header and spread(r,q)>spread(r,poses[r]):continue
                proposals.add(q)
        for pos in sorted(proposals):
            trial={**state,r:list(pos)}
            if not errors(d,dict(poses=trial,size=p["size"])):yield trial
    def record(state):
        return dict(id="P-"+digest([p["size"],state])[:12],members=sorted(r for r in poses if state[r]!=poses[r]),
                    **value(state))
    before=value(poses)
    def advance(state,refs):
        options=[]
        for r in refs:
            check()
            for z in variants(state,r):
                meta=record(z)
                if meta["members"]:options.append((meta,z))
        options.sort(key=lambda t:(t[0]["score"],t[0]["id"]))
        return options
    first=sorted(start-skip,key=rank)[:4]
    next_refs=sorted(more,key=rank)[:5]
    if branch:front=[(record(initial),initial)]
    else:
        trials=advance(poses,first or next_refs)
        front=trials[:1]
        # Give one non-improving intermediate a chance, including congestion relief.
        extra=next((t for t in trials[1:] if t[0]["score"]>=before["score"]),None)
        if extra:front.append(extra)
    options=[]
    for step,state in front:
        choices=advance(state,next_refs or first)
        for meta,z in choices:
            if len(meta["members"])<2 or (more and not more.intersection(meta["members"])):continue
            if target and meta["pressure"]>=before["pressure"]:continue
            options.append((meta,step,z))
            break
        if target and step["pressure"]<before["pressure"]:options.append((step,None,state))
    result=[]
    for meta,step,state in sorted(options,key=lambda t:(t[1] is None,t[0]["score"],t[0]["id"])):
        roles2={r:roles.get(r,"neighbour") for r in poses}
        entry=dict(kind="relieve" if target else "expand",core=core,parent=p["id"],
            moves=jp.move_list(poses,state,roles2),before=before,after=value(state),
            steps=[step,meta] if step else [meta],seed=sorted(start),added=sorted(more),
            route_constraint=constraint)
        q=jp.materialize(d,plan,p,state,entry)
        if q and q["id"] not in {r["id"] for r in result}:result.append(q)
        if len(result)==2:break
    return result

def offer_repairs(d,plan,pool,last,check,causes=None):
    hint=feedback(d,last,causes)
    if not hint or len(pool)>=32:return []
    offers=explore(d,plan,pool[hint["parent"]],check,constraint=hint)
    return [q for q in offers if q["id"] not in pool][:32-len(pool)]

def extend(d,plan,parents,choices,ordinary,check):
    alternatives={}
    for k in parents[:3]:
        p=choices[k]
        family=next(iter(jp.groups(d,p["poses"])),None)
        # A legal joint move can temporarily worsen the local objective.
        if family:
            provisional=jp.proposal(d,plan,p,family,check,wide=True,explore=True)
            for q in explore(d,plan,p,check,branch=next(iter(provisional),None)):
                if q["id"] not in choices:alternatives.setdefault(q["id"],q)
    def score(q):
        t=electrical.forecast(d,q)
        return (t["score"]+60*t["load"],q["id"])
    seen=set()
    out=[]
    for q in sorted(alternatives.values(),key=score):
        k=q["search"]["coordination"]["parent"]
        if k not in seen:out.append(q)
        seen.add(k)
    return out[:3]+ordinary[:2]
