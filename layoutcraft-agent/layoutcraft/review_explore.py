"""Measured current-path feedback and reversible, model-authored layout branches."""
from itertools import combinations
from .project import digest, sha
from .review_session import load, centers
from . import review_intent as intent, review_repair as repair, review_tradeoffs as trade


def enabled(w):
    return getattr(w, "manifest", {}).get("phase6", {}).get("version", 0) >= 4


def relative(before, after, modules=()):
    """Compare component centres modulo whole-board translation and right-angle rotation.
    The thresholds classify experiments only. They never determine design acceptance.
    """
    if before.keys()!=after.keys():
        raise ValueError("Placement inventories differ")
    keys=sorted(before)
    if len(keys)<2:return dict(kind="single",pairs=0,modules=[])
    def vector(p,a,b):
        return complex(p[b][0]-p[a][0],p[b][1]-p[a][1])
    edges=list(combinations(keys,2))
    old=[vector(before,a,b) for a,b in edges]
    new=[vector(after,a,b) for a,b in edges]
    step=min(range(4),key=lambda k:sum(abs(x*(-1j)**k-y) for x,y in zip(old,new)))
    moved=[]; shifts=[]
    for pair,x,y in zip(edges,old,new):
        x*=(-1j)**step
        size=max(abs(x),abs(y))
        diff=abs(x-y)
        shifts.append(diff)
        if diff>=2 and (abs(abs(y)-abs(x))>=.2*size or
                        (x.conjugate()*y).real<=.5*abs(x)*abs(y)):
            moved.append(pair)
    turns=[k for k in keys if (after[k][2]-before[k][2]-90*step)%360]
    affected=[]
    for mod in modules:
        refs=set(mod["refs"])
        if any((a in refs)!=(b in refs) for a,b in moved):
            affected.append(mod["id"])
    kind="reordered" if moved else "reoriented" if turns else "fine" if max(shifts)>.001 else "same"
    return dict(kind=kind,pairs=len(moved),examples=[list(z) for z in moved[:5]],
                max_shift_mm=round(max(shifts),4),modules=affected,turned=turns)


def snapshot(w,job):
    f,r,d,p=w.state(job)
    if r["status"]!="PASS" or r.get("trial") or r.get("duplicate_of") or not r.get("variant"):
        raise ValueError("Choose an original strict PASS route, not a layout or duplicate")
    pcb=f/r["variant"]/w.sch.with_suffix(".kicad_pcb").name
    if sha(pcb)!=r["board_sha256"]:
        raise ValueError("Stored copper changed")
    return dict(job=job,layout=r["layout"],board=r["board_sha256"],source=w.manifest["source"],
                seal=sha(f/"seal.json"),contract=digest(d),brief=digest(intent.frozen(w)))


def incumbent(w):
    events=[x["record"] for x in intent.events(w) if x["action"]=="anchor_saved"]
    if not events:return None
    prev=None
    for e in events:
        if e["prior"]!=prev or digest([e["snapshot"],e["action"],e["reason"],prev])!=e["id"]:
            raise ValueError("Anchor history changed")
        prev=e["id"]
    x=events[-1]["snapshot"]
    if snapshot(w,x["job"])!=x:raise ValueError("Anchor does not match this board")
    return x


def remember(w,job,action,reason):
    if (w.root/"selection.json").exists():raise ValueError("Selection sealed")
    intent.nonempty(reason)
    old=incumbent(w)
    token=snapshot(w,job)
    entries=[x["record"] for x in intent.events(w) if x["action"]=="anchor_saved"]
    prev=entries[-1]["id"] if entries else None
    w.event("anchor_saved",dict(id=digest([token,action,reason,prev]),snapshot=token,
            prior=prev,action=action,reason=reason,previous_job=old["job"] if old else None))
    return token


def anchor(w,action="list",job=0,reason=""):
    if action not in ("list","keep","restore"):raise ValueError("Use list, keep or restore")
    if not enabled(w):raise ValueError("Version 4 required")
    base=incumbent(w)
    if action=="keep" or action=="restore":
        target=job or (base["job"] if action=="restore" and base else 0)
        if not target:raise ValueError("Give the strict PASS job to keep")
        base=remember(w,target,action,reason)
    saved=[x["record"]["snapshot"]["job"] for x in intent.events(w) if x["action"]=="anchor_saved"]
    out=dict(incumbent=base,history=saved,seconds_left=w.remaining(),
             scope="Saved route is the default for rearrange(job=0). Explicit jobs still work. Assess, blind_review, review and deliver the chosen job.")
    if base:
        _,r,d,p=w.state(base["job"])
        out.update(centers=centers(d,p["poses"]),size_mm=[v/1e6 for v in p["size"]],
                   widths_mm={k:v/1e6 for k,v in d["c"]["widths"].items()})
    if trade.enabled(w):
        from . import review_choices
        out["candidates"]=review_choices.inventory(w)
        out["selection_fact"]="Eligible IDs exclude duplicates and trials. A placement family is not an electrical rank."
    return out


def targets(old,modules,spec,*,reference=None):
    """Apply only the member edits and pivot locations requested by the engineer."""
    if set(spec)-{"groups","centers","expectation","adjust_mm","relation","proposal","forecast"}:
        raise ValueError("Use expectation, groups or centers, optional proposal/adjust_mm/relation")
    intent.nonempty(spec.get("expectation"))
    result=dict(spec.get("centers",{}))
    if set(result)-old.keys():raise ValueError("Unknown centre member")
    for group in spec.get("groups",[]):
        if set(group)-{"module","refs","pivot","to_mm","dx_mm","dy_mm","turn","tweaks"}:
            raise ValueError("Unsupported group action")
        if ("module" in group)==("refs" in group):
            raise ValueError("Give module OR explicit refs")
        refs=modules[group["module"]] if "module" in group else group["refs"]
        pivot=group.get("pivot") or refs[0]
        dx,dy=group.get("dx_mm",0),group.get("dy_mm",0)
        if "to_mm" in group:
            if "dx_mm" in group or "dy_mm" in group:raise ValueError("Use either to_mm or offsets")
            x,y=group["to_mm"]
            dx,dy=x-old[pivot][0],y-old[pivot][1]
        if not group.get("pivot"):
            # Free groups rotate about the centre of their members' centre bounds.
            cx,cy=[(min(old[k][i] for k in refs)+max(old[k][i] for k in refs))/2 for i in (0,1)]
            offset=complex(old[pivot][0]-cx,old[pivot][1]-cy)
            shift=offset*(-1j)**(int(group.get("turn",0))//90)
            if "to_mm" in group:
                dx,dy=dx+shift.real,dy+shift.imag
            else:
                dx,dy=dx+shift.real-offset.real,dy+shift.imag-offset.imag
        moved=repair.transform(old,refs,pivot,dx,dy,group.get("turn",0),group.get("tweaks",{}))
        if moved.keys() & result.keys():raise ValueError("Overlapping groups. Give explicit disjoint refs.")
        result.update(moved)
    if not any((reference or old)[k]!=v for k,v in result.items()):raise ValueError("Move at least one member")
    return result


def batch(w,job,experiments):
    if job==0:job=(incumbent(w) or {}).get("job",0)
    _,r,d,p=w.state(job)
    if not 1<=len(experiments)<=6 or not (r.get("partial_map") or r["status"]=="PASS"):
        raise ValueError("Need 1..6 alternatives on a copper job")
    old=centers(d,p["poses"])
    graph=intent.frozen(w)["circuit"]
    modules={m["id"]:m["refs"] for m in graph["modules"]}
    out=[]
    for i,spec in enumerate(experiments):
        row=dict(index=i)
        out.append(row)
        try:
            names=graph["relations"]
            if trade.enabled(w):
                from . import review_impact, review_inherit
                names=review_impact.catalogue(w.source,graph)
            if "relation" in spec and spec["relation"] not in names:
                raise ValueError("Name a declared current path")
            inheritance=[]
            if trade.enabled(w):
                edits,inheritance=review_inherit.expand(w,old,graph,spec)
            else:
                edits=targets(old,modules,spec)
            extra=spec.get("proposal",{})
            if "centers" in extra:raise ValueError("Give centers at experiment level")
            v=w.place(dict(extra,centers=edits),job,spec.get("adjust_mm",0),group=spec,forecast=spec.get("forecast"),
                      **({"inheritance":inheritance} if inheritance else {}))
            if inheritance:
                row.update(inheritance=inheritance,legalization=v["legalization"],verification="REROUTE_REQUIRED")
            row.update(layout=v["job"],status=v["status"],changed=v["changed"],
                       hard=v["hard_errors"],fab=v["fabrication"],entries=v["blocked_entries"],
                       issues=v["violations"][:6] if isinstance(v["violations"],list) else v["violations"])
            _,_,next_d,next_p=w.state(v["job"])
            row["actual_change"]=relative(old,centers(next_d,next_p["poses"]),graph["modules"])
            if v["status"]=="READY" and d==next_d:
                try:
                    info,_,_=w.repair_plan(job,v["job"],[],None)
                    row.update(held=len(info["retained"]),release_reasons=info["reasons"])
                except ValueError:row["resume"]="Use route for a fresh search"
        except (ValueError,KeyError,IndexError,TypeError,AttributeError) as ex:
            row["error"]=str(ex)[:260]
    return dict(source=job,alternatives=out,seconds_left=w.remaining(),
                scope="Geometry only. Choose a READY layout for real route. No candidate replaces the saved board.")


def paths(circuit,rows):
    out=[]
    for key in circuit["order"]:
        rel=circuit["relations"][key]
        row=rows[key]
        for i,leg in enumerate(row.get("sheet",[])):
            a,b=row["links"][i]
            length=row["copper_legs"][i]
            direct=row["pad_legs"][i]
            out.append(dict(relation=key,priority=rel["priority"],modules=rel["modules"],pair=[a,b],
                            xy_mm=length,straight_mm=direct,
                            detour=round(length/direct,2) if direct and length is not None else None,
                            **{k:leg[k] for k in ("max_mohm","drop_mv","assumed_ma","transfer","return_span","unverified") if k in leg},
                            peak=leg.get("loss_tiles",[None])[0]))
    def order(x):
        return (x["priority"]!="P0",-x.get("drop_mv",0),-x.get("max_mohm",0))
    return sorted(out,key=order)


def feedback(w,job,brief,report):
    from . import review_circuit as circuit,review_current as dc
    _,r,d,p=w.state(job)
    graph=brief["circuit"]
    data=report["measurements"]
    routed=data["status"]=="PASS" and not r.get("trial") and not r.get("duplicate_of")
    base=incumbent(w)
    if not base and routed:base=remember(w,job,"first","First strict pass retained")
    pool={}
    if trade.enabled(w) and report["metric"]=="copper_mm":
        from . import review_choices
        pool["candidates"]=review_choices.inventory(w)
    if not base:return dict(saved=None,**pool)
    j=base["job"]
    out=dict(saved=j,seconds_left=w.remaining(),**pool)
    _,_,bd,bp=w.state(j)
    now=centers(d,p["poses"])
    out["change_from_saved"]=relative(centers(bd,bp["poses"]),now,graph["modules"])
    if j!=job:
        prev=circuit.measurements(w,j,graph)
        if routed:
            if trade.enabled(w):
                out["against_saved"]=trade.compare(graph,prev,data,brief["checks"])
            else:out["against_saved"]=dc.highlights({str(j):dc.changes(prev["rows"],data["rows"])})[str(j)]
        elif data["status"]=="READY":
            diffs=[]
            for key in graph["order"]:
                for i,pair in enumerate(data["rows"][key]["links"]):
                    a=prev["rows"][key]["pad_legs"][i]
                    b=data["rows"][key]["pad_legs"][i]
                    if a is not None and b is not None and abs(a-b)>.001:
                        diffs.append(dict(relation=key,pair=pair,delta_pad_mm=round(b-a,3)))
            out["geometry_only"]=sorted(diffs,key=lambda x:-abs(x["delta_pad_mm"]))[:8]
        else:
            out["fallback"]="Saved job remains intact. Use anchor restore, or rearrange(job=0)."
    if pool:
        options=pool["candidates"]
        if len(options["families"])==1 and len(options["eligible"])>1:
            out["coverage"]="Only one relative layout so far. Another successful route does not establish a second placement."
        if routed and len(options["families"])==1:
            out["coverage"]="Only one relative layout. Even when all personal targets are met, check a different critical group if the likely impact warrants it."
        if options["repeated_failures"] and not routed:
            out["reconsider"]="Check the failed net and affected modules. Different entry or orientation may help. Search failure is not proof of impossibility."
    if routed:
        if pool and "dc_paths" in report:
            from . import review_inherit
            out.update(review_inherit.compact(review_inherit.evidence(w,brief,report,pool["candidates"])))
        items=paths(graph,data["rows"])
        out.update(current_paths=items[:12],total_legs=len(items),centers=now,
                   groups={x["id"]:x["refs"] for x in graph["modules"]},
                   meaning="Peak.center_mm uses the same board origin as centers. Peak = highest I²R share in a 2 mm tile for worst contact, not temperature. Transfer is specified sense. Return_span screens other ground pads (mean per pin), not declared loads. See assess(full=true) for all legs.",
                   next="Test a different module order/orientation from saved via rearrange; compare supply AND return. Keep an improved PASS with anchor or restore saved.")
        if trade.enabled(w) and report.get("impact"):
            # Show the model how to address functional groups crossing ownership
            # boundaries without prescribing coordinates or placing a part.
            across=[x for x in report["impact"] if len(x["modules"])>1 and x["reason"]!="STATIC"]
            out["joint_options"]=[dict(relations=[x["relation"]],refs=x["refs"],reason=x["reason"],
                                       shares=[y["relation"] for y in across if y!=x and
                                               set(y["refs"]).intersection(x["refs"])][:4])
                                  for x in across[:4]]
            out["next"]="Use shared endpoints to form one group with relations:[...] in rearrange. Consider strengths.other/from_job. Compare a new real route with saved and donor. Explain remaining risk if stopping."
        from . import review_decision
        if review_decision.enabled(w):
            out["next"]="Choose freely among copper edits, placement, module moves, or keeping a saved board. Compare matched loads and both legs. No preferred move type."
    return out
