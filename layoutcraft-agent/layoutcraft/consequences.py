"""Pre-route, incumbent-relative estimates for A. No candidate copper or cross-board learning."""

PROMPT="""
Read counterfactual before routing. Net changes are predictions from pad trees and observed detour;
risk is an ordering hint, not a calibrated probability. Prefer a controlled change with limited collateral damage.
For the first action after failure use failure as the primary target. If a board has passed, always predict
wire_mm and vias, plus functional_gap_mm when available. Include a real improvement target, not projected
area/crossings or pre-known constants. Tie evidence to the goal. Inspect previous errors and avoid repeating
a rejected change. Do not infer that a change in two controls isolates the effect of either one."""

def check_predictions(action,base):
    if action["op"]=="finish" or not base or base["failure"]:return
    q=action["diagnosis"]
    preds=q["predictions"]
    keys={p["key"] for p in preds}
    if q["evidence"]!=preds[0]["key"] or not ({"wire_mm","vias","functional_gap_mm"}&base.keys())<=keys:
        raise ValueError("Predict goal, board wire, vias and measured functional gap")
    if keys & {"failure","projected_wire_mm","area_mm2","projected_crossings","access_mm"}:
        raise ValueError("Do not claim known or fixed quantities as engineering outcomes")

def hints(d,parent,poses,prior,rows):
    ref=parent["topology"]
    evidence=(prior or {}).get("metrics",{})
    measured=evidence.get("by_net",{})
    crit=(evidence.get("pdn") or {}).get("critical",{})
    known=set(d["c"]["critical"])|set(crit)
    failed=(rows[-1].get("net") if rows and not evidence else None)
    errors={}
    for r in rows:
        for t in r.get("chief_outcome",{}).get("tests",[]):
            if t["direction_test"]=="MISS":errors[t["key"]]=[t["predicted_delta"],t["actual_delta"]]
    bank={}
    for p in poses:
        topo=p["topology"]
        moved=[r for r,v in p["poses"].items() if tuple(v)!=tuple(parent["poses"][r])]
        affected={n for r in moved for n in d["items"][r]["pins"].values()}
        wires=added=uncertainty=0
        gap=0.0
        coverage=[]
        records=[]
        for n,now in topo["nets"].items():
            old=ref["nets"].get(n)
            if not old:continue
            step=now["mm"]-old["mm"]
            crosses=now["crossings"]-old["crossings"]
            if n not in affected and not crosses:continue
            seen=measured.get(n,{}).get("mm")
            factor=max(1,min(2,seen/old["mm"])) if seen and old["mm"]>0 else 1
            # Preserve unaffected copper in the estimate. Do not convert crossings directly into vias.
            delta=step*factor
            wires+=delta
            protected=n in known or now["protected"]
            if protected:added+=max(delta,0)+max(crosses,0)
            uncertainty+=abs(crosses)+int(now["layer"]!=old["layer"])
            f=crit.get(n,{})
            if f.get("tier")=="functional" and f.get("length_mm") and f.get("gap_mm") is not None:
                gap+=delta*f["gap_mm"]/f["length_mm"]
                coverage.append(n)
            records.append(dict(net=n,protected=protected,old_mm=seen,tree_delta=round(step,4),
                       length_delta=round(delta,4),crossing_delta=crosses,old_gap=crit.get(n,{}).get("gap_mm")))
        residual=topo["residual"]-ref["residual"]
        inner=topo["inward"]-ref["inward"]
        load=round(p["estimate"]["load"]-parent["estimate"]["load"],5)
        pressure=residual+inner
        cost=round(added+max(0,pressure)+max(0,wires)+.1*uncertainty,4)
        records.sort(key=lambda r:(r["net"]!=failed,not r["protected"],-abs(r["length_delta"]),r["net"]))
        bank[p["id"]]=dict(moved=moved[:10],count=len(moved),affected_nets=len(affected),
            wire_delta_mm=round(wires,4),same_face_crossing_delta=residual,inward_delta=inner,
            functional_gap_if_coverage_unchanged=round(gap,4) if coverage else None,
            affected_functional=len(coverage),
            load_delta=load,changed_crossings_or_layers=uncertainty,collateral_cost=cost,
            failed_net_touched=failed in affected if failed else None,
            highlights=records[:5])
    return dict(origin=parent["id"],basis="same placement and last verified copper only; signs uncertain",
        previous_misses=errors,failed_net=failed,options=bank)


def copper_envelope(d,parent,poses,prior,wire):
    """Measure only routed reference copper. No candidate is trial-routed by this estimator."""
    from .geometry import pads
    from .router import pad_geometry
    from .project import MM
    from shapely import LineString,Point,STRtree
    if not prior or prior["status"]!="PASS" or wire is None:return None
    variants=[]
    for row in prior.get("copper_trials",[]):
        if row["status"]!="PASS":continue
        m=row["metrics"]
        variants.append(dict(kind=row["id"],wire_delta=round(m["total"]["mm"]-prior["metrics"]["total"]["mm"],5),
             vias_delta=m["total"]["vias"]-prior["metrics"]["total"]["vias"],
             gap_delta=round(m["pdn"]["functional"]["gap_mm"]-prior["metrics"]["pdn"]["functional"]["gap_mm"],5)
                       if m.get("pdn") and prior["metrics"].get("pdn") else None))
    clearance=d["c"]["clearance"]
    tracks=[]
    for n,z,u,v,w in wire["tracks"]:
        tracks.append((n,z,LineString([u,v]).buffer(w/2+clearance)))
    via_r=d["c"].get("via_nm",[700000])[0]/2
    vias=[(n,Point(p).buffer(via_r+clearance)) for n,p in wire["vias"]]
    tree=STRtree([t[2] for t in tracks])
    drilled=STRtree([t[1] for t in vias])
    result={}
    for cand in poses:
        changed={r for r,v in cand["poses"].items() if tuple(v)!=tuple(parent["poses"][r])}
        touched={n for r in changed for n in d["items"][r]["pins"].values()}
        blocked=set()
        blocked_vias=set()
        for t in pads(d,{r:cand["poses"][r] for r in sorted(changed)}):
            for face,area in pad_geometry(t,cand["poses"][t["ref"]]).items():
                for i in tree.query(area,predicate="intersects"):
                    n,z,_=tracks[i]
                    if n!=t["net"] and z==face:blocked.add(n)
                for i in drilled.query(area,predicate="intersects"):
                    if vias[i][0]!=t["net"]:blocked_vias.add(int(i))
        interrupted=blocked-touched
        affected_vias=sum(n in touched|interrupted or i in blocked_vias for i,(n,_) in enumerate(vias))
        important=set((prior["metrics"].get("pdn") or {}).get("critical",{}))
        result[cand["id"]]=dict(displaced_tracks=sorted(blocked),untouched_nets_disrupted=sorted(interrupted),
              existing_vias_exposed=affected_vias,overlapped_vias=len(blocked_vias),
              critical_nets_disrupted=sorted(important&blocked),
              ground_touched=bool(set(d["joint"]["groups"]["ground"])&(touched|blocked)))
    return dict(chosen=prior.get("chosen"),cases=variants,layouts=result,
             limits="Incumbent-only clearance screen and alternate pours. Exposed vias can be retained or replaced. No visibility of future copper.")

GUIDE="""
Also inspect copper_envelope when available. It checks candidate pads against existing routes before a trial.
Use the chosen copper variant and the measured change under alternative pours. If a ground intervention
changes shield feasibility, state the risk of switching variant separately from your same-mode prediction.
A crossing is not a via. Judge plated vs SMD launches, exposed existing vias and displaced third-party nets;
include the possibility of no change. Avoid a board-wide repack when a local change preserves proven exits.
Keep uncertainty visible and never submit a trial based only on the number of apparent crossings."""

