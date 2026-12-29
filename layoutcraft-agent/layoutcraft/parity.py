"""Conservative PCB-to-PCB comparisons. Never infer electrical sign-off from proxies."""

def regressions(a,b):
    """a and b use the same net taxonomy. A gain on another net cannot cancel a loss."""
    pa,pb=a.get("pdn"),b.get("pdn")
    out=[]
    def no_worse(name,u,v,larger=False):
        if u is not None and (v is None or (v<u if larger else v>u)):out.append(name)
    if pa and pb:
        no_worse("return:unreached",pa["unreached_returns"],pb["unreached_returns"])
        for category in ("signals","functional"):
            for field in ("covered_pct","gap_mm","longest_segment_gap_mm"):
                no_worse(category+":"+field,pa[category][field],pb[category][field],field=="covered_pct")
        for n,t in pa["critical"].items():
            other=pb["critical"].get(n,{})
            if "connected_gap_mm" in t:no_worse(n+":connected_gap_mm",t["connected_gap_mm"],other.get("connected_gap_mm"))
            for field in ("gap_mm","covered_pct","longest_segment_gap_mm","length_mm","vias"):
                no_worse(n+":"+field,t[field],other.get(field),field=="covered_pct")
        loads={(t["net"],t["port"],t["sink"]):t["squares"] for t in pb["feeds"]}
        for f in pa["feeds"]:
            key=f["net"],f["port"],f["sink"]
            no_worse("feed:"+"/".join(key),f["squares"],loads.get(key))
    elif pa:out.append("missing_reference")
    for key in ("supply","phase","sense","logic"):
        for field in ("min_mm","below_035_mm","squares"):
            no_worse(key+":"+field,a["groups"][key][field],b["groups"][key][field],field=="min_mm")
    for x,y in zip(a["pairs"],b["pairs"]):
        no_worse("pair:skew",x["skew_mm"],y["skew_mm"])
        no_worse("pair:coupled",x["near_1mm_pct"],y["near_1mm_pct"],True)
    if len(a["pairs"])!=len(b["pairs"]):out.append("pair:missing")
    ca,cb=a["power_copper"],b["power_copper"]
    no_worse("loop:missing",ca["unresolved"],cb["unresolved"])
    paths={q["pin"]:q["projected_mm"] for q in cb["loops"]}
    for q in ca["loops"]:no_worse("loop:"+q["pin"],q["projected_mm"],paths.get(q["pin"]))
    if a.get("pin_evidence"):
        from .electrical import extra_losses
        out.extend(extra_losses(a,b))
    return sorted(set(out))

def assess(reference,trial):
    if not trial:return dict(status="INCOMPLETE",release=False,physical="UNVERIFIED")
    no_faults=not any(trial[k] for k in ("opens","errors","parity","pin_mismatches","parts_changed"))
    a,b=reference["electrical"],trial["electrical"]
    losses=regressions(a,b)
    unknown=[]
    for side,m in (("original",a),("candidate",b)):
        if not m.get("pdn"):unknown.append(side+":reference")
        elif any(f["squares"] is None for f in m["pdn"]["feeds"]):unknown.append(side+":feed")
        if m["power_copper"]["unresolved"]:unknown.append(side+":loop")
    if reference["parity"] or reference["pin_mismatches"] or not reference["connected_partition_same"]:
        unknown.append("original:schematic_or_mechanical_difference")
    if reference["layers"]!=trial["layers"]:unknown.append("different_stack")
    if not trial["connected_partition_same"]:no_faults=False
    gain={key:round(trial[key]-reference[key],5) for key in ("area","wire","vias")}
    if not no_faults:status="INCOMPLETE"
    elif losses:status="PROXY_REGRESSION"
    elif any(t>=0 for t in gain.values()):status="GEOMETRY_TARGET_MISSED"
    else:status="UNVERIFIED"
    return dict(status=status,release=False,physical="UNVERIFIED",geometry_delta=gain,
                complete=no_faults,losses=losses,unresolved=unknown,
                requires=["mechanical_fit","current_and_voltage_drop","signal_integrity","thermal","EMC","bench_under_load"])
