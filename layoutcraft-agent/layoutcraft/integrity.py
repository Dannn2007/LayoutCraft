"""Electrical vetoes on measured KiCad copper. Smaller area never offsets a failed check."""
from . import contacts
from math import isfinite

def read_ports(d,b):
    out={}
    failed=[]
    try:
        for ref,chain in contacts.identify(d):
            if ref in out:raise ValueError("Ambiguous connector "+ref)
            rows=contacts.measure(b,d,ref,chain)
            out[ref]={k:{f:v for f,v in x.items() if f!="sections"} for k,x in rows.items()}
    except (AssertionError,ValueError) as exc:
        failed.append(str(exc) or "unsupported contact geometry")
    return dict(orientations=out,unknown=failed)

def plug_losses(a,b):
    losses=[]
    if set(a)!=set(b):return ["contact_set"]
    for ref,sides in a.items():
        nxt=b[ref]
        if set(sides)!={"A","B"} or set(nxt)!=set(sides):
            losses.append(ref+":incomplete")
            continue
        for side,old in sides.items():
            new=nxt[side]
            for k in ("skew_mm","gap_mm","largest_connected_gap_mm","near_1mm_pct","covered_pct","unreached_returns"):
                x,y=old.get(k),new.get(k)
                if x is None or y is None or not isfinite(y) or (y<x if k.endswith("_pct") else y>x):
                    losses.append(ref+":"+side+":"+k)
            u,v=old.get("layer_changes",[]),new.get("layer_changes",[])
            if len(u)!=2 or len(v)!=2 or any(x<y for x,y in zip(u,v)):
                losses.append(ref+":"+side+":layer_changes")
    return losses

def extend(d,b,m):
    """Find clipped bypass paths without switching capacitor assignments for known pins."""
    from .power_metrics import Metal,Network,rect
    from .project import MM
    result=[dict(x,window_mm=6) for x in m["power_copper"]["loops"]]
    rows=d["power"]["loops"]
    if len(result)==len(rows):return result
    measured={t["pin"] for t in result}
    used={t["cap"] for t in result}
    metal=Metal(b,d["net_aliases"])
    for row in rows:
        r,k=row["device"],row["pin"]
        key=r+"."+k
        caps=[(ref,i,j) for ref,i,j in row["capacitors"] if ref not in used]
        if key in measured or not caps:continue
        ends=[(r,k)]+[(r,t) for t in row['returns']]+[(ref,i) for ref,a,c in caps for i in (a,c)]
        pts=[pt for ref,i in ends for pt in metal.pins_at(ref,i)]
        if not pts:continue
        window=rect(pts,18*MM)
        if (window[2]-window[0])*(window[3]-window[1])*len(metal.faces)>30000*MM*MM:continue
        rail=Network(metal,row["net"],window)
        ground=Network(metal,row["ground"],window)
        a=rail.distances([(r,k)])
        h=ground.distances([(r,i) for i in row["returns"]])
        choices=[]
        for ref,i,j in caps:
            x,y=rail.to(a,ref,i),ground.to(h,ref,j)
            if isfinite(x+y):choices.append((x+y,ref,x,y))
        if choices:
            total,ref,x,y=min(choices)
            result.append(dict(pin=key,net=row["net"],return_net=row["ground"],cap=ref,
                forward_mm=round(x,4),return_mm=round(y,4),projected_mm=round(total,4),window_mm=18))
            used.add(ref)
    return result

def annotate(d,b,m):
    pins=m["pin_evidence"]
    info=pins if "orientations" in pins else read_ports(d,b)
    pins["orientations"]=info["orientations"]
    loops=extend(d,b,m)
    remaining=sorted({r["device"]+"."+r["pin"] for r in d["power"]["loops"]}-{t["pin"] for t in loops})
    m["integrity"]=dict(version=24,unresolved=remaining,loops=loops,contact_errors=info["unknown"],
        rails=sorted(set(d["power"]["supply"]+d["power"]["phase"])))
    if d.get("joint_search_version")==27:
        m["production"]=dict(layer_area_mm2=round(len(m["layers"])*m["area_mm2"],4),
            drills=m["total"]["vias"]+sum(1 for part in d["items"].values() for t in part["pads"] if t["plated"]),
            via_count=m["total"]["vias"],quote=None,physical="UNVERIFIED")
    if "quality_limits" in d:
        from .quality import review
        m["eligibility"]=review(m,d["quality_limits"])
    return m

def losses(a,b):
    """Additional non-compensating vetoes. Both callers retain pre-existing whole-board checks."""
    if "integrity" not in a:return []
    left,right=a["integrity"],b.get("integrity")
    if not right or left["version"]!=right.get("version"):return ["integrity:missing"]
    before=a["pin_evidence"]
    after=b.get("pin_evidence",{})
    if "orientations" not in after or left["contact_errors"] or right["contact_errors"]:return ["orientations:unmeasured"]
    out=plug_losses(before["orientations"],after["orientations"])
    def guard(label,old,new,fields):
        for field in fields:
            x,y=old.get(field),new.get(field)
            if x is not None and (y is None or not isfinite(y) or (y<x if field in ("min_mm","covered_pct") else y>x)):
                out.append(label+":"+field)
    if left["rails"]!=right.get("rails"):out.append("rails:changed")
    for n in left["rails"]:
        guard("rail:"+n,a["by_net"].get(n,{}),b["by_net"].get(n,{}),("min_mm","squares","below_035_mm"))
    loops={t["pin"]:t for t in right["loops"]}
    for row in left["loops"]:
        k=row["pin"]
        cand=loops.get(k)
        if not cand or (row["net"],row["return_net"])!=(cand["net"],cand["return_net"]):
            out.append("decoupling:"+k+":missing")
        else:guard("decoupling:"+k,row,cand,("forward_mm","return_mm","projected_mm"))
    pa,pb=a.get("pdn"),b.get("pdn")
    if not pa or not pb or pa.get("reference")!=pb.get("reference"):out.append("reference:unmeasured")
    else:
        for key,row in pa["paths"].items():
            guard("return:"+key,row,pb["paths"].get(key,{}),("gap_mm","longest_segment_gap_mm","covered_pct"))
        if pa.get("reference_method")!=pb.get("reference_method"):out.append("reference:method")
        for key in ("signals","functional"):
            guard(key,pa[key],pb.get(key,{}),("gap_mm","longest_segment_gap_mm","covered_pct"))
        for key,row in pa["critical"].items():
            guard(key,row,pb.get("critical",{}).get(key,{}),("connected_gap_mm","gap_mm","longest_segment_gap_mm","covered_pct"))
        feeds={(r["net"],r["port"],r["sink"]):r for r in pb["feeds"]}
        for row in pa["feeds"]:
            key=row["net"],row["port"],row["sink"]
            guard("feed:"+"/".join(key),row,feeds.get(key,{}),("squares",))
    if "production" in a:
        # No increase in layer-area or drill operations can buy acceptance.
        guard("fabrication",a["production"],b.get("production",{}),("layer_area_mm2","drills","via_count"))
    return sorted(set(out))

def priority(m):
    x=m["integrity"]
    pd=m.get("pdn") or {}
    pairs=[s["skew_mm"] for port in m["pin_evidence"]["orientations"].values() for s in port.values()]
    return (len(x["contact_errors"]),len(x["unresolved"]),max(pairs,default=0),sum(pairs),
        round(sum(t['projected_mm'] for t in x["loops"]),4),
        sum(t["mm"] if t["mm"] is not None else float("inf") for t in m["pin_evidence"]["forward_only"].values()),pd.get("functional",{}).get("gap_mm",0),
        sum(t["squares"] or 0 for t in pd.get("feeds",[])),pd.get("signals",{}).get("gap_mm",0),
        sum(m["by_net"].get(n,{}).get("squares",0) for n in x["rails"]),m.get("production",{}).get("layer_area_mm2",0),m["total"]["vias"],m["total"]["mm"])

def challenge(a,b):
    from .parity import regressions
    from .coupled import guard as global_guard
    if "integrity" not in b:return ["integrity:missing"]
    if not a.get("pdn") or not b.get("pdn"):return ["reference:unmeasured"]
    if not b.get("pin_evidence"):return ["pin_evidence:missing"]
    return sorted(set(losses(a,b)+regressions(a,b)+global_guard(a,b)))

def choose(trials):
    """Retain the hydrated native control. All changes must beat the current incumbent."""
    valid=[r for r in trials if r["status"]=="PASS"]
    if not valid:return None
    by_id={v["id"]:v for v in valid}
    if len(by_id)!=len(valid):raise ValueError("Duplicate copper candidate")
    ready=[r for r in valid if r["metrics"].get("eligibility",{}).get("eligible",True)]
    pool=ready or valid
    best=next((r for r in pool if r["id"]=="traces"),pool[0])
    # Compare each design only to an already measured, passing control.
    for r in [best]+[v for v in valid if v is not best]:
        r['electrical_reference']=best['id']
        bad=[] if r is best else challenge(best["metrics"],r["metrics"])
        if r is not best and ready:
            bad=sorted(set(bad+r["metrics"].get("eligibility",{}).get("blocks",[])))
        r['electrical_veto']=bad
        r['pareto']=False
        if not bad and priority(r['metrics'])<priority(best['metrics']):best=r
    best['pareto']=True
    return best

