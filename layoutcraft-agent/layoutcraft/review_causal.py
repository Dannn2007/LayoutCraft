"""Link declared failure hypotheses to matched, existing observations. No scoring or routing."""
from . import review_guidance as guidance
from .review_session import load

DC=("drop_mv","sense_uv")
PULSE=("droop_mv","overshoot_mv","pulse_ir_mv")


def _ports(brief,rel):
    """Require both physical legs of the declared supply port, never just a shared net."""
    links=[set(pair) for pair in rel["links"]]
    ports=[]
    for p in brief.get("simulation",{}).get("probes",[]):
        cap=p["capacitor"]
        ends=(p["supply"],p["return_pin"])
        if all(any(pin in pair and any(x.rsplit(".",1)[0]==cap for x in pair)
                   for pair in links) for pin in ends):
            ports.append([*ends,cap])
    return ports


def metrics(brief,rel):
    supported=[]
    if rel.get("current_ma"):
        if len(rel["links"])==1 or rel.get("dc_budget",{}).get("series"):
            supported.append("drop_mv")
        if rel.get("sense") and not any(set(rel["sense"])==set(p) for p in rel["links"]):
            supported.append("sense_uv")
    if _ports(brief,rel):supported.extend(PULSE)
    return supported


def validate(w,brief,plan):
    from .review_choices import eligible
    if not guidance.enabled(w) or not isinstance(plan,dict) or set(plan)!={"base","effects"}:
        raise ValueError("Use electrical={base:strict PASS job,effects:[...]} in a guided session")
    base,items=plan["base"],plan["effects"]
    if type(base)!=int or base<=0 or not (w.folder(base)/"seal.json").is_file() or not eligible(w.checked(base)[1]):
        raise ValueError("Choose a sealed, original strict PASS as the electrical baseline")
    if not isinstance(items,list) or not 1<=len(items)<=4:
        raise ValueError("Predict 1..4 electrical effects")
    seen=set()
    for item in items:
        if not isinstance(item,dict) or set(item)!={"relation","metric","direction"}:
            raise ValueError("Each effect needs relation, metric and direction")
        k,m=item["relation"],item["metric"]
        if not isinstance(k,str) or k not in brief["circuit"]["relations"]:
            raise ValueError("Choose a declared relation")
        supported=metrics(brief,brief["circuit"]["relations"][k])
        if m not in supported or (k,m) in seen or item["direction"] not in ("down","flat","up"):
            raise ValueError(f"Unique down/flat/up predictions for {k} require one of {supported}")
        seen.add((k,m))


def prediction(w,job):
    folder,result=w.checked(job)
    request=load(folder/"request.json")
    plan=(request.get("forecast") or {}).get("electrical")
    # A placement forecast follows only its own direct route. Resume has a separate intervention.
    if not plan and request["kind"]=="route" and request["parent"]==result.get("layout"):
        parent,_=w.checked(request["parent"])
        plan=(load(parent/"request.json").get("forecast") or {}).get("electrical")
    return plan


def _trend(values):
    if not values or None in values:return "unknown"
    if min(values)>0:return "up"
    if max(values)<0:return "down"
    if max(values)==min(values)==0:return "flat"
    return "mixed"


def _delta(cur,old):
    if cur is None or old is None:return None
    return round(cur-old,9)


def report(w,brief,current,plan):
    from . import review_circuit as circuit, review_impact as impact, review_tradeoffs as trade
    graph=brief["circuit"]
    measured=current["circuit"]
    pair=current.get("alternatives",{}).get("comparison",{})
    base=pair.get("before")
    prev=circuit.measurements(w,base,graph)["rows"] if base else {}
    prior=trade.paths(graph,prev,brief["checks"]) if base else {}
    sim=current.get("simulation",{})
    change=sim.get("change",{})
    pulses=(change["rows"] if base and sim.get("against")==base and sim.get("status")=="COMPUTED"
            and change.get("status")=="COMPUTED" and sim.get("previous_evidence") and sim.get("evidence") else [])
    effects={(x["relation"],x["metric"]):x["direction"] for x in (plan or {}).get("effects",[])}
    nodes={}
    predictions=[]
    attention=[]
    for k in graph["order"]:
        rel=graph["relations"][k]
        row=measured["measurements"]["rows"][k]
        ports=_ports(brief,rel)
        diff=_delta(impact.total(row),impact.total(prev[k])) if base else None
        node=dict(modules=rel["modules"],role=rel["role"],condition=rel.get("impact",{}).get("condition","UNKNOWN"),
                  basis=rel["basis"],risk=rel["failure"],verify=rel["verify"],copper_delta_mm=diff,
                  evidence={},signals=[])
        if rel.get("sense"):node["sense"]=rel["sense"]
        if rel.get("current_ma"):node["assumed_ma"]=rel["current_ma"]
        for m in metrics(brief,rel):
            if m in DC:
                now=measured.get("dc_paths",{}).get(k,{}).get(m,{})
                before=prior.get(k,{}).get(m,{}).get("value")
                changes=[_delta(now.get("value"),before)]
                evidence=dict(now,previous=before)
            else:
                changes=[case[m] for r in pulses if r["port"] in ports for case in r["delta"]]
                evidence=dict(cases=len(changes))
            trend=_trend(changes)
            if trend!="unknown":evidence["delta_range"]=[min(changes),max(changes)]
            node["evidence"][m]=dict(evidence,trend=trend)
            if evidence.get("status")=="EXCEEDED":node["signals"].append(m+":OVER_BUDGET")
            if trend=="mixed":node["signals"].append(m+":CASE_DEPENDENT")
            if trend=="up":
                signal="SHORTER_BUT_HIGHER" if diff is not None and diff<0 else "HIGHER"
                node["signals"].append(m+":"+signal)
            if (k,m) in effects:
                expected=effects[k,m]
                outcome=("UNKNOWN" if base!=plan["base"] or trend=="unknown" else
                         "MIXED" if trend=="mixed" else "MATCH" if expected==trend else "MISS")
                predictions.append(dict(relation=k,metric=m,expected=expected,
                                        observed=trend if base==plan["base"] else "unknown",outcome=outcome))
                if outcome!="MATCH":node["signals"].append(m+":"+outcome)
        if ports:node["ports"]=ports
        if not node["evidence"]:node["gap"]="No matched DC or pulse endpoint. Review the declared failure independently."
        if node["signals"]:attention.append(k)
        nodes[k]=node
    extra={}
    if brief.get("module_notes"):
        from .review_module import observations
        extra["module_review"]=observations(brief,measured,current["checks"])
    return dict(**extra,against=base,forecast_base=(plan or {}).get("base"),predictions=predictions,attention=attention,
                nodes=nodes,simulation=sim.get("status","UNVERIFIED"),
                scope="Trends across matched cases only. HIGHER is not a failure. Check absolute margins and other modules. No proof of cause, EMI, stability or hardware.")


def concise(data):
    keys=list(dict.fromkeys(data["attention"]+[x["relation"] for x in data["predictions"]]+list(data["nodes"])))
    return dict(data,nodes={k:data["nodes"][k] for k in keys[:3]},total=len(keys))
