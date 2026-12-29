"""Route failure evidence -> local and wider immutable placement alternatives."""
from collections import Counter
from math import dist
from .floorplan import inside, stamp, fast_plans
from .geometry import evaluate, transform, pads, errors
from .placement import VARIANTS, place
from .project import digest, MM

LEVELS=("intra_block","block_level","global_replan")

def diagnose(d,p,phase,reason,nets=(),hits=None,level=None,issues=()):
    """Do not interpret obstacle hit counts as proof of the cause."""
    hits=Counter(hits or {})
    names=set(nets)&set(d["nets"])
    refs=set()
    for item in issues:
        for key in item.get("refs",[]):
            if key in d["nets"]:names.add(key)
            if key in d["items"]:refs.add(key)
            for terminal in d["c"]["loops"].get(key,[]):
                r,pin=terminal.rsplit(".",1)
                refs.add(r)
                names.add(d["items"][r]["pins"][pin])
        for evidence in item.get("evidence",[]):
            if evidence.get("net") in d["nets"]:names.add(evidence["net"])
            if evidence.get("ref") in d["items"]:refs.add(evidence["ref"])
    if not names and not refs and p["hotspots"]:
        i,j,*_=p["hotspots"][0]
        center=((4*i+2)*MM,(4*j+2)*MM)
        refs.update(sorted(p["poses"],key=lambda r:dist(p["poses"][r][:2],center))[:3])
    ends=sorted({r for n in names for r,_ in d["nets"][n]}|refs)
    nearby=[]
    for key,count in hits.most_common(12):
        if key.startswith("pad:"):nearby.append(key[4:])
        if key in d["nets"]:nearby.extend(r for r,_ in d["nets"][key])
    movable=[r for r in dict.fromkeys(ends+nearby) if r in d["items"] and r not in d["c"]["fixed"]]
    involved=[t for t in d.get("circuit_policy",{}).get("links",[]) if t["net"] in names]
    targets=[pin.rsplit(".",1)[0] for row in involved for pin in row["pads"]]
    anchors=set(d.get("circuit_policy",{}).get("anchors",[]))
    movable.sort(key=lambda r:(r not in targets,r in anchors))
    return dict(phase=phase,reason=reason,nets=sorted(names),endpoints=ends,
                affected_intents=list(dict.fromkeys(t["intent"] for t in involved)),
                hits=dict(hits.most_common(12)),movable=movable,retry_target=level or LEVELS[0])

def changes(old,new):
    def units(pos):
        return [round(pos[0]/MM,6),round(pos[1]/MM,6),pos[2]]
    return {r:dict(before=units(old["poses"][r]),after=units(q))
            for r,q in new["poses"].items() if q!=old["poses"][r]}

def separated(d,p,nets):
    """Ranking hint for full-span barriers after accounting for routing margins."""
    blocked=set()
    points={}
    for pad in pads(d,p["poses"]):
        if pad["net"] in nets:points.setdefault(pad["net"],[]).append((pad["x"],pad["y"]))
    for n,pts in points.items():
        rule=d["policy"][n]
        margin=rule["track_edge"]+rule["track_gap"]+rule["width"]
        for rect in d["c"]["keepouts"]:
            for k in (0,1):
                if rect[k]>margin or rect[k+2]<p["size"][k]-margin:continue
                vals=[v[1-k] for v in pts]
                if min(vals)<rect[1-k] and max(vals)>rect[3-k]:blocked.add(n)
    return sorted(blocked)

def local_moves(d,p,targets,check):
    """One movable device at a time inside its original slot, at fixed board size."""
    slots=p["floor"]["slots"]
    for r in targets[:6]:
        check()
        slot=next(slots[g] for g,rs in p["blocks"].items() if r in rs)
        x,y,a=p["poses"][r]
        for step in (0,.5,1,2,3,4,5,6,8):
            for dx,dy in (((0,0),) if step==0 else ((-1,0),(1,0),(0,1),(0,-1),(-1,-1),(-1,1),(1,-1),(1,1))):
                for rot in (0,90,180,270):
                    pos=[x+int(step*dx*MM),y+int(step*dy*MM),(a+rot)%360]
                    if pos==p["poses"][r] or not inside(transform(d["items"][r]["bbox"],pos),slot):continue
                    poses={**p["poses"],r:pos}
                    q={k:p[k] for k in ("size","variant","affinities","floor","blocks")}
                    q.update(id="P-"+digest([p["size"],poses])[:12],poses=poses,search=dict(method="intra_block"))
                    if not errors(d,q):yield q

def global_moves(kernel,parent,targets,check):
    yield from kernel.candidates("violation_driven",targets,"global_replan",variants=VARIANTS)
    d=kernel.d
    if d["c"]["size"]:return
    larger=[min(limit,(n*5+3)//4) for n,limit in zip(parent["size"],d["c"]["max_size"])]
    if larger==parent["size"]:return
    for variant in ("vertical","horizontal"):
        floors,_=fast_plans(d,kernel.plan,larger,variant)
        for floor in floors[:3]:
            check()
            q=place(d,kernel.plan,variant,larger,targets,floor=floor)
            if q:
                q["search"]=dict(method="resize_within_maximum")
                yield q

def repairs(kernel,parent,failure,excluded,round_no,check,limit=4):
    d=kernel.d
    nets=failure["nets"]
    targets=failure["movable"]
    area=[r for group in parent["blocks"].values() if set(group)&set(targets)
          for r in group if r not in d["c"]["fixed"]]
    seen=set(excluded)
    diagnostics=[]
    result=[]
    start=min(2,max(LEVELS.index(failure["retry_target"]),round_no-1))
    for stage in LEVELS[start:]:
        check()
        if stage==LEVELS[0]:
            pool=local_moves(d,parent,targets,check)
        elif stage==LEVELS[1]:
            pool=kernel.candidates("violation_driven",area,stage,base=parent,region=True) if area else []
        else:
            pool=global_moves(kernel,parent,targets,check)
        scores=[]
        rejected=Counter()
        for q in pool:
            check()
            if q["id"] in seen:continue
            seen.add(q["id"])
            diff=changes(parent,q)
            if not diff and q["size"]==parent["size"]:continue
            if stage==LEVELS[0]:q.update(evaluate(d,q,q["affinities"]))
            sep=separated(d,q,nets)
            length=sum(q["nets"].get(n,{}).get("mst_mm",0) for n in nets)
            penalty=sum(dist(q["poses"][r][:2],parent["poses"][r][:2])/MM for r in diff)
            key=(len(sep),round(q["cost"]+length*1.5+penalty*.1,6),q["id"])
            scores.append((key,q,diff,sep))
        for key,q,diff,sep in sorted(scores,key=lambda row:row[0])[:48]:
            check()
            if sep:
                rejected["spanning_barrier"]+=1
                continue
            rule=kernel.rule_check(q)
            if rule["verdict"]!="pass":
                rejected["rule"]+=1
                continue
            q["bound_checks"]=rule["bound_checks"]
            q["patch"]=stamp(dict(patch_id=q["id"],source="violation_driven",kind="placement",
                     parent=parent["id"],target=sorted(diff),args=dict(level=stage,nets=nets),
                     expected=q["metrics"],cost=q["cost"]))
            pre=kernel.pre_route(q,version=round_no)
            if pre["verdict"]!="pass":
                rejected["pre_route"]+=1
                continue
            result.append((q,dict(id=q["id"],moved_mm_deg=diff,size_mm=[v/MM for v in q["size"]],
                       rank_cost=key[1],estimated_load=q["metrics"]["peak_load"],
                       affected_nets={n:q["nets"].get(n) for n in nets},trial_hash=pre["report_hash"])))
            if len(result)>=limit:break
        diagnostics.append(dict(level=stage,new_geometries=len(scores),rejected=dict(rejected)))
        if result:break
    trace=dict(parent=parent["id"],failure=failure,search=diagnostics,level=diagnostics[-1]["level"],
               candidates=[row for q,row in result],recommended=result[0][0]["id"] if result else None,
               selected=None,barrier_nets=separated(d,parent,nets))
    return [q for q,row in result],trace
