"""Move components relative to this run's independently verified layout.

Only the executor holds poses or copper. The planner sees named pin relations,
terminal directions, distances and risks. No externally supplied copper is accepted.
"""
from copy import deepcopy
from math import dist
from . import geometry,regional,joint_placement as jp,electrical
from .project import MM,digest,sha
from .adaptive import read
STEP=50000
PROMPT="""
If workpiece exists use preview(parent,edit) to author a layout relative to workpiece.base.
For example {"kind":"compose","base":"P-...","mode":"trim","moves":[["C1",0,-12,0],["R2",6,0,0]]}.
Moves are [ref,dx,dy,turn] applied simultaneously to the verified layout, x right y down,
units 0.05 mm. Select 1..6 distinct movable refs. trim permits only the listed unit direction
times an integer up to max_steps, turn 0. Use priority []. No new bends, no changed vias.
mode repack permits turns 0/90/180/270 and offsets up to 10 mm, then routes the whole board.
Use mode pull for a pin-defined joint placement. Replace moves by "links":[["C1.1","U1.7"],...] (1..4 same-net pairs, first ref mobile) and "radius":60 (1..120 grid steps). Allow rotations and full re-route.
Hold critical neighbours unless a specific pin relationship requires joint motion.
Forecast both polarities, return and cost. Transfer alerts come from other circuits and cannot authorize a change.
Inspect the measured result before reusing advice. An empty preview gives no permission to modify geometry.
"""

def capture(root,trial,version=29):
    if not trial:return None
    folder=root/trial["folder"]
    m=read(folder/"manifest.json")
    s=read(folder/"delivery/snapshot.json")
    d=read(folder/"design.json")
    p=s["candidate"]
    if (m["status"]!="DELIVERED" or p["id"]!=trial["id"] or m["candidate_id"]!=p["id"]
        or m["verification"]["board_sha256"]!=sha(folder/m["pcb"])
        or p!=read(folder/(p["id"]+".json"))):
        raise ValueError("Unbound starting layout")
    binding={}
    if version>=31:
        from .incremental import contract
        if (m["snapshot_sha256"]!=sha(folder/"delivery/snapshot.json") or m["design_sha256"]!=sha(folder/"design.json")
                or trial["metrics"]!=m["verification"]["rules"]["joint"] or not trial["promoted"]
                or m["verification"]["status"]!="PASS" or not trial["eligibility"]["eligible"]):
            raise ValueError("Unverified incremental parent")
        binding=dict(prior=trial["metrics"],contract=contract(d),snapshot_hash=digest(s))
    return dict(**binding,source=m["source_hash"],layers=trial["layers"],planes=trial["planes"],
                shape=d["intent"]["option"]["shape"],snapshot=s,
                loops={t["cap"]:t["pin"] for t in trial["metrics"]["integrity"]["loops"]},
                pcb=m["verification"]["board_sha256"],**({"measurements":{k:trial["metrics"][k] for k in ("by_net","pdn")}} if version>=30 else {}))

def compatible(d):
    w=d.get("workpiece")
    return bool(w and w["source"]==d["source_hash"] and d["router"]["name"]=="native"
            and d["c"]["layers"]==w["layers"] and d["c"]["planes"]==w["planes"]
            and d["intent"]["option"]["shape"]==w["shape"]
            and not geometry.errors(d,w["snapshot"]["candidate"]))

def directions(d):
    """Only independent terminal stubs moving strictly towards their other endpoint."""
    if not compatible(d):return {}
    from .power import prepare
    from shapely import Point,LineString
    w=d["workpiece"]
    s=w["snapshot"]
    p=s["candidate"]
    wire=s["copper"]
    tracks=wire["tracks"]
    pads=prepare(d,p)
    locked=regional.locked(d)
    g=set(d["joint"]["groups"]["ground"])
    out={}
    for r in sorted(set(p["poses"])-locked):
        pp=[pad for pad in pads if pad["ref"]==r]
        if len(pp)!=2 or not all(t["net"] for t in pp):continue
        arms=[]
        skip=False
        for t in pp:
            at=(t["x"],t["y"])
            contacts=[]
            for i,(net,z,a,b,width) in enumerate(tracks):
                if z not in t["copper"] or t["net"]!=net:continue
                if t["copper"][z].distance(LineString([a,b]))>width/2:continue
                for j,v in enumerate((a,b)):
                    if dist(at,v)<=STEP and t["copper"][z].covers(Point(v)):
                        contacts.append((i,j,v,(b,a)[j]))
                        break
                else:skip=True
            if any(t["copper"][z].covers(Point(v)) for _,v in wire["vias"] for z in t["copper"]):skip=True
            if not contacts and t["net"] in g:continue
            if len(contacts)!=1:
                skip=True
                break
            i,j,start,end=contacts[0]
            u,v=(a-b for a,b in zip(end,start))
            length=max(abs(u),abs(v))
            if length<=STEP or abs(u) not in (0,length) or abs(v) not in (0,length):
                skip=True
                break
            arms.append((i,j,(u//length,v//length),(length-1)//STEP))
        if skip or not arms:continue
        x,y,a=p["poses"][r]
        others={k:geometry.transform(d["items"][k]["bbox"],val) for k,val in p["poses"].items() if k!=r}
        choices=[]
        for unit in sorted(set(x[2] for x in arms)):
            same=[e for e in arms if e[2]==unit]
            limit=min(60,min(e[3] for e in same))
            anchors=[(tracks[i][2+j],tracks[i][1],tracks[i][0]) for i,j,axis,_ in arms if axis!=unit]
            for count in range(1,limit+1):
                u,v=count*unit[0]*STEP,count*unit[1]*STEP
                box=geometry.transform(d["items"][r]["bbox"],[x+u,y+v,a])
                # An unchanged lead must still end inside its original land with margin.
                inside=all(any(t["net"]==net and z in t["copper"] and
                    t["copper"][z].buffer(-100000).covers(Point(at[0]-u,at[1]-v)) for t in pp)
                    for at,z,net in anchors)
                if not inside or geometry.feasible(d["c"],p["size"],r,box,others):
                    limit=count-1
                    break
            if limit:
                choices.append(dict(unit=list(unit),max_steps=limit,nets=[t["net"] for t in pp],pin=w["loops"].get(r),
                    arms=[[i,j] for i,j,*_ in same],plane_pad=len(arms)==1,offset_leads=len(anchors),
                    saving_mm=round(dist((0,0),unit)*STEP*limit*len(same)/MM,6)))
        if choices:out[r]=max(choices,key=lambda t:t["saving_mm"])
    return out

def descriptor(d):
    if not compatible(d):return None
    w=d["workpiece"]
    p=w["snapshot"]["candidate"]
    pins=regional.pinmap(d)
    relations=[]
    for t in electrical.assignments(d,p["poses"])[:16]:
        c,s=t["cap"],t["source"]
        x,y=regional.xy(pins[c],p["poses"])
        a,b=regional.xy(pins[s],p["poses"])
        relations.append(dict(pad=c,to=s,dx_mm=round((a-x)/MM,4),dy_mm=round((b-y)/MM,4),
            loop_span_mm=round(electrical.span(t,p["poses"],pins),4)))
    links=[]
    for r,group in electrical.restraints(d,p["poses"]).items():
        if r in regional.locked(d):continue
        for a,b,_,role in group:
            u,v=regional.xy(pins[a],p["poses"])
            x,y=regional.xy(pins[b],p["poses"])
            links.append(dict(pad=a,to=b,role=role,span_mm=round(dist((u,v),(x,y))/MM,4)))
    links=sorted(links,key=lambda q:(-q["span_mm"],q["pad"],q["to"]))[:24]
    extra={}
    if d.get("module_version"):
        from .modules import modules
        extra["modules"]=modules(d,p)
        if d.get("decision_version")==32:
            from .decisions import brief
            extra["engineering"]=brief(d,extra["modules"])
    return dict(**extra,links=links,base=p["id"],grid_mm=.05,loops=relations,transfer_alerts=risks(d),
        trim={r:{k:v for k,v in row.items() if k!="arms"} for r,row in directions(d).items()},
        movable=sorted(set(p["poses"])-regional.locked(d)))

def legal_copper(d,p,wire,moving):
    from .power import prepare
    from shapely import Point,LineString
    gap=d["c"]["clearance"]
    radius=d["c"].get("via_nm",[700000])[0]//2
    for t in prepare(d,p):
        if t["ref"] not in moving:continue
        for z,shape in t["copper"].items():
            if any(shape.distance(Point(v))<radius+(gap if n!=t["net"] else 100000)
                   for n,v in wire["vias"]):return False
            if any(shape.distance(LineString([a,b]))<width/2+gap for n,layer,a,b,width in wire["tracks"]
                   if n!=t["net"] and z==layer):return False
    return True

def edit(d,plan,req):
    from . import modules
    if d.get("module_version") and compatible(d) and req.get("kind")=="compose" and req.get("mode")=="module":
        pair=modules.build(d,plan,req)
    else:pair=_edit(d,plan,req)
    if pair and d.get("module_version"):
        q,wire=pair
        q["search"]["coordination"]["forecast"]=modules.predict(d,d["workpiece"]["snapshot"]["candidate"],q)
    return pair

def _edit(d,plan,req):
    from .steer import refresh
    if compatible(d) and req.get("kind")=="compose" and req.get("mode")=="pull":
        if req.get("base")!=d["workpiece"]["snapshot"]["candidate"]["id"]:raise ValueError("Stale placement")
        return pull(d,plan,req)
    if not compatible(d) or set(req)!={"kind","base","mode","moves"} or req["kind"]!="compose":raise ValueError("No compatible control")
    w=d["workpiece"]
    s=w["snapshot"]
    p=s["candidate"]
    mode=req["mode"]
    moves=req["moves"]
    if req["base"]!=p["id"] or mode not in ("trim","repack") or not isinstance(moves,list) or not 1<=len(moves)<=6:
        raise ValueError("Stale or invalid composition")
    poses=deepcopy(p["poses"])
    wire=deepcopy(s["copper"]) if mode=="trim" else None
    rows=directions(d) if wire else {}
    roles={}
    trim={}
    changed=set()
    for step in moves:
        if not isinstance(step,list) or len(step)!=4 or not all(type(t)==int for t in step[1:]):raise ValueError("Invalid step")
        r,x,y,a=step
        if (type(r)!=str or r in roles or r not in poses or r in regional.locked(d) or max(abs(x),abs(y))>200
            or a not in (0,90,180,270) or not (x or y or a)):raise ValueError("Illegal component motion")
        roles[r]="bypass" if r in w["loops"] else "component"
        old=poses[r]
        poses[r]=[old[0]+x*STEP,old[1]+y*STEP,(a+old[2])%360]
        if not wire:continue
        row=rows.get(r)
        size=max(abs(x),abs(y))
        if (not row or a or size>row["max_steps"] or [x,y]!=[size*u for u in row["unit"]]):return
        for i,j in row["arms"]:
            if i in changed:return
            changed.add(i)
            track=wire["tracks"][i]
            u,v=track[2+j]
            track[2+j]=[u+x*STEP,v+y*STEP]
        trim[r]=round(len(row["arms"])*dist((0,0),(x,y))*STEP/MM,6)
    if geometry.errors(d,dict(size=p["size"],poses=poses)):return
    entry=dict(kind="compose",mode=mode,parent=p["id"],intent=deepcopy(req),
               moves=jp.move_list(p["poses"],poses,roles),trim_mm=trim,
               copper=digest(s["copper"]) if wire else None,source_board=w["pcb"])
    entry.update(effects(d,p,poses))
    q=jp.materialize(d,plan,p,poses,entry)
    if not q:return
    if wire:
        if not legal_copper(d,q,wire,roles):return
        old=wire["routing"]
        wire["routing"]=dict(algorithm=old["algorithm"],attempt=old["attempt"],grid_nm=old["grid_nm"],
                             power=old["power"],reuse=entry)
        refresh(d,q,wire)
    return q,wire

def kernel_alternative(d,plan,info):
    """The same executor is available to the no-LLM control, with a deterministic policy."""
    from .challenge import allowed
    if not info:return
    order=sorted(info["trim"].items(),key=lambda e:(not e[1]["pin"],e[1]["plane_pad"],-e[1]["saving_mm"],e[0]))
    evidence=info.get("engineering") or {}
    safe=[q for q in evidence.get("probes",[]) if q.get("shadow_coverage_delta_pp",0)>=0][:3]
    for r,t in order[:4]:
      # A shorter covered lead can reduce the coverage ratio. Reserve enough of the
      # estimated gain from the new signal routes before shortening the terminal.
      bound=min(t["max_steps"],20)
      if safe and all("shadow_gap_delta_mm" in q for q in safe):
          m=d["workpiece"]["prior"]["pdn"]["signals"]
          if m["gap_mm"] and t["saving_mm"]:
              room=sum(-q["shadow_gap_delta_mm"]*m["length_mm"]/m["gap_mm"]-q["mm_saving"] for q in safe)
              bound=max(1,min(bound,int(room*t["max_steps"]/t["saving_mm"])))
      for steps in sorted(set([bound,min(bound,max(1,t["max_steps"]//2))]),reverse=True):
        v=[n*steps for n in t["unit"]]
        req=dict(kind="compose",base=info["base"],mode="trim",moves=[[r,*v,0]])
        candidate=edit(d,plan,req)
        if candidate and allowed(d,candidate[0]["id"]):return candidate
    # The same module solver is available to deterministic and model planners.
    if info.get("modules"):
        for key,row in sorted(info["modules"].items(),key=lambda x:(x[1]["role"]!="power",-len(x[1]["members"]),x[0]))[:2]:
            candidate=edit(d,plan,dict(kind="compose",base=info["base"],mode="module",modules=[key],
                                     anchor=row["anchor"],form="fold",turn=0,radius=60))
            if candidate and allowed(d,candidate[0]["id"]):return candidate
    # When no terminal can be shortened, try one electrically matched placement.
    if not order:
        for row in sorted(info["loops"],key=lambda v:-v["loop_span_mm"])[:2]:
            if row["pad"].split(".")[0] not in info["movable"]:continue
            req=dict(kind="compose",base=info["base"],mode="pull",links=[[row["pad"],row["to"]]],radius=50)
            candidate=edit(d,plan,req)
            if candidate and allowed(d,candidate[0]["id"]):return candidate

def risks(d):
    """Learn only qualitative trade-offs. A veto is evidence about that attempt alone."""
    lessons=[q for q in d.get("lessons",[]) if q["intervention"]!="control"]
    alarms={}
    for q in lessons:
        if q["outcome"] not in ("veto","ineligible","unrouted"):continue
        for k,v in q["direction"].items():
            if v=="up" or (k=="wire_mm" and v=="down"):
                alarms.setdefault(k+"_"+v,set()).add(q["source"])
    return {k:len(v) for k,v in sorted(alarms.items())}

def effects(d,p,poses):
    pins=regional.pinmap(d)
    legs=electrical.assignments(d,p["poses"])
    path=lambda ps:{t["source"]:round(electrical.span(t,ps,pins),5) for t in legs}
    before,after=path(p["poses"]),path(poses)
    change={k:round(after[k]-v,5) for k,v in before.items() if after[k]!=v}
    contacts={}
    delta={}
    for _,sections,_,_ in jp.groups(d,p["poses"]):
        if not sections:continue
        prev=jp.projections(pins,p["poses"],sections,[])[0]
        for side,v in jp.projections(pins,poses,sections,[])[0].items():
            contacts[side]=v["skew_mm"]
            delta[side]=round(v["skew_mm"]-prev[side]["skew_mm"],5)
        break
    return dict(loop_delta_mm=change,projected_contact_skew=contacts,contact_delta_mm=delta)

def pull(d,plan,req):
    """Use shared physical pin pairs as targets. Simultaneous displacements avoid transient collisions."""
    if set(req)!={"kind","base","mode","links","radius"} or type(req["radius"])!=int or not 1<=req["radius"]<=120:
        raise ValueError("Invalid neighbourhood")
    p=d["workpiece"]["snapshot"]["candidate"]
    if not isinstance(req["links"],list) or not 1<=len(req["links"])<=4:raise ValueError("Links")
    pins=regional.pinmap(d)
    refs={}
    for pair in req["links"]:
        if not isinstance(pair,list) or len(pair)!=2 or any(type(k)!=str or k not in pins for k in pair):
            raise ValueError("Named pads required")
        a,b=map(pins.get,pair)
        if a[0]==b[0] or a[0] in refs or a[0] in regional.locked(d) or a[2]!=b[2]:raise ValueError("Unbound pin pair")
        refs[a[0]]=a,b
    # Beam holds partially moved groups. Only final placements go to the verifier.
    base=p["poses"]
    boxes={r:geometry.transform(d["items"][r]["bbox"],v) for r,v in base.items() if r not in refs}
    states=[(0,{},boxes)]
    for r,(a,b) in refs.items():
        x,y,turn=base[r]
        u,v=regional.xy(a,base)
        h,k=regional.xy(b,base)
        limit=req["radius"]
        pool=[]
        for score,prev,bb in states:
            for rot in (0,180,90,270):
                angle=(turn+rot)%360
                rx,ry=geometry.rotate(*a[3:],angle)
                # Rotate around the electrical pin as well as the footprint origin.
                for ox,oy in sorted({(x,y),(u-rx,v-ry)}):
                    span=max(1,abs(h-ox-rx),abs(k-oy-ry))
                    for steps in sorted({0,min(limit,5),max(1,limit//2),limit}):
                        dx=round((h-ox-rx)*steps/span)
                        dy=round((k-oy-ry)*steps/span)
                        for sx,sy in sorted({(dx,dy),(0,dy),(dx,0)}):
                            pose=[ox+sx*STEP,oy+sy*STEP,angle]
                            if pose==list(base[r]) or max(abs(pose[0]-x),abs(pose[1]-y))>limit*STEP:continue
                            rect=geometry.transform(d["items"][r]["bbox"],pose)
                            if geometry.feasible(d["c"],p["size"],r,rect,bb):continue
                            gap=dist([pose[0]+rx,pose[1]+ry],[h,k])
                            if gap>=dist([u,v],[h,k]):continue
                            pool.append((score+gap,{**prev,r:pose},{**bb,r:rect}))
        kept={}
        for row in sorted(pool,key=lambda e:e[0]):
            kept.setdefault(str(row[1]),row)
            if len(kept)==8:break
        states=list(kept.values())
        if not states:return
    old=electrical.forecast(d,p)
    alarm=risks(d)
    options=[]
    for _,moves,_ in states:
        poses={**base,**moves}
        if any(dist(regional.xy(a,poses),regional.xy(b,poses))>=dist(regional.xy(a,base),regional.xy(b,base)) for a,b in refs.values()):continue
        entry=dict(kind="compose",mode="pull",parent=p["id"],intent=deepcopy(req),source_board=d["workpiece"]["pcb"],
              moves=jp.move_list(base,poses,dict.fromkeys(refs,"coupled")),trim_mm={},copper=None)
        q=jp.materialize(d,plan,p,poses,entry)
        if not q:continue
        effect=effects(d,p,poses)
        if any(v>0 for v in effect["contact_delta_mm"].values()):continue
        if any(effect["loop_delta_mm"].get(b,0)>0 for _,b in req["links"]):continue
        entry.update(effect)
        val=electrical.forecast(d,q)
        # Primary axis is non-regression of loop and connector proxies. History breaks ties only.
        warnings=sum(val[k]>old[k] for k in ("critical_crossings","port_inset","clock","mismatch"))
        warnings+=sum(v>0 for v in effect["loop_delta_mm"].values())
        collateral=int(bool(alarm.get("wire_mm_up")) and val["wire"]>old["wire"])
        collateral+=int(bool(alarm.get("functional_gap_mm_up")) and val["load"]>old["load"])
        score=(warnings,collateral,val["score"],q["id"])
        options.append((score,q))
    if options:return min(options,key=lambda e:e[0])[1],None

def reuse(d,q):
    c=q["search"].get("coordination",{})
    if c.get("kind")!="compose" or c["mode"]!="trim":return False
    w=d["workpiece"]
    return (c["source_board"]==w["pcb"] and c["parent"]==w["snapshot"]["candidate"]["id"]
            and c["copper"]==digest(w["snapshot"]["copper"]))

