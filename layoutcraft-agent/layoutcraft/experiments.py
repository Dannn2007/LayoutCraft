"""Closed-loop planning. The model can spend one trial, never select the delivered PCB."""
from copy import deepcopy
from time import monotonic
from .geometry import errors,rotate
from .project import MM,digest,save
from .models import COMMON, StopRun

PROMPT=COMMON+"""
Choose the next engineering experiment using ACTUAL measurements and the notebook.
An offered layout is only a prediction. Address the failed net, exit conflict, long detour,
return path or supply loop. Do not buy a single via at the price of a large detour.
Reply {"op":"try","id":"offered id","goal":"gap|all_gaps|rail|span|wire|vias|detour|loop|return|area|feasible",
"hypothesis":"short testable engineering prediction"}. Avoid repeating failed hypotheses.
Alternatively reply {"op":"finish","reason":"..."} if a qualifying solution exists,
or {"op":"clarify","reason":"..."} or {"op":"stop","reason":"..."}.
For controlled results compare variants against traces at the SAME pose. Check trade-offs. Never equate a shorter gap or lower sheet proxy with proven EMI, voltage or noise improvement.\nWhen available, span is the sum of identified pad distances in mm. Compare with whole-net evidence.
The verifier applies all gates and chooses the delivery. Review findings are advisory only."""

def move(parent,refs,angle,dx,dy):
    p=deepcopy(parent)
    x,y,_=p['poses'][refs[0]]
    for r in refs:
        u,v,a=p["poses"][r]
        i,j=rotate(u-x,v-y,angle)
        p["poses"][r]=[x+i+dx,y+j+dy,(a+angle)%360]
    return p

def rigid(d,plan,parent,check,known):
    """One legal rotation/translation per free module. No variation of the pin map."""
    from .compact import finish
    from .topology import score
    fixed=set(d["c"]["fixed"])|set(d["c"]["sides"])
    ops=[(a,0,0) for a in (90,180,270)]
    ops.extend((0,i*MM,j*MM) for i,j in ((1,0),(-1,0),(0,1),(0,-1)))
    for name,refs in sorted(plan["blocks"].items()):
        if not refs or fixed.intersection(refs):continue
        valid=[]
        for a,x,y in ops:
            check()
            q=move(parent,refs,a,x,y)
            if errors(d,q) or "P-"+digest([q["size"],q["poses"]])[:12] in known:continue
            q["search"]={k:parent["search"][k] for k in ("turn","shift","style","decouple","method")}
            q["search"].update(parent=parent["id"],rigid=dict(block=name,deg=a,delta_nm=[x,y]))
            q=finish(d,plan,q,q["search"]["decouple"])
            if q:valid.append(q)
        if valid:yield min(valid,key=lambda q:(score(q),q["id"]))

def measures(row):
    if row["status"]!="PASS":return {"feasible":1}
    m=row["metrics"]
    pd=m.get("pdn")
    extra={} if not pd else dict(gap=pd["functional"]["gap_mm"],all_gaps=pd["signals"]["gap_mm"])
    if pd and pd["worst_squares"]!=None:extra["rail"]=pd["worst_squares"]
    return dict(**extra,**({"span":row["effects"]["span_mm"]} if row.get("effects",{}).get("links") else {}),feasible=0,wire=m["total"]["mm"],vias=m["total"]["vias"],area=m["area_mm2"],
                loop=m["power_copper"]["loop_total_mm"],detour=round(sum(row["detours"].values()),4),
                **{"return":m["reference"]["sensitive"]["uncovered_mm"]})

def note(row,winner,prior):
    current=measures(row)
    item=dict(id=row["id"],status=row["status"],actual=current,guard=list(row.get("guard",[])),
              incumbent=winner and winner["id"],net=row.get("net"),failure=str(row["reason"])[:240] if row["status"]!="PASS" else None)
    if prior and prior.get("action",{}).get("op")=="try":
        action=prior["action"]
        goal=action["goal"]
        base=prior["baseline"]
        delta=round(current[goal]-base[goal],4) if goal in current and goal in base else None
        item.update(goal=goal,hypothesis=action["hypothesis"],delta=delta,
                    outcome="blocked" if row["status"]!="PASS" or item["guard"] else
                    "unmeasured" if delta is None else "improved" if delta<0 else "unchanged" if delta==0 else "worse")
    return item

def validate(msg,ids,available,baseline):
    if not isinstance(msg,dict):raise ValueError("Experiment object required")
    op=msg.get("op")
    if op=="try":
        if set(msg)!={"op","id","hypothesis","goal"} or msg["id"] not in ids or msg["goal"] not in baseline:
            raise ValueError("Unknown experiment")
        reason=msg["hypothesis"]
    elif op in ("finish","clarify","stop") and (op!="finish" or available) and set(msg)=={"op","reason"}:
        reason=msg["reason"]
    else:raise ValueError("Action cannot publish a layout")
    if not isinstance(reason,str) or not 1<=len(reason.strip())<=320:raise ValueError("Short prediction required")
    return msg

def offer(q,hot):
    t=q["topology"]
    return dict(id=q["id"],operation=q["search"],size_mm=[v/MM for v in q["size"]],
                crossings=t["crossings"],residual=t["residual"],wire_est=q["estimate"]["total"],
                loop_est=q["estimate"]["loop"],nets={n:[t["nets"][n]["mm"],t["nets"][n]["crossings"]]
                         for n in hot if n in t["nets"]})

def packet(rows,winner,rest,recommended,notebook,advisory):
    last=rows[-1]
    ref=winner or last
    nets=ref.get("detours",{})
    prices=ref.get("actual",{}).get("signals",{})
    hot=sorted(set(nets)|set(prices),key=lambda n:(-nets.get(n,0)-8*prices.get(n,0),n))[:4]
    if last.get("net") and last["net"] not in hot:hot.insert(0,last["net"])
    return dict(actual=measures(ref),incumbent=winner and winner["id"],detours_mm=nets,
                vias_by_signal=prices,recommended=recommended["id"],history=notebook[-5:],
                advisory=advisory,net_columns=["MST_mm","crossings"],offers=[offer(q,hot) for q in rest])

def decide(agent,rows,winner,rest,recommended,ledger,keep):
    """Each proposal is bound to a trial. A may finish early, never waive a guard."""
    last=rows[-1]
    prior=rows[-2].get("experiment") if len(rows)>1 else None
    notebook=ledger.setdefault("notebook",[])
    notebook.append(note(last,winner,prior))
    if recommended is None:return None
    if agent.models.count["A"]>=agent.opts.calls:
        last["fallback"]="planner_budget"
        return recommended
    if winner and len(agent.pool)<32:
        rest.extend(rigid(agent.d,agent.plan,agent.pool[winner["id"]],agent.check,set(agent.pool)))
    reserve=4 if getattr(agent.opts,"paired_review",False) else 2
    if last["status"]=="PASS" and agent.models.use_b and agent.models.count["B"]+reserve<=agent.opts.reviews:
        staged=keep[last["id"]]
        agent.review("post_route",staged[0],staged[1],last.get("metrics"))
        advisory=agent.reviews[-1]["findings"]
    else:advisory=[]
    data=packet(rows,winner,rest,recommended,notebook,advisory)
    if agent.d.get("causal"):
        from .causal import effects
        data["incumbent_effects"]=(winner or last).get("effects")
        data["comparison"]=last.get("versus")
        data["hypotheses"]=agent.plan["hypotheses"]
        if agent.d.get("pdn_version"):
            data.update(paths=agent.d["paths"],controlled=last["controlled"] if "controlled" in last else [],
                        pdn=(winner or last).get("metrics",{}).get("pdn"),
                        measured_loops=(winner or last).get("metrics",{}).get("power_copper",{}).get("loops",[]))
        for offer_row,q in zip(data["offers"],rest,strict=True):
            prediction=effects(agent.d,q)
            offer_row["spans_mm"]=[t["span_mm"] for t in prediction["links"]]
            offer_row["span_mm"]=prediction["span_mm"]
    ids={q["id"] for q in rest}
    action=agent.models.ask("A","experiment",PROMPT,data,
                            lambda a:validate(a,ids,bool(winner),data["actual"]))
    last["experiment"]=dict(request_hash=digest(data),offered=sorted(ids),action=action,baseline=data["actual"])
    save(agent.path/f"experiment-{len(rows)}.json",data)
    if action["op"] in ("stop","clarify"):
        save(agent.path/"joint.json",ledger)
        raise StopRun("STOPPED" if action["op"]=="stop" else "CLARIFY",action["reason"])
    if action["op"]=="try" and winner and agent.deadline-monotonic()<55:
        last["cancelled"]="time_budget"
        return None
    if action["op"]=="finish":return None
    choice=next(q for q in rest if q["id"]==action["id"])
    if choice["id"] not in agent.pool and not agent.add([choice]):raise StopRun("STOPPED","Experiment limit")
    return choice

def audit(run,manifest,book):
    import json
    from .topology import select
    rows=book["rows"]
    notes=[]
    expected=[]
    seen=set()
    for i,row in enumerate(rows):
        if row["id"] in seen:raise ValueError("Repeated trial")
        seen.add(row["id"])
        subset=deepcopy(rows[:i+1])
        best=select(subset)
        prior=rows[i-1].get("experiment") if i else None
        notes.append(note(subset[-1],best,prior))
        nxt=rows[i+1]["id"] if i+1<len(rows) else None
        if nxt and row.get("next_id")!=nxt:raise ValueError("Trial sequence changed")
        if "experiment" not in row:continue
        e=row["experiment"]
        data=json.loads((run/f"experiment-{i+1}.json").read_text())
        ids={r["id"] for r in data["offers"]}
        actual=measures(best or subset[-1])
        if (e["request_hash"]!=digest(data) or data["history"]!=notes[-5:] or sorted(ids)!=e["offered"]
            or ids&seen or actual!=data["actual"] or actual!=e["baseline"] or data["incumbent"]!=(best and best["id"])):
            raise ValueError("Experiment evidence changed")
        action=validate(e["action"],ids,bool(best),actual)
        if row.get("cancelled")=="time_budget" and nxt is None and action["op"]=="try":
            if row.get("next_id"):raise ValueError("Cancelled experiment queued")
        elif action["op"] not in ("try","finish") or action.get("id")!=nxt:
            raise ValueError("Experiment not applied")
        expected.append((e["request_hash"],action))
    decisions=[json.loads(s) for s in (run/"decisions.jsonl").read_text().splitlines()]
    logged=[(a["evidence_hash"],a["accepted"]) for a in decisions if a["role"]=="A" and a["stage"]=="experiment" and "accepted" in a]
    if notes!=book["notebook"] or expected!=logged:raise ValueError("Planner notebook changed")
    reviews=[a for a in decisions if a["role"]=="B"]
    if reviews and not manifest["review_enabled"]:raise ValueError("Unexpected B review")
    for i,entry in enumerate(reviews,1):
        packet=json.loads((run/f"review-input-{i}.json").read_text())
        if set(packet)!={"stage","units","objectives","constraints","evidence"} or digest(packet)!=entry["request_hash"]:
            raise ValueError("Independent evidence changed")
    if manifest.get("paired_review"):
        from .review_stability import replay
        reviews=replay(run,reviews)
    for i,r in enumerate(rows,1):
        if "experiment" not in r:continue
        data=json.loads((run/f"experiment-{i}.json").read_text())
        opinions=[b.get("accepted",[]) for b in reviews if b["stage"]=="post_route" and b["state_version"]==i]
        if data["advisory"]!=(opinions[-1] if opinions else []):raise ValueError("Unbound reviewer feedback")
