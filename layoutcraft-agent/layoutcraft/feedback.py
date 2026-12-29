"""Routed-board feedback. Estimate where to look, compare only verified copper."""
from collections import defaultdict, Counter
from math import dist
from .geometry import pads, rotate, transform, feasible, errors, evaluate
from .project import MM, digest
from .floorplan import stamp, inside
from .recovery import changes


def measure(d, p, copper):
    lengths=Counter()
    counts=Counter(n for n,xy in copper["vias"])
    for n,z,a,b,w in copper["tracks"]:
        lengths[n]+=dist(a,b)/MM
    return {n:dict(mm=round(value,6), vias=counts[n],
                   estimated_mm=p["nets"].get(n,{}).get("mst_mm",0))
            for n,value in sorted(lengths.items())}


def targets(d,p,stats):
    """Group 2-terminal routes between the same two packages. Rank by
    realized detour and via count. Never infer a hard electrical requirement."""
    pairs=defaultdict(list)
    for n,nodes in d["nets"].items():
        if len(nodes)!=2 or n not in stats or n in d["c"]["planes"]:continue
        a,b=sorted(r for r,pin in nodes)
        if a!=b:pairs[a,b].append(n)
    result=[]
    for (a,b),names in pairs.items():
        narrow,anchor=sorted((a,b),key=lambda r:(len(d["items"][r]["pads"]),r))
        if narrow in d["c"]["fixed"] or narrow in d.get("circuit_policy",{}).get("anchors",[]):continue
        connected={n for n in d["items"][narrow]["pins"].values() if len(d["nets"].get(n,[]))>1}
        if len(connected)>8:continue
        excess=sum(max(0,stats[n]["mm"]-stats[n]["estimated_mm"]) for n in names)
        vias=sum(stats[n]["vias"] for n in names)
        if excess<1 and not vias:continue
        rank=(excess+2*vias)*(2 if set(names)&set(d.get("route_first",[])) else 1)
        result.append(dict(move=narrow,anchor=anchor,nets=sorted(names),affected=sorted(connected),
                           excess_mm=round(excess,4),vias=vias,rank=round(rank,5)))
    return sorted(result,key=lambda row:(-row["rank"],row["move"],row["anchor"]))


def metrics(stats,focus,guard):
    def total(names):
        return dict(mm=round(sum(stats[n]["mm"] for n in sorted(names) if n in stats),4),
                    vias=sum(stats[n]["vias"] for n in names if n in stats))
    return dict(board=total(stats),focus=total(focus),guard=total(guard))


def decide(best,trial,result,guard,stats,old):
    if result["status"]!="PASS":return "verification_failed"
    if result["warnings"]>best["warnings"]:return "new_warnings"
    if set(old)!=set(stats):return "different_net_coverage"
    for name in ("board","focus","guard"):
        for m in ("mm","vias"):
            if trial[name][m]>best[name][m]:return name+"_"+m+"_increased"
    for n in guard:
        if n in old and (stats[n]["vias"]>old[n]["vias"] or stats[n]["mm"]>old[n]["mm"]):
            return "priority_regression:"+n
    if trial["focus"]==best["focus"] or trial["board"]==best["board"]:return "no_gain"
    return "improved"


def clearance_moves(d,parent,ref,boxes,bbox,side):
    """Translate a small colliding group outward as a unit. The original
    partition is a proposal, not a mechanical boundary. No hard rule moves."""
    from .geometry import overlap
    gap=d["c"]["gap"]
    axis=side%2
    sign=1 if side>=2 else -1
    movable=set(parent["poses"])-set(d["c"]["fixed"])-set(d["c"]["sides"])
    movable-=set(d.get("circuit_policy",{}).get("anchors",[]))
    group=set()
    work=dict(boxes)
    work[ref]=bbox
    for _ in range(4):
        clash={key for key,b in boxes.items() if key!=ref and key not in group and
               any(overlap(b,work[old],gap) for old in group|{ref})}
        if not clash:return {key:work[key] for key in sorted(group)}
        group.update(clash)
        if not group<=movable or len(group)>4:return None
        shift=max(sign*(bbox[side]-boxes[r][(side+2)%4])+gap for r in group)
        if shift<=0 or shift>8*MM:return None
        for r in group:
            work[r]=[v+(sign*shift if i%2==axis else 0) for i,v in enumerate(boxes[r])]
            if feasible(d["c"],parent["size"],r,work[r],{}):return None
    return None


def candidates(kernel,parent,group,wire,limit,check):
    """Project actual pin correspondences onto the four sides of the anchor.
    Automatic slots are soft during refinement. Keep the original board,
    user edge restrictions, fixed objects, keepouts and every hard limit."""
    d=kernel.d
    ref,anchor=group["move"],group["anchor"]
    if ref in d["c"]["fixed"]:return
    boxes={r:transform(d["items"][r]["bbox"],pos) for r,pos in parent["poses"].items()}
    slot=next((parent["floor"]["slots"][g] for g,rs in parent["blocks"].items() if ref in rs),None)
    anchor_box=boxes[anchor]
    locations={(q["ref"],q["net"]):(q["x"],q["y"]) for q in pads(d,parent["poses"])}
    pins={d["items"][ref]["pins"].get(q["pin"]):(q["x"],q["y"]) for q in d["items"][ref]["pads"]}
    options={}
    for angle in range(0,360,90):
        check()
        local=transform(d["items"][ref]["bbox"],[0,0,angle])
        delta={n:rotate(*pins[n],angle) for n in group["nets"]}
        aim=[sum(locations[anchor,n][i]-v[i] for n,v in delta.items())//len(delta) for i in range(2)]
        for side in range(4):
            axis=side%2
            along=1-axis
            base=anchor_box[side]-local[(side+2)%4]
            for extra in (0,.5,1,1.5,2,3,4,5,6,8,10,12):
                check()
                for slide in range(-24,25):
                    pos=[0,0,angle]
                    pos[axis]=base+(1 if side>=2 else -1)*(d["c"]["gap"]+int(extra*MM))
                    pos[along]=aim[along]+slide*(MM//2)
                    bbox=transform(d["items"][ref]["bbox"],pos)
                    if pos==parent["poses"][ref] or feasible(d["c"],parent["size"],ref,bbox,{}):continue
                    moved={}
                    if feasible(d["c"],parent["size"],ref,bbox,boxes):
                        if extra>2 or abs(slide)>10:continue
                        moved=clearance_moves(d,parent,ref,boxes,bbox,side)
                        if not moved or anchor in moved:continue
                    length=sum(dist(locations[anchor,n],(pos[0]+dx,pos[1]+dy)) for n,(dx,dy) in delta.items())/MM
                    outside=bool(slot and not inside(bbox,slot))
                    options[tuple(pos)]=(length+outside*1.5+len(moved)*2,side,outside,moved)
    # Detect tracks struck by the moved pads. They join the rip-up scope only
    # when delegated. A protected trace forces a fully regenerated alternative.
    from shapely import LineString,Point,STRtree
    from .router import pad_geometry
    retained=[(n,z,LineString([a,b]),w/2) for n,z,a,b,w in wire["tracks"] if n not in group["affected"]]
    retained.extend((n,None,Point(xy),d["c"].get("via_nm",[700000])[0]/2)
                    for n,xy in wire["vias"] if n not in group["affected"])
    tree=STRtree([r[2] for r in retained])
    margin=max((v[3] for v in retained),default=0)+d["c"]["clearance"]
    ranked=[]
    chosen=[]
    for pos,(score,side,spill,moved) in sorted(options.items(),key=lambda v:(v[1][0],v[0])):
        if len(ranked)>=120:break
        if any(old[2]==pos[2] and dist(old[:2],pos[:2])<.9*MM for old in chosen):continue
        check()
        poses={**parent["poses"],ref:list(pos)}
        for r,after in moved.items():
            poses[r]=[parent["poses"][r][i]+after[i]-boxes[r][i] for i in (0,1)]+[parent["poses"][r][2]]
        q={k:parent[k] for k in ("size","variant","affinities","floor","blocks")}
        q.update(poses=poses,id="P-"+digest([parent["size"],poses])[:12])
        if errors(d,q):continue
        chosen.append(pos)
        displaced={n for r in moved for n in d["items"][r]["pins"].values() if len(d["nets"].get(n,[]))>1}
        for pad in pads(d,{ref:pos}):
            for z,shape in pad_geometry(pad,pos).items():
                for i in tree.query(shape,predicate="dwithin",distance=margin):
                    name,layer,obj,radius=retained[i]
                    if layer in (None,z) and shape.distance(obj)<radius+d["c"]["clearance"]:
                        displaced.add(name)
        reroute=sorted(displaced|set(group["affected"]))
        penalty=sum(3 if n in d["route_first"] else 1 for n in displaced)
        ranked.append((score+penalty*3,score,side,q,spill,reroute))
    # Include a shortest direct option even when it disturbs more copper.
    by_cost=sorted(ranked,key=lambda v:v[0])
    direct=sorted(ranked,key=lambda v:v[1])
    seen=set()
    for i in range(len(ranked)):
        for score,span,side,q,spill,affected in (by_cost[i],direct[i]):
            if q["id"] in seen:continue
            check()
            q.update(evaluate(d,q,q["affinities"]))
            rule=kernel.rule_check(q)
            if rule["verdict"]!="pass":continue
            q["bound_checks"]=rule["bound_checks"]
            q["search"]=dict(method="route_feedback",outside_initial_slot=spill,
                              displaced_nets=affected,side=side,rank=round(score,4))
            q["patch"]=stamp(dict(patch_id=q["id"],source="optimization_driven",kind="placement",
                         parent=parent["id"],target=sorted(changes(parent,q)),args=dict(nets=group["nets"]),
                         expected=q["metrics"],cost=q["cost"]))
            seen.add(q["id"])
            yield q
            if len(seen)>=limit:return


def audit_feedback(run,manifest,d):
    """Replay selection using the archived immutable attempts and measured traces."""
    import json
    import re
    from .project import sha
    path=run/"optimization.json"
    if "optimization_sha256" not in manifest:
        if path.exists() or "optimization" in manifest:raise ValueError("Unexpected optimization ledger")
        return
    if sha(path)!=manifest["optimization_sha256"]:raise ValueError("Optimization ledger changed")
    ledger=json.loads(path.read_text())
    if any(ledger[k]!=v for k,v in manifest["optimization"].items()):raise ValueError("Optimization summary changed")
    selected=ledger["selected"]
    if selected["id"]!=manifest["candidate_id"] or selected["id"]!=manifest["selected"]:
        raise ValueError("Selected candidate changed")
    def read(row):
        if not re.fullmatch(r"attempt-[1-9][0-9]*",row["attempt"]):raise ValueError("Invalid trial")
        loc=run/("delivery" if row["attempt"]==selected["attempt"] else row["attempt"])
        if (sha(loc/"snapshot.json")!=row["snapshot_sha256"] or
                sha(loc/manifest["pcb"].split("/")[-1])!=row["board_sha256"]):
            raise ValueError("Trial copper changed")
        data=json.loads((loc/"snapshot.json").read_text())
        pose=data["candidate"]
        v=json.loads((loc/"verify.json").read_text())
        if (pose["id"]!=row["id"] or pose!=json.loads((run/(pose["id"]+".json")).read_text()) or
                any(row[k]!=v[k] for k in ("board_sha256","status","failures"))):
            raise ValueError("Trial binding changed")
        measured=measure(d,pose,data["copper"])
        m=dict(metrics(measured,ledger["ranked"][0]["nets"],ledger["guard"]),warnings=v["warnings"])
        if m!=row["metrics"]:raise ValueError("Trial metrics changed")
        return measured,m,v,pose
    best=ledger["baseline"]
    old,best_m,v,parent=read(best)
    if old!=ledger["measured"] or targets(d,parent,old)!=ledger["ranked"] or v["status"]!="PASS":
        raise ValueError("Feedback input changed")
    for row in ledger["trials"]:
        if "attempt" not in row:continue
        stats,trial_m,v,pose=read(row)
        if changes(parent,pose)!=row["moved_mm_deg"]:raise ValueError("Trial movement changed")
        verdict=decide(best_m,trial_m,v,ledger["guard"],stats,old)
        if verdict!=row["decision"]:raise ValueError("Trial verdict changed")
        if verdict=="improved":best,best_m,old=row,trial_m,stats
    if (any(best[k]!=value for k,value in selected.items()) or old!=ledger["selected_measured"]
            or ledger["improved"]!=(best is not ledger["baseline"])):
        raise ValueError("Optimization decision changed")
