"""Transfer only selected poses, then measure the actual branch against each source."""
from . import review_impact as impact, review_tradeoffs as trade
from .project import digest
from .review_session import centers,load


def expand(w,old,graph,spec):
    """Resolve disjoint functional groups without touching a saved candidate."""
    from . import review_explore as ex
    groups=impact.catalogue(w.source,graph)
    modules={m["id"]:m["refs"] for m in graph["modules"]}
    resolved=[]
    inherited=[]
    pose_source=dict(old)
    seen=set(spec.get("centers",{}))
    for original in spec.get("groups",[]):
        group=dict(original)
        keys=group.pop("relations",None)
        if keys is not None:
            if (not isinstance(keys,list) or not keys or len(set(keys))!=len(keys)
                or "module" in group or "refs" in group or set(keys)-groups.keys()):
                raise ValueError("Provide distinct, known relations instead of refs/module")
            group["refs"]=sorted({ref for key in keys for ref in groups[key]["refs"]})
        refs=modules[group["module"]] if "module" in group else group.get("refs",[])
        if not refs or seen.intersection(refs):
            raise ValueError("Overlapping/empty edits. Combine related IDs into one group or use disjoint refs.")
        seen.update(refs)
        if "from_job" in group:
            j=group.pop("from_job")
            pivot=group.get("pivot")
            if type(j)!=int or j<=0 or pivot not in refs:
                raise ValueError("Inheritance needs a strict PASS job and explicit pivot in the group")
            token=ex.snapshot(w,j)
            _,_,d,p=w.state(j)
            donor=centers(d,p["poses"])
            # The donor contributes relative poses, never global board position,
            # constraints, wires or verification status.
            for ref in refs:
                pose_source[ref]=donor[ref]
            if "to_mm" not in group:
                group["to_mm"]=[old[pivot][i]+group.pop(axis,0) for i,axis in enumerate(("dx_mm","dy_mm"))]
            selected=keys or [k for k,r in groups.items() if set(r["refs"])<=set(refs)]
            if not selected:raise ValueError("No complete measured relation in donor group")
            inherited.append(dict(from_job=j,board=token["board"],seal=token["seal"],pivot=pivot,
                                  refs=sorted(refs),relations=selected))
        resolved.append(group)
    # ex.targets checks actual changes against its input, which can be a donor.
    edits=ex.targets(pose_source,modules,dict(spec,groups=resolved),reference=old)
    return edits,inherited


def metrics(groups,measurement,accounts):
    """Separate comparable quantities. A shorter route is only a geometry observation."""
    out={}
    for key,r in groups.items():
        row=measurement["rows"][key]
        a=accounts.get(key,{})
        data={}
        for m in ("drop_mv","sense_uv"):
            if m in a:data[m]=a[m]["value"]
        if len(row["links"])==1 or trade.ring(row["links"],r.get("nets",[])) or key.startswith(("@commutation","@bypass")):
            data["xy_mm"]=impact.total(row)
        for i,pair in enumerate(row["links"]):
            label=" ".join(pair)
            if len(row["links"])>1:
                data[label+" mm"]=impact.legs(row)[i]
            # Direct measured pair, not a sum of unrelated current injections.
            leg=a.get("legs",[])
            if "drop_mv" not in a and i<len(leg) and "drop_mv" in leg[i]:
                data[label+" mV"]=leg[i]["drop_mv"]
            if key.startswith("@direct"):
                data["direct_mohm"]=row.get("sheet",[{}])[i].get("max_mohm")
        out[key]=data
    return out


def strengths(groups,values,job,order):
    """Best observed local value per relation/quantity, without a global score."""
    other=[]
    retained=[]
    unknown=[]
    for key in order:
        for name,x in values[job][key].items():
            comparable=[(m[key][name],j) for j,m in values.items() if m[key].get(name) is not None]
            if x is None or len(comparable)<len(values):
                unknown.append(dict(relation=key,metric=name,missing=[j for j,m in values.items()
                                                                  if m[key].get(name) is None]))
            if x is None or len(comparable)<2:continue
            y,j=min(comparable)
            if y==max(comparable)[0]:continue
            info=dict(relation=key,metric=name,here=x,refs=groups[key]["refs"])
            if x>y:
                other.append(dict(info,from_job=j,observed=y))
            else:
                retained.append(dict(info,from_job=job,also=[n for v,n in comparable if v==y and n!=job]))
    return dict(other=other,here=retained,unknown=unknown,
                scope="Lower observed local values under frozen conditions. Geometry is a proxy. No whole-board winner.")


def lineage(w,layout):
    """Nearest source per group along the actual layout lineage, including later tweaks."""
    found=[]
    seen=set()
    while layout:
        f,r=w.checked(layout)
        req=load(f/"request.json")
        payload=req["payload"]
        for item in payload.get("inheritance",[]):
            current=[k for k in item["relations"] if k not in seen]
            if current:
                found.append(dict(item,layout=layout,relations=current))
                seen.update(current)
        if not req["parent"]:break
        parent=w.checked(req["parent"])[1]["layout"]
        if parent>=layout:raise ValueError("Invalid branch lineage")
        layout=parent
    return found


def compare_donor(donor,child):
    return {k:dict(source=v,actual=child.get(k),
                   change="UNKNOWN" if v is None or child.get(k) is None else
                          "LOWER" if child[k]<v else "HIGHER" if child[k]>v else "EQUAL")
            for k,v in donor.items()}


def evidence(w,brief,report,pool):
    from . import review_circuit as circuit,review_explore as ex
    now=report["measurements"]
    job=now["job"]
    graph=brief["circuit"]
    groups=impact.catalogue(w.source,graph)
    order=[x["relation"] for x in report["impact"]]
    values={}
    for j in pool["eligible"]:
        m=now if j==job else circuit.measurements(w,j,graph)
        if m["board"]!=w.checked(j)[1]["board_sha256"]:
            raise ValueError("Local strength board mismatch")
        accounts=report["dc_paths"] if j==job else trade.paths(graph,m["rows"],brief["checks"])
        values[j]=metrics(groups,m,accounts)
    own=w.checked(job)[1]
    sources=lineage(w,own["layout"])
    for row in sources:
        j=row["from_job"]
        token=ex.snapshot(w,j)
        if j not in values or j>=row["layout"] or any(row[k]!=token[k] for k in ("board","seal")):
            raise ValueError("Donor route changed")
        row["measured"]={k:compare_donor(values[j][k],values[job][k]) for k in row["relations"]}
    result=strengths(groups,values,job,order)
    result["met_with_shorter_option"]=impact.audit_goals(brief["checks"],groups,values,job)
    return dict(strengths=result,inheritance=sources,local_proof=digest([pool["proof"],values,sources]))


def compact(data):
    result=data["strengths"]
    view={k:result[k][:5] for k in ("other","here","unknown")}
    view["met_with_shorter_option"]=result["met_with_shorter_option"][:5]
    view.update(scope=result["scope"],total={k:len(result[k]) for k in ("other","here","unknown")})
    return dict(strengths=view,inheritance=data["inheritance"],local_proof=data["local_proof"])
