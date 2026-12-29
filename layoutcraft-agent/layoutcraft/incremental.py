"""Incremental copper search between verified placements, with immutable cut boundaries."""
from collections import Counter,defaultdict
from copy import deepcopy
from math import dist
from time import monotonic
from shapely import Point,LineString,Polygon
from . import compose,power,router
from .project import digest,MM
from .router import NoRoute,Index

def length(rows):
    return sum(dist(t[2],t[3]) for t in rows)/MM

def centered_mm(tracks,lands):
    """Count lead-in to a moved plated pad centre on every terminated branch."""
    correction=0.
    for _,z,a,b,_ in tracks:
        for point in (a,b):
            for q in lands:
                if q["plated"] and z in q["copper"] and q["copper"][z].covers(Point(point)):
                    correction+=dist(point,(q["x"],q["y"]))
                    break
    return length(tracks)+correction/MM

def targets(d,p):
    w=d.get("workpiece")
    c=p.get("search",{}).get("coordination",{})
    if not w or c.get("kind")!="compose" or c.get("mode") not in ("module","repack","pull"):
        return None
    old=w["snapshot"]["candidate"]
    if not compose.compatible(d) or c["source_board"]!=w["pcb"] or c["parent"]!=old["id"]:
        raise ValueError("Stale incremental reference")
    if p["size"]!=old["size"] or set(p["poses"])!=set(old["poses"]):
        raise ValueError("Incompatible incremental geometry")
    return {r for r,x in p["poses"].items() if old["poses"][r]!=x}

class LocalSpace(router.Space):
    """Expose multiple legal land contacts. Retained vias have a single fixed entry face."""
    def terminals(self,q):
        if "anchor" in q:
            x,y,z=q["anchor"]
            if x%self.step or y%self.step or z not in self.faces or not self.lines[z].free(Point(x,y)):
                raise NoRoute("Blocked cut boundary",self.net)
            return {(x//self.step,y//self.step,z)}
        nodes=super().terminals(q)
        if q["ref"] in self.moving and q["plated"]:
            for x,y,z in sorted(nodes):
                land=q["copper"][z]
                r=land.boundary.distance(Point(self.xy((x,y,z))))
                span=int(.64*r/self.step)
                for dx,dy in router.DIRECTIONS:
                    at=(x+dx*span,y+dy*span,z)
                    tip=Point(self.xy(at))
                    if (self.inside(at,self.width/2) and self.lines[z].free(tip)
                        and land.covers(tip) and land.boundary.distance(tip)>=self.width/2):
                        nodes.add(at)
        return nodes

def affected(d,pp,moving,wire):
    """Classify pad/track and pad/via collisions using actual layer geometry."""
    hit=defaultdict(set)
    holes=defaultdict(set)
    radius=d["c"].get("via_nm",[router.VIA])[0]/2
    changed=[q for q in pp if q["ref"] in moving]
    for i,(n,z,a,b,h) in enumerate(wire["tracks"]):
        pol=d["policy"][n]
        for q in changed:
            if z not in q["copper"] or n==q["net"]:continue
            if q["copper"][z].distance(LineString([a,b]))<=h/2+router.npth_margin(q,pol["pad_gap"])+1000:
                hit[n].add(i)
    for n,v in wire["vias"]:
        margin=d["policy"][n]["pad_gap"]+radius+1000
        if any(g.distance(Point(v))<=margin for q in changed for g in q["copper"].values()):
            holes[n].add(tuple(v))
    return hit,holes

def cut(n,wire,bad,blocked,old,new,moving,release=()):
    """Grow across same-face segments. Stop at plated boundaries unless explicitly released."""
    ts={i:t for i,t in enumerate(wire["tracks"]) if t[0]==n}
    via={tuple(v) for k,v in wire["vias"] if k==n}
    index=defaultdict(set)
    for i,(_,z,a,b,_) in ts.items():
        for at in (a,b):index[z,tuple(at)].add(i)
    def pad_hits(q):
        return {i for i,t in ts.items() if t[1] in q["copper"] and
                any(q["copper"][t[1]].covers(Point(x)) for x in t[2:4])}
    origins=[(j,pad_hits(q)) for j,q in enumerate(old) if q["net"]==n]
    take=set(bad)
    for j,links in origins:
        if old[j]["ref"] in moving:take.update(links)
    removed=set(blocked)|set(release)
    for v in removed:
        for z in (0,1):take.update(index[z,v])
    todo=list(take)
    while todo:
        t=ts[todo.pop()]
        for x in t[2:4]:
            more=index[t[1],tuple(x)]-take
            todo.extend(more)
            take.update(more)
    group=[new[j] for j,links in origins if links&take or old[j]["ref"] in moving]
    for at in sorted(via-removed):
        faces=[z for z in (0,1) if index[z,at]&take]
        if len(faces)==2:
            removed.add(at)
        elif faces:
            group.append(dict(ref="@cut",pin=str(at),copper={},plated=False,anchor=(*at,faces[0])))
    if len(group)<2 or not take:raise NoRoute("Unsupported boundary",n)
    return take,removed,group

def plane_stubs(d,p,moving,old,new,wire):
    """Move a plane leaf only. Never re-synthesize the global ground tree."""
    tracks=wire["tracks"]
    for a,b in zip(old,new):
        n=a["net"]
        if n not in d["c"]["planes"] or a["ref"] not in moving or a["plated"]:continue
        ends=[(t,i) for t in tracks if t[0]==n and t[1] in a["copper"] for i in (2,3)
              if a["copper"][t[1]].covers(Point(t[i]))]
        if len(ends)!=1:raise NoRoute("Not an isolated plane terminal",n)
        t,i=ends[0]
        start=t[5-i]
        at=[x+b[k]-a[k] for x,k in zip(t[i],("x","y"))]
        if not b["copper"][t[1]].covers(Point(at)) or router.heading(start,at) is None:
            raise NoRoute("Unsupported plane leaf direction",n)
        old_length=dist(start,t[i])
        t[i]=at
        # Translate a via with its leaf. If it also serves one other stub,
        # rejoin the fixed land without lengthening that return or adding a hole.
        if [n,start] in wire["vias"]:
            slide(d,p,new,wire,t,start,[b[k]-a[k] for k in ("x","y")])
        if dist(t[2],t[3])>old_length:raise NoRoute("Longer plane leaf",n)
        check=router.Space(d,p,n,new,[x for x in tracks if x[0]!=n],
                           [x for x in wire["vias"] if x[0]!=n],1,reserve_width=t[4])
        if not check.free((*t[2],t[1]),(*t[3],t[1])):raise NoRoute("Plane leaf clearance",n)

def slide(d,p,pp,wire,leaf,via,delta):
    from .steer import spans
    n,z,_,_,width=leaf
    dest=[v+x for v,x in zip(via,delta)]
    others=[u for u in wire["tracks"] if u[0]==n and u is not leaf]
    arm=[]
    tail=via
    def land(pt):
        return any(q["net"]==n and z in q["copper"] and q["copper"][z].covers(Point(pt)) for q in pp)
    for depth in range(3):
        incident=[t for t in others if t not in arm and tail in t[2:4]]
        if not incident and not arm:break
        if len(incident)!=1 or incident[0][1]!=z or incident[0][4]!=width:return
        part=incident[0]
        arm.append(part)
        tail=part[2] if tail==part[3] else part[3]
        if land(tail):break
        if [n,tail] in wire["vias"]:return
    else:return
    rest=[v for v in wire["vias"] if v!=[n,via]]
    sp=router.Space(d,p,n,pp,[t for t in wire["tracks"] if t[0]!=n],rest,1,reserve_width=width)
    if not sp.via((*dest,z)):return
    paths=[[]] if not arm else list(spans(tuple(tail),tuple(dest)))
    for path in paths:
        repl=[[n,z,list(a),list(b),width] for a,b in zip(path,path[1:])]
        if length(repl)>length(arm) or any(not sp.free((*a,z),(*b,z)) for _,_,a,b,_ in repl):continue
        for t in arm:wire["tracks"].remove(t)
        wire["tracks"].extend(repl)
        wire["vias"]=rest+[[n,dest]]
        leaf[2 if leaf[2]==via else 3]=dest
        return

class Problem:
    def __init__(self,d,p):
        self.d,self.p=d,p
        self.moving=targets(d,p)
        if not self.moving:raise NoRoute("No incremental motion")
        snapshot=d["workpiece"]["snapshot"]
        self.w=snapshot["copper"]
        self.step=self.w["routing"]["grid_nm"]
        if not 0<self.step<=100000:raise NoRoute("Unsupported incremental grid")
        # Pose dictionaries can have different insertion orders after a replay.
        # Bind using reference plus library pad order, including duplicated pins.
        refs=sorted(p["poses"],key=lambda r:(r in self.moving,
                    not any(q["plated"] for q in d["items"][r]["pads"]),r))
        self.old=power.prepare(d,dict(poses={r:snapshot["candidate"]["poses"][r] for r in refs}))
        self.pp=power.prepare(d,dict(poses={r:p["poses"][r] for r in refs}))
        self.critical=d["workpiece"]["measurements"]["pdn"]["critical"]
        if any(d["items"][r].get("rule_areas") for r in self.moving):
            raise NoRoute("Moving footprint keepout")
        self.center_limits={n:centered_mm([t for t in self.w["tracks"] if t[0]==n],
            [q for q in self.old if q["net"]==n and q["ref"] in self.moving]) for n in self.critical}
        self.hit,self.holes=affected(d,self.pp,self.moving,self.w)
        self.direct={q["net"] for q in self.pp if q["ref"] in self.moving and q["net"] and len(d["nets"][q["net"]])>1}
        self.nets=(self.direct-set(d["c"]["planes"]))|self.hit.keys()|self.holes.keys()
        g=d["joint"]["groups"]
        frozen=set(g["supply"]+g["logic"]+g["phase"]+g["ground"]+g["diff"])
        frozen.update(x["inner"] for x in d.get("fanout_order",{}).get("channels",[]))
        if self.nets&frozen:raise NoRoute("Protected power or coupled boundary",min(self.nets&frozen))
        if not self.nets or len(self.nets)>12:raise NoRoute("Local network bound")
        self.zones=[(0 if t["layer"]=="F.Cu" else 1,Polygon(t["outline"]),t["clearance"])
                    for t in self.w.get("local_zones",[]) if t["net"] in g["supply"]+g["phase"]]
        self.cache={}
        self.counts=Counter()
        self.order=sorted(self.nets,key=lambda n:(n not in self.critical,
            self.w["routing"]["order"].index(n) if n in self.w["routing"].get("order",[]) else 999,n))

    def seed(self,release):
        plans={n:cut(n,self.w,self.hit[n],self.holes[n],self.old,self.pp,self.moving,release.get(n,())) for n in self.order}
        take=set.union(*(v[0] for v in plans.values()))
        work=deepcopy(self.w)
        work["tracks"]=[t for i,t in enumerate(work["tracks"]) if i not in take]
        work["vias"]=[v for v in work["vias"] if v[0] not in plans or tuple(v[1]) not in plans[v[0]][1]]
        plane_stubs(self.d,self.p,self.moving,self.old,self.pp,work)
        return work,plans

    def draw(self,n,group,tracks,vias,end,attempt=0,price=630,shield=True):
        if monotonic()>=end:raise TimeoutError("Incremental deadline")
        sp=LocalSpace(self.d,self.p,n,self.pp,[t for t in tracks if t[0]!=n],
                      [v for v in vias if v[0]!=n],self.step)
        sp.moving=self.moving
        sp.wave=True
        sp.cache=self.cache
        sp.routed=self.nets
        sp.stats=self.counts
        sp.via_price=price
        fixed=[tuple(at) for k,at in vias if k==n]
        extra=[(Point(at),sp.via_spacing,n) for at in fixed]
        if shield:
            for z,shape,gap in self.zones:
                sp.lines[z]=Index(sp.lines[z].rows+[(shape,sp.width/2+gap+1000,"rail")],sp.hits)
                extra.append((shape,sp.radius+gap+1000,"rail"))
        for k,z,a,b,width in tracks:
            if k in self.critical and k!=n:
                extra.append((LineString([a,b]),sp.radius+self.d["c"]["clearance"]+20000,k))
        sp.holes=Index(sp.holes.rows+extra,sp.hits)
        limit=sp.policy["max_vias"]
        if n in self.critical:
            limit=min(limit if limit is not None else len(self.w["vias"]),self.critical[n]["vias"])
        if limit is not None:
            if limit<len(fixed):raise NoRoute("Pinned via budget",n)
            sp.policy=dict(sp.policy,max_vias=limit-len(fixed))
        ts,vs=router.route_one(sp,group,False,0,end,attempt)
        if limit is not None and len(vs)+len(fixed)>limit:raise NoRoute("Via budget",n)
        if n in self.critical:
            routed=[t for t in tracks if t[0]==n]+ts
            mm=length(routed)
            if centered_mm(routed,[q for q in self.pp if q["net"]==n and q["ref"] in self.moving])>self.center_limits[n]+1e-7:
                raise NoRoute("Critical centre span",n)
            if round(mm,5)>self.critical[n]["length_mm"]:raise NoRoute("Critical length",n)
        return ts,vs

    def expandable(self,radius):
        """Only open a contiguous chain from the cut. Never release a rail-adjacent via."""
        points=[Point(q["x"],q["y"]) for q in self.pp if q["ref"] in self.moving]
        permitted=defaultdict(set)
        for n,at in self.w["vias"]:
            if n not in self.nets or n in self.critical:continue
            pt=Point(at)
            if min(q.distance(pt) for q in points)>radius:continue
            if any(shape.distance(pt)<=gap+self.d["c"].get("via_nm",[router.VIA])[0]/2+1000 for z,shape,gap in self.zones):continue
            permitted[n].add(tuple(at))
        release=defaultdict(set)
        for n in permitted:
            while True:
                _,_,pins=cut(n,self.w,self.hit[n],self.holes[n],self.old,self.pp,self.moving,release[n])
                extra={tuple(q["anchor"][:2]) for q in pins if "anchor" in q}&permitted[n]-release[n]
                if not extra:break
                release[n].update(extra)
        return release

    def risk(self,ts,vs):
        # New voids in an existing rail pour or in a critical return corridor
        # count ahead of wire savings. The refilled copper is authoritative.
        hits=0
        for _,face,a,b,width in ts:
            if any(z==face and area.distance(LineString([a,b]))<gap+width/2 for z,area,gap in self.zones):hits+=1
        for _,at in vs:
            if any(area.distance(Point(at))<gap+self.d["c"].get("via_nm",[router.VIA])[0]/2 for z,area,gap in self.zones):hits+=2
        return hits

    def variants(self,end,log,priority=(),limit=420):
        """Branch over partial routes. Retain a valid prefix while unwinding failed suffixes."""
        before=self.d["workpiece"]["snapshot"]["candidate"]
        displacement=max(dist(before["poses"][r][:2],self.p["poses"][r][:2]) for r in self.moving)
        radius=min(6*MM,max(2*MM,round(2*displacement)))
        max_len=length(self.w["tracks"])
        max_vias=min(len(self.w["vias"]),self.d.get("quality_limits",{}).get("max_vias",len(self.w["vias"])))
        log.update(moved=sorted(self.moving),direct=sorted(self.direct),conflicts=sorted(self.nets-self.direct),
                   parent=before["id"],source=self.d["workpiece"]["pcb"],steps=0,backtracks=0,
                   complete=0,early={},rounds=[],max_depth=0)
        rejected=Counter()
        best={}
        def visit(tracks,vias,remaining,prefix,risk):
            if monotonic()>=end:raise TimeoutError("Incremental deadline")
            if log["steps"]>=cap and remaining:return
            log["max_depth"]=max(log["max_depth"],len(prefix))
            if len(vias)>max_vias:
                rejected["vias"]+=1
                return
            # Each unfinished component must span at least its two most distant lands.
            if length(tracks)+sum(bounds[k] for k in remaining)>max_len+.00005:
                rejected["wire"]+=1
                return
            if not remaining:
                log["complete"]+=1
                key=digest([sorted(tracks),sorted(vias)])
                score=(risk,len(vias),round(length(tracks),6),key)
                if key not in best and (len(best)<6 or score<max(best.values(),key=lambda x:x[0])[0]):
                    best[key]=(score,seed,tracks,vias,prefix,scope)
                    if len(best)>6:del best[max(best,key=lambda k:best[k][0])]
                return
            choices=remaining[:1] if remaining[0] in self.critical else remaining
            for n in choices:
                if log["steps"]>=cap:break
                log["steps"]+=1
                try:
                    ts,vs=self.draw(n,plans[n][2],tracks,vias,end,shield=not scope)
                except NoRoute as exc:
                    rejected[str(exc)]+=1
                else:
                    visit(tracks+ts,vias+vs,[k for k in remaining if k!=n],prefix+[n],risk+self.risk(ts,vs))
                log["backtracks"]+=1
        try:
            for scope,slots in ((0,12),(radius,max(1,limit*2//3)),(radius+MM,limit)):
                if log["steps"]>=limit or monotonic()>=end:break
                release=self.expandable(scope) if scope else {}
                seed,plans=self.seed(release)
                cap=min(limit,log["steps"]+slots)
                bounds={n:lower_bound(group) for n,(_,_,group) in plans.items()}
                order=sorted(self.order,key=lambda n:(n not in self.critical,n not in priority,
                            priority.index(n) if n in priority else self.order.index(n)))
                log["rounds"].append(dict(radius_nm=scope,removed_tracks=len(self.w["tracks"])-len(seed["tracks"]),
                        pinned_vias=len(seed["vias"]),start=log["steps"]))
                visit(seed["tracks"],seed["vias"],order,[],0)
                if best:break
        except TimeoutError:
            log["deadline"]=True
        finally:
            log["early"]=dict(sorted(rejected.items()))
            log["waves"]=self.counts["waves"]
        results=[]
        for score,seed,ts,vs,order,scope in sorted(best.values(),key=lambda x:x[0]):
            if monotonic()>=end:break
            wire=deepcopy(seed)
            wire.update(tracks=deepcopy(ts),vias=deepcopy(vs))
            # Only new segments may be split or bevelled.
            edge=len(seed["tracks"])
            fresh=router.split_taps(wire["tracks"][edge:])
            corners=router.bevel(fresh,wire["vias"],self.nets,maximum=200000)
            wire["tracks"][edge:]=fresh
            if length(wire["tracks"])>max_len+.00005:continue
            old=self.w["routing"]
            ledger=deepcopy(old["power"])
            ledger.update(final_vias=len(vs),eliminated=ledger["eliminated"]+len(self.w["vias"])-len(vs))
            delta=dict(parent=before["id"],source=log["source"],parent_copper=digest(self.w),order=order,
                    radius_nm=scope,removed_vias=[v for v in self.w["vias"] if v not in vs],
                    added_vias=[v for v in vs if v not in self.w["vias"]],pour_risk=score[0])
            wire["routing"]=dict(algorithm=old["algorithm"],grid_nm=self.step,attempt=self.p["search"]["style"],
                      order=old.get("order",[]),bevels=corners,power=ledger,incremental=delta)
            if old.get("wave",{}).get("requires_fill"):
                wire["routing"]["wave"]={"requires_fill":old["wave"]["requires_fill"]}
            if not power.validate_plan(self.d,self.p,wire) and compose.legal_copper(self.d,self.p,wire,self.moving):
                results.append(wire)
        log["shortlist"]=len(results)
        return results

def lower_bound(group):
    """Optimistic bounding-box separation for a connected cut, in mm."""
    boxes=[]
    for q in group:
        if "anchor" in q:
            x,y,_=q["anchor"]
            boxes.append((x,y,x,y))
        elif q["copper"]:
            b=[g.bounds for g in q["copper"].values()]
            boxes.append(tuple(fn(v[j] for v in b) for j,fn in enumerate((min,min,max,max))))
    if len(boxes)!=2:return 0.
    return max(dist((0,0),[max(0,a[i]-b[i+2],b[i]-a[i+2]) for i in (0,1)]) for a in boxes for b in boxes)/MM

def contract(d):
    return digest({k:d.get(k) for k in ("source_hash","c","policy","nets","items","net_aliases",
                 "sheets","context","rules","router","circuit_policy")})

def placement_penalty(d,p):
    """Rank feasible poses against the incumbent's pad clearances before a write."""
    prior=d["workpiece"]
    moved=targets(d,p)
    if not moved or prior.get("contract")!=contract(d):return (0,0,0)
    pp=power.prepare(d,p)
    hit,holes=affected(d,pp,moved,prior["snapshot"]["copper"])
    critical=prior["measurements"]["pdn"]["critical"]
    guarded=set(critical)|set(d["power"]["supply"]+d["power"]["phase"])
    impacted=set(hit)|set(holes)
    direct={q["net"] for q in pp if q["ref"] in moved}
    return (len((impacted-direct)&guarded),sum(map(len,holes.values())),len(impacted-direct))

def choose(wires):
    """Include a cost alternative, not two nearly identical low-risk variants."""
    if not wires:return []
    by_cost=min(wires,key=lambda w:(len(w["vias"]),length(w["tracks"])))
    return [wires[0]]+([by_cost] if by_cost is not wires[0] else wires[1:2])

def allowed_change(job,wire):
    base=job.w
    scope=job.nets|job.direct
    for k in ("tracks","vias"):
        if sorted(v for v in wire[k] if v[0] not in scope)!=sorted(v for v in base[k] if v[0] not in scope):
            raise ValueError("Unrelated copper changed")
    if wire.get("local_zones")!=base.get("local_zones"):raise ValueError("Pour outlines changed")
    delta=wire["routing"]["incremental"]
    if (delta["parent_copper"]!=digest(base) or delta["source"]!=job.d["workpiece"]["pcb"]
            or delta["parent"]!=job.d["workpiece"]["snapshot"]["candidate"]["id"]
            or sorted(delta["order"])!=sorted(job.nets)):
        raise ValueError("Stale local copper")
    if (delta["removed_vias"]!=[v for v in base["vias"] if v not in wire["vias"]]
            or delta["added_vias"]!=[v for v in wire["vias"] if v not in base["vias"]]):
        raise ValueError("Incorrect via ledger")
    release=job.expandable(delta["radius_nm"]) if delta["radius_nm"] else {}
    pinned,_=job.seed(release)
    for k in ("tracks","vias"):
        if Counter(map(digest,pinned[k]))-Counter(map(digest,wire[k])):
            raise ValueError("Frozen copper outside cut changed")
    for n in job.nets&job.critical.keys():
        mm=centered_mm([t for t in wire["tracks"] if t[0]==n],
              [q for q in job.pp if q["net"]==n and q["ref"] in job.moving])
        if mm>job.center_limits[n]+1e-7:raise ValueError("Plated contact span increased")

def screen(prior,proof,policy):
    from . import quality
    if proof["status"]!="PASS":return False,proof["failures"]
    m=proof["rules"]["joint"]
    check=quality.review(m,policy)
    if check!=m["eligibility"]:raise ValueError("Stale eligibility")
    return quality.screen(dict(metrics=prior),dict(metrics=m,eligibility=check))

def attempt_local(agent,p,report,row,end):
    """None delegates an unsupported case to native routing. A failed local trial
    cannot publish a provisional board or silently discard the protected control.
    """
    d=agent.d
    if not targets(d,p):return None
    if agent.writes>=agent.opts.writes:raise NoRoute("No write budget")
    router.require_report(d,p,report,agent.version)
    w=d["workpiece"]
    if w["snapshot_hash"]!=digest(w["snapshot"]) or w["prior"]["pdn"]!=w["measurements"]["pdn"]:
        raise ValueError("Unbound incremental snapshot")
    if not d.get("challenge",{}).get("protected") or d["challenge"]["reference"]!=w["snapshot"]["candidate"]["id"]:
        raise ValueError("Missing verified incumbent")
    if (contract(d)!=w["contract"] or not w["snapshot"]["copper"]["routing"].get("power")
            or w["snapshot"]["copper"]["routing"]["algorithm"]!="octile-heading-a-star"):
        row["incremental_skip"]="incompatible contract"
        return None
    try:job=Problem(d,p)
    except NoRoute as err:
        row["incremental_skip"]=str(err)
        return None
    log=row["incremental"]={"trials":[]}
    start=monotonic()
    cap=min(end,agent.deadline)-25
    if cap<=start:raise NoRoute("No verification time reserved")
    results=job.variants(min(cap,start+45),log,row.get("priority",()))
    log["search_s"]=round(monotonic()-start,5)
    best=None
    for wire in choose(results):
        if agent.writes>=agent.opts.writes or monotonic()>cap:break
        allowed_change(job,wire)
        agent.check()
        agent.log("events",event="routing",**wire["routing"])
        staged=agent.stage(p,wire)
        proof=staged[2]
        ok,why=screen(w["prior"],proof,d["quality_limits"])
        if ok and best:
            ok,why=screen(best[2]["rules"]["joint"],proof,d["quality_limits"])
        log["trials"].append(dict(sha=proof["board_sha256"],snapshot_sha=agent.staged_hashes[staged[4]],
                 status=proof["status"],order=wire["routing"]["incremental"]["order"],veto=why,accepted=ok))
        drop=best if ok else staged
        if drop and drop[2]["status"]=="PASS":
            agent.log("wal",call_id=drop[4],status="superseded",hash=drop[2]["board_sha256"])
        if ok:best=staged
    log["selected"]=best[2]["board_sha256"] if best else None
    if not best:raise NoRoute("Incremental alternatives exhausted, retain incumbent")
    return best
