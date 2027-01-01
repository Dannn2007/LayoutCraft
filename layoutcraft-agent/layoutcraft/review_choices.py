"""Checked alternative inventory. No merit ranking, model calls or implicit routing."""
from collections import defaultdict
from .project import digest
from .review_session import centers
from . import review_explore as ex, review_intent as intent, review_tradeoffs as trade


def eligible(result):
    return (result["status"]=="PASS" and bool(result.get("variant")) and not result.get("trial")
            and not result.get("duplicate_of"))


def classify(entries):
    """Group accepted jobs by relative poses, ignoring unconnected hardware for this count."""
    groups={}
    jobs=[]
    for j,pos in entries:
        for rep,base in groups.items():
            kind=ex.relative(base,pos)["kind"]
            if kind!="reordered":break
        else:
            rep=j
            groups[j]=pos
            kind="first" if len(groups)==1 else "reordered"
        jobs.append(dict(job=j,representative=rep,kind=kind))
    return jobs


def inventory(w):
    events=[e["record"] for e in intent.events(w) if e["action"]=="sealed"]
    ids=[x["job"] for x in events]
    if len(ids)!=len(set(ids)) or set(ids)!={int(p.parent.name) for p in w.jobs.glob("*/seal.json")}:
        raise ValueError("Unregistered or missing job in candidate history")
    accepted=[]
    copies={}
    failures=defaultdict(list)
    proofs=[]
    for j in sorted(ids):
        _,r=w.checked(j)
        if r["job"]!=j:raise ValueError("Candidate ID mismatch")
        if r.get("duplicate_of"):
            copies[str(j)]=r["duplicate_of"]
        elif eligible(r):
            _,_,d,p=w.state(j)
            here={k:v for k,v in centers(d,p["poses"]).items() if any(d["items"][k]["pins"].values())}
            accepted.append((j,here))
            proofs.append([j,r["board_sha256"]])
        elif r["status"]=="SEARCH_FAILED":
            fail=r.get("diagnostic",{})
            failures[(fail.get("net"),fail.get("reason"))].append(j)
    jobs=classify(accepted)
    reps=[x["job"] for x in jobs if x["job"]==x["representative"]]
    return dict(eligible=[j for j,_ in accepted],families=reps,placement=jobs,duplicates=copies,
                repeated_failures=[dict(net=k[0],symptom=k[1],jobs=v) for k,v in failures.items() if len(v)>1],
                proof=digest(proofs))


def alternative(pool,job,saved=None):
    """Pick a comparison partner only. For rollback to the first, include a later branch."""
    options=[j for j in pool["eligible"] if j!=job]
    if not options:return 0
    if saved in options:return saved
    if job!=pool["eligible"][0]:return pool["eligible"][0]
    return options[-1]


def port_change(sim):
    if not sim:return dict(status="NOT_REQUESTED")
    if sim.get("status")!="COMPUTED" or sim.get("change",{}).get("status")!="COMPUTED":
        return dict(status="SKIPPED" if sim.get("status")=="SKIPPED" else "UNVERIFIED")
    rows=[]
    for row in sim["change"]["rows"]:
        cases=row["delta"]
        vals=[v["droop_mv"] for v in cases]
        if not vals:continue
        summary=dict(port=row["port"],delta_droop_mv=[min(vals),max(vals)],
                     delta_overshoot_mv=[min(v["overshoot_mv"] for v in cases),max(v["overshoot_mv"] for v in cases)])
        if "contacts" in row:summary["contacts"]=row["contacts"]
        for key in ("condition","copper_delta"):
            if key in row:summary[key]=row[key]
        if "delta_abs_ground_ir_uv" in row:summary["delta_abs_ground_ir_uv"]=row["delta_abs_ground_ir_uv"]
        rows.append(summary)
    if not rows:return dict(status="UNVERIFIED")
    return dict(status="COMPUTED",against=sim["against"],conditions=sim["conditions"],rows=rows,
                scope="Current minus baseline over identical declared pulse cases, not hardware")


def pair(w,first,second):
    from . import review_circuit as circuit, review_spice
    if first==second or not all(eligible(w.checked(j)[1]) for j in (first,second)):
        return dict(status="NO_DISTINCT_STRICT_PAIR")
    brief=intent.frozen(w)
    graph=brief["circuit"]
    a,b=(circuit.measurements(w,j,graph) for j in (first,second))
    table=trade.compare(graph,a,b,brief["checks"],full=True)
    from . import review_impact,review_inherit
    groups=review_impact.catalogue(w.source,graph)
    ma=review_inherit.metrics(groups,a,table["previous_dc_paths"])
    mb=review_inherit.metrics(groups,b,table["dc_paths"])
    table["physical_groups"]={k:review_inherit.compare_donor(ma[k],mb[k]) for k in ma if ma[k]!=mb[k]}
    plan=brief.get("simulation")
    if plan:
        report=review_spice.assessment(w,second,first,plan)
        table["pulse"]=port_change(report)
        table["simulation_evidence"]=[report.get("previous_evidence"),report.get("evidence")]
    return table


def summary(w,record,pool):
    """Review an older version against the explicit partner independent of the lineage."""
    from . import review_circuit as circuit
    brief=intent.frozen(w)
    graph=brief["circuit"]
    own=record["circuit"]["measurements"]
    other=record.get("against")
    result=dict(inventory=pool,selection=record["job"])
    from . import review_inherit
    result.update(review_inherit.evidence(w,brief,record["circuit"],pool))
    if other and other!=record["job"] and other in pool["eligible"]:
        prev=circuit.measurements(w,other,graph)
        result["comparison"]=trade.compare(graph,prev,own,brief["checks"])
        result["pulse"]=port_change(record.get("simulation"))
    elif len(pool["eligible"])>1:
        result["uncompared"]=True
    result["stop_review"]=dict(
        placement_families=len(pool["families"]),
        local_options=len(result["strengths"]["other"]),
        met_with_shorter_option=len(result["strengths"]["met_with_shorter_option"]),
        unresolved=trade.exceptions(record["circuit"]["dc_paths"]),
        scope="Explain why another group arrangement is or is not worthwhile. Do not trade away hard limits.")
    return result


def choice(w,record):
    """Record what could have been chosen, even when prose says only one board passed."""
    pool=inventory(w)
    j=record["job"]
    if j not in pool["eligible"]:raise ValueError("Review requires an original strict PASS")
    compared=record.get("alternatives",{}).get("comparison",{}).get("before")
    from . import review_inherit
    local=review_inherit.evidence(w,intent.frozen(w),record["circuit"],pool)
    if local["local_proof"]!=record["alternatives"]["local_proof"]:
        raise ValueError("Candidate evidence changed. Refresh assessment and blind review.")
    return dict(job=j,eligible=pool["eligible"],families=pool["families"],duplicates=pool["duplicates"],
                **review_inherit.compact(local),
                compared_with=compared,not_paired=[i for i in pool["eligible"] if i not in (j,compared)],
                proof=pool["proof"],saved=(ex.incumbent(w) or {}).get("job"))
