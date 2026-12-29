"""Joint routing for both polarities and both sides of series devices, single A only."""
from math import dist
from time import monotonic
from collections import defaultdict
from itertools import product
from .project import MM
from .router import NoRoute

def bundles(d):
    inner={t["outer"]:t["inner"] for t in d.get("fanout_order",{}).get("channels",[])}
    used=set()
    for p in d["joint"]["pairs"]:
        sides=[list(dict.fromkeys(z for n in p[s] for z in (n,inner.get(n)) if z)) for s in ("+","-")]
        if not sides[0] or len(sides[0])!=len(sides[1]):continue
        names=sides[0]+sides[1]
        if len(set(names))!=len(names) or not used.isdisjoint(names):continue
        if any(len(d["nets"].get(k,[]))<2 for k in names):continue
        used.update(names)
        yield list(zip(*sides))

def endpoints(own,other):
    # Main device pins before side branches. Repeated connector pins still all connect.
    common={p["ref"] for p in own}&{p["ref"] for p in other}
    if len(common)!=2:return list(own),False
    def nearest(q):
        return min(dist((q["x"],q["y"]),(u["x"],u["y"])) for u in other if u["ref"]==q["ref"])
    main=[min((q for q in own if q["ref"]==r),key=lambda t:(nearest(t),t["pin"])) for r in sorted(common)]
    return main+[q for q in own if q not in main],True

def quality(pairs,drawn):
    import shapely as sh
    lengths=[0.,0.]
    holes=[0,0]
    coupled=0.
    worst=0.
    for pair in pairs:
        runs=[]
        for j,n in enumerate(pair):
            ts,vs=drawn[n]
            if not ts:raise NoRoute("Empty pair leg",n)
            lines=[(z,sh.LineString([a,b])) for _,z,a,b,w in ts]
            runs.append(lines)
            lengths[j]+=sum(s.length for z,s in lines)/MM
            holes[j]+=len(vs)
        worst=max(worst,abs(sum(x.length for z,x in runs[0])-sum(x.length for z,x in runs[1]))/MM)
        for leg,other in (runs,runs[::-1]):
            for z in (0,1):
                ref=[x for layer,x in other if layer==z]
                if not ref:continue
                region=sh.union_all(ref).buffer(MM)
                coupled+=sum(x.intersection(region).length for layer,x in leg if layer==z)/MM
    skew=abs(lengths[0]-lengths[1])
    uncoupled=max(0,sum(lengths)-coupled)
    return dict(mm=[round(x,5) for x in lengths],vias=holes,skew=round(skew,5),worst_leg=round(worst,5),
                uncoupled=round(uncoupled,5),cost=round(sum(lengths)+uncoupled*2+skew*3+worst*2+
                10*sum(holes)+5*abs(holes[0]-holes[1]),5))

def paired(pairs,draw,done,deadline):
    """All legs commit as a unit. Trial geometry is visible only within that trial."""
    keys={n for p in pairs for n in p}
    if keys&set(done):raise ValueError("Partially committed channel")
    winners=[]
    log=[]
    # Two directions per section. Cap exponential growth for long series chains.
    orders=list(product((0,1),repeat=len(pairs))) if len(pairs)<=2 else [(0,)*len(pairs),(1,)*len(pairs)]
    for planar in (True,False):
        for order in orders:
            if monotonic()>=deadline:raise TimeoutError("Pair routing budget")
            try:
                for i in reversed(range(len(pairs))):
                    a,b=pairs[i][::(-1 if order[i] else 1)]
                    draw(a,paired_with=b,planar=planar)
                    draw(b,paired_with=a,planar=planar)
                work={k:done[k] for k in done if k in keys}
                m=quality(pairs,work)
                log.append(dict(planar=planar,order=list(order),metrics=m))
                winners.append((m["cost"],len(log)-1,work))
            except NoRoute as exc:
                log.append(dict(planar=planar,order=list(order),failed=exc.net,reason=str(exc)))
            finally:
                for k in keys:done.pop(k,None)
        if winners:break
    if not winners:
        exc=NoRoute("Neither pair order completed",pairs[0][0])
        exc.trials=log
        raise exc
    _,index,choice=min(winners)
    done.update(choice)
    return dict(sections=[list(x) for x in pairs],selected=index,trials=log)

def guard(old,new):
    """No purchase of a local improvement by silently growing a whole-board measure."""
    if not old.get("pin_evidence",{}).get("joint_version"):return []
    losses=[]
    if new.get("pin_evidence",{}).get("joint_version")!=old["pin_evidence"]["joint_version"]:return ["global:missing"]
    for k in ("mm","vias"):
        if new["total"][k]>old["total"][k]:losses.append("global:"+k)
    if new["area_mm2"]>old["area_mm2"]:losses.append("global:area")
    for k in ("signals","functional"):
        for f in ("gap_mm","longest_segment_gap_mm"):
            if new["pdn"][k][f]>old["pdn"][k][f]:losses.append(k+":"+f)
    return losses


def distribute(d,plan,parent,*,partial=False):
    """Resolve unfixed header banks together before locking connectors for local search."""
    from .compact import subtract,finish
    from .geometry import transform,rotate,feasible
    from .topology import crosses
    from .regional import pinmap,xy
    from copy import deepcopy
    c=d["c"]
    it=d["items"]
    fixed=set(c["fixed"])|set(c["sides"])
    ports=sorted((r for r in it if r not in fixed and not (partial and r in parent["poses"]) and "pinheader" in it[r]["fp"].lower()
                  and len(it[r]["pins"])>=4),key=lambda r:(-len(it[r]["pins"]),r))
    if not 2<=len(ports)<=8:return
    pins=pinmap(d)
    other={r:v for r,v in parent["poses"].items() if r not in ports}
    pos=defaultdict(list)
    for pin,t in pins.items():
        if t[0] in other:pos[t[2]].append(xy(t,other))
    blocked=set(d["joint"]["groups"]["ground"]+d["joint"]["groups"]["supply"])
    w,h=parent["size"]
    e=c["edge"]
    space=[(e,e,w-e,h-e)]
    boxes={r:transform(it[r]["bbox"],v) for r,v in other.items()}
    for b in c["keepouts"]:space=subtract(space,b,0)
    for b in boxes.values():space=subtract(space,b,c["gap"])
    states=[(0,other,boxes,space,[])]
    for r in ports:
        choices={}
        for score,poses,used,free,lines in states:
            for angle in (0,90,180,270):
                l,t,u,b=transform(it[r]["bbox"],[0,0,angle])
                sites=set()
                for X,Y,A,B in free:
                    if A-X<u-l or B-Y<b-t:continue
                    for x in (X-l,A-u,(X+A-l-u)//2):
                        for y in (Y-t,B-b,(Y+B-t-b)//2):
                            sites.add((x,y))
                delta=[(*rotate(*v[3:],angle),v[2]) for v in pins.values() if v[0]==r and v[2] not in blocked and pos[v[2]]]
                for x,y in sorted(sites):
                    box=(x+l,y+t,x+u,y+b)
                    if feasible(c,[w,h],r,box,used):continue
                    routes=[]
                    inset=min(x+l,w-x-u) if b-t>u-l else min(y+t,h-y-b)
                    cost=score+18*inset/MM
                    for i,j,n in delta:
                        a=(i+x,j+y)
                        dest=min(pos[n],key=lambda q:dist(a,q))
                        cost+=dist(a,dest)/MM+4*sum(crosses(a,dest,q,s) for q,s in lines+routes)
                        routes.append((a,dest))
                    key=tuple(tuple(poses[s]) for s in ports if s in poses)+((x,y,angle),)
                    choices[key]=(cost,dict(poses,**{r:[x,y,angle]}),dict(used,**{r:box}),free,box,lines+routes)
        states=[]
        for key in sorted(choices,key=lambda k:(choices[k][0],k))[:8]:
            score,poses,used,free,box,lines=choices[key]
            states.append((score,poses,used,subtract(free,box,c["gap"]),lines))
    for score,poses,*_ in states:
        if partial:
            yield {r:poses[r] for r in ports}
            continue
        q=deepcopy(parent)
        q["poses"]={r:poses[r] for r in parent["poses"]}
        q["search"].update(header_parent=parent["id"],header_estimate=round(score,4))
        out=finish(d,plan,q,q["search"]["decouple"])
        if out:
            yield out



def rank_delta(before,after):
    """Charge projected damage on the rest of the board before spending a route."""
    risk=0.
    for name,weight in (("wire",2),("critical_crossings",4),("all_crossings",.7),
                        ("bypass",4),("port_inset",4),("mismatch",8),
                        ("sensitive",5),("clock",5),("load",90)):
        risk+=max(0,after[name]-before[name])*weight
    return round(risk+after["score"],5)


def connected_gap(geometries):
    """Largest connected reference void along a net on one face, with no segment reset."""
    import shapely as sh
    lines=[t for item in geometries for t in sh.get_parts(item) if t.length]
    if not lines:return 0.
    tree=sh.STRtree(lines)
    seen=set()
    worst=0.
    for i in range(len(lines)):
        if i in seen:continue
        todo=[i]
        group=[]
        while todo:
            j=todo.pop()
            if j in seen:continue
            seen.add(j)
            group.append(lines[j])
            todo.extend(tree.query(lines[j],predicate="intersects").tolist())
        worst=max(worst,sh.union_all(group).length)
    return round(worst/MM,5)


def score_improves(before,after):
    return (sum(after["mm"])<=sum(before["mm"]) and after["skew"]<=before["skew"]
            and after["uncoupled"]<=before["uncoupled"] and after["worst_leg"]<=before["worst_leg"]
            and all(x<=y for x,y in zip(after["vias"],before["vias"])) and after["cost"]<before["cost"])

def polish(d,p,wire,deadline):
    """Rebuild both signs and reconnect displaced signal nets in a private transaction."""
    from .router import Space,route_one,split_taps,bevel
    from .power import prepare
    from .topology import protect,length
    from .protection import important
    from collections import Counter
    from shapely import LineString,MultiPoint
    pp=prepare(d,p)
    groups=defaultdict(list)
    for q in pp:groups[q["net"]].append(q)
    attempts=[]
    cache={}
    locked=protect(d)|set(important(d))
    for pairs in bundles(d):
        names={n for sec in pairs for n in sec}
        old={n:([t for t in wire["tracks"] if t[0]==n],[v for v in wire["vias"] if v[0]==n]) for n in names}
        if any(not rows[0] for rows in old.values()):continue
        source=quality(pairs,old)
        areas=[MultiPoint([(q['x'],q['y']) for n in section for q in groups[n]]).convex_hull.buffer(1.2*MM) for section in pairs]
        hits=Counter()
        for n,z,a,b,w in wire["tracks"]:
            if z or n in names or n in locked or len(groups[n])!=2:continue
            value=sum(LineString([a,b]).intersection(area).length for area in areas)
            if value:hits[n]+=value
        ranked=sorted(hits,key=lambda n:(-hits[n],n))[:5]
        options=[ranked[:i] for i in range(len(ranked)+1)]+[[n] for n in ranked[1:3]]
        candidates=[]
        event=dict(initial=source,adopted=False,choices=[],nets=sorted(names))
        attempts.append(event)
        for victims in options:
            if monotonic()+.3>=deadline:break
            moving=names|set(victims)
            others=[t for t in wire["tracks"] if t[0] not in moving]
            holes=[v for v in wire["vias"] if v[0] not in moving]
            work={}
            def draw(n,paired_with=None,planar=False):
                tracks=others+[t for ts,_ in work.values() for t in ts]
                vias=holes+[t for _,vs in work.values() for t in vs]
                sp=Space(d,p,n,pp,tracks,vias,wire["routing"]["grid_nm"])
                group=groups[n]
                if paired_with:
                    group,sp.main_first=endpoints(group,groups[paired_with])
                    sp.avoid_vias=True
                    sp.via_price=1900
                    sp.partner=[(z,LineString([a,b])) for _,z,a,b,w in work.get(paired_with,([],[]))[0]]
                sp.wave=True
                sp.cache=cache
                sp.stats=Counter()
                sp.routed=set()
                if planar:sp.policy=dict(sp.policy,via_allowed=False)
                work[n]=route_one(sp,group,False,0,deadline,0)
            check=dict(displaced=victims)
            event["choices"].append(check)
            try:
                log=paired(pairs,draw,work,deadline)
                check["pair"]=log["trials"][log["selected"]]
                for n in victims:draw(n)
            except (NoRoute,TimeoutError) as exc:
                check["reason"]=str(exc)
                continue
            tracks=split_taps([t for ts,_ in work.values() for t in ts])
            via=[v for _,vs in work.values() for v in vs]
            bevel(tracks,via,moving,maximum=200000)
            after=quality(pairs,{n:([t for t in tracks if t[0]==n],work[n][1]) for n in names})
            delta=round(length(others+tracks)-length(wire["tracks"]),5)
            extra=len(holes)+len(via)-len(wire["vias"])
            check.update(final=after,delta_mm=delta,delta_vias=extra)
            if score_improves(source,after) and delta<=0 and extra<=0:
                candidates.append((after["cost"],len(event["choices"])-1,others+tracks,holes+via))
        if candidates:
            _,index,tracks,via=min(candidates)
            event.update(adopted=True,selected=index)
            wire.update(tracks=tracks,vias=via)
    wire["routing"]["pair_rebuilds"]=attempts
    return wire



def shortcuts(d,p,wire,deadline):
    """Try a single-net shortcut only when no extra vias, length or new critical voids are introduced."""
    from .router import Space,route_one,Index
    from .power import prepare
    from .topology import protect,length
    from .protection import important
    from collections import Counter
    from shapely import LineString
    if d["c"]["layers"]!=4 or not d["c"]["planes"]:return wire
    pp=prepare(d,p)
    groups=defaultdict(list)
    for q in pp:groups[q["net"]].append(q)
    watch=set(important(d))|{n for pairs in bundles(d) for pair in pairs for n in pair}
    fixed=protect(d)|watch
    traces=wire["tracks"]
    holes=wire["vias"]
    eligible=[]
    for n,g in groups.items():
        if not n or n in fixed or len(g)!=2:continue
        old=length([t for t in traces if t[0]==n])
        excess=old-dist((g[0]['x'],g[0]['y']),(g[1]['x'],g[1]['y']))/MM
        if excess>1 or any(v[0]==n for v in holes):eligible.append((-excess,n))
    events=[]
    cache={}
    for _,n in sorted(eligible)[:32]:
        if monotonic()+.4>deadline:break
        other=[t for t in traces if t[0]!=n]
        vias=[v for v in holes if v[0]!=n]
        old=length([t for t in traces if t[0]==n])
        try:
            sp=Space(d,p,n,pp,other,vias,wire["routing"]["grid_nm"])
            sp.cache=cache
            sp.stats=Counter()
            sp.routed=set()
            sp.wave=True
            sp.via_price=360
            sp.holes=Index(sp.holes.rows+[(LineString([a,b]),sp.radius+d["c"]["clearance"]+20000,k)
                                    for k,z,a,b,w in other if k in watch],sp.hits)
            ts,vs=route_one(sp,groups[n],False,0,deadline,0)
        except (NoRoute,TimeoutError):continue
        gain=round(old-length(ts),5)
        removed=len(holes)-len(vias)-len(vs)
        if gain<0 or removed<0 or not (gain>.1 or removed):continue
        traces,holes=other+ts,vias+vs
        events.append(dict(net=n,saved_mm=gain,removed=removed))
    wire.update(tracks=traces,vias=holes)
    wire["routing"]["shortcuts"]=events
    return wire


def terminal_paths(d,metal):
    """Shortest centreline between common device pads, counted separately from branch copper."""
    from heapq import heappush,heappop
    from pcb_rules.topology import polygon
    import shapely as sh
    def path(n,ends):
        graph=defaultdict(list)
        terminal=defaultdict(set)
        def add(a,b,c):
            graph[a].append((b,c))
            graph[b].append((a,c))
        for z in metal.faces:
            for t in metal.tracks[n,z]:
                add((z,*t["a"]),(z,*t["b"]),t["length"])
        for pt,layers in metal.drills[n]:
            levels=[(z,*pt) for z in layers if (z,*pt) in graph]
            for a,b in zip(levels,levels[1:]):add(a,b,0)
        for z in metal.faces:
            for pad,poly in metal.pads[n,z]:
                if pad["ref"] not in ends:continue
                geom=polygon(poly)
                for node in graph:
                    if node[0]==z and geom.covers(sh.Point(node[1:])):terminal[pad["ref"]].add(node)
        queue=[]
        for start in terminal[ends[0]]:heappush(queue,(0,start))
        visited=set()
        while queue:
            value,node=heappop(queue)
            if node in visited:continue
            visited.add(node)
            if node in terminal[ends[1]]:return round(value/MM,5)
            for child,w in graph[node]:
                if child not in visited:heappush(queue,(value+w,child))
    rows=[]
    for pairs in bundles(d):
        sections=[]
        for a,b in pairs:
            ends=sorted({r for r,k in d["nets"][a]}&{r for r,k in d["nets"][b]})
            lengths=[path(n,ends) for n in (a,b)] if len(ends)==2 else [None,None]
            sections.append(dict(nets=[a,b],ends=ends,mm=lengths))
        total=[round(sum(row["mm"][i] for row in sections),5)
               if all(row["mm"][i] is not None for row in sections) else None for i in (0,1)]
        rows.append(dict(sections=sections,mm=total,skew_mm=round(abs(total[0]-total[1]),5) if None not in total else None))
    return rows
