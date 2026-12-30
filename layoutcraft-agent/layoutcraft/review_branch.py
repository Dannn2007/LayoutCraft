"""Strict continuation and factual cross-branch evidence. No placement proposals."""
from collections import Counter, defaultdict
import json
from .project import digest, sha, save
from . import review_repair as repair


def load(path):
    return json.loads(path.read_text())


def pin(w,old,job):
    f,r,d,p=old.state(job)
    if not r.get("partial_map") or r["status"] not in ("SEARCH_FAILED","TIMEOUT"):
        raise ValueError("Require a sealed partial route")
    info,_,_=old.repair_plan(job,0,[],None)
    if not info["previously_open"]:
        raise ValueError("No unfinished nets")
    w.manifest.update(repair_anchor=dict(job=job,layout=r["layout"],seal=sha(f/"seal.json"),
        partial_sha256=sha(f/"partial.json"),retained=info["retained"],remaining=r["remaining"],
        copper=digest(info["locked"]),contract=digest(d)))
    save(w.root/"run.json",w.manifest)


def rooted(w,job,*,layout=False):
    a=w.manifest.get("repair_anchor")
    if not a:return
    approved={a["job"]}
    if layout:approved.add(a["layout"])
    while job not in approved:
        if not job or job in w.manifest["inherited_jobs"]:
            raise ValueError("Start from the pinned copper job or one of its own new branches")
        folder,_=w.checked(job)
        q=load(folder/"request.json")
        kinds=("tune",) if w.manifest.get("tuning") else (("place","resume") if layout else ("resume",))
        if (q["kind"] not in kinds or
            not 0<q["parent"]<job):
            raise ValueError("Branch does not descend from this repair")
        job=q["parent"]
    f,_=w.checked(a["job"])
    if sha(f/"seal.json")!=a["seal"] or sha(f/("measured.json" if a.get("delivery") else "partial.json"))!=a["partial_sha256"]:
        raise ValueError("Pinned source changed")


def retrospective(w,job):
    """Compare failed searches under the same design. Keep swaps visible."""
    from .review_session import centers
    _,r,d,p=w.state(job)
    if not r.get("partial_map"):
        raise ValueError("Choose a partial route job")
    open_now=set(r["remaining"])
    rows=[]
    missed=Counter()
    blockers=defaultdict(Counter)
    for path in sorted(w.jobs.glob("*/seal.json"),reverse=True):
        i=int(path.parent.name)
        q=load(path.parent/"result.json")
        if not q.get("partial_map"):continue
        folder,q,old,oldp=w.state(i)
        if old!=d:continue
        gaps=set(q["remaining"])
        same=oldp["poses"]==p["poses"]
        rows.append(dict(job=i,same_positions=same,open_count=len(gaps),
            newly_open_vs_focus=sorted(gaps-open_now)[:10],closed_vs_focus=sorted(open_now-gaps)))
        if same:
            missed.update(gaps)
            for n,t in q.get("stalled",{}).items():
                if n in open_now:
                    blockers[n].update(t.get("hits",{}).keys())
        if len(rows)==16:break
    coords=centers(d,p["poses"])
    target={n:dict(pads=d["nets"][n],misses=missed[n],
        frontiers_reporting_obstacle=blockers[n].most_common(8),
        last_failure=r.get("stalled",{}).get(n,{}).get("reason")) for n in sorted(open_now)}
    same=[x for x in rows if x["same_positions"]]
    repeated=len(same)>=2 and any(missed[n]>=2 for n in open_now)
    reviews=[]
    for line in (w.root/"evidence"/"events.jsonl").read_text().splitlines():
        event=json.loads(line)
        if event["action"]=="review":
            submitted=event["record"]["kwargs"]
            if submitted.get("job")==job:
                reviews.append(submitted)
    origin=w.manifest.get("repair_anchor",{}).get("job")
    reference=w.state(origin)[3] if origin else p
    return dict(focus=job,supply_pad_distance_changes_from_anchor=supply_impact(d,reference,p),
                prior_self_reviews_unverified=reviews[-2:],origin=w.manifest.get("repair_anchor",{}).get("job"),same_pose_attempts=len(same),
        repeated=repeated,open_nets=target,branches=rows,centers_mm_ccw=coords,
        evidence_limit="Same contract, last 16 partial jobs. Open may include unattempted. Obstacle incidence is not causality.",
        review="Reconsider module placement and local geometry before another unchanged search. Choose the experiment yourself."
               if repeated else "Inspect changes and compare with the parent.",seconds_left=w.remaining())


def batch(w,job,experiments):
    from .review_session import centers
    rooted(w,job)
    _,r,d,p=w.state(job)
    if not 1<=len(experiments)<=6 or not (r.get("partial_map") or r["status"]=="PASS"):
        raise ValueError("Give 1..6 proposed alternatives from a copper job")
    original=centers(d,p["poses"])
    out=[]
    for ix,spec in enumerate(experiments):
        row=dict(index=ix)
        out.append(row)
        try:
            spec=dict(spec)
            prediction=spec.pop("forecast",None)
            if set(spec)!={"expectation","groups"} or not spec["expectation"].strip():
                raise ValueError("Each experiment needs expectation and groups")
            targets={}
            for group in spec["groups"]:
                if set(group)-{"refs","pivot","dx_mm","dy_mm","turn","tweaks"}:
                    raise ValueError("Unsupported group fields")
                next_targets=repair.transform(original,group["refs"],group["pivot"],group.get("dx_mm",0),
                    group.get("dy_mm",0),group.get("turn",0),group.get("tweaks",{}))
                if targets.keys() & next_targets.keys():
                    raise ValueError("A member cannot belong to two simultaneous transforms")
                targets.update(next_targets)
            if not targets or all(original[k]==v for k,v in targets.items()):
                raise ValueError("No movement")
            layout=w.place(dict(centers=targets),job,group=spec,**({"forecast":prediction} if prediction is not None else {}))
            row.update(layout=layout["job"],status=layout["status"],changed=layout["changed"],
                       initial_errors=layout["initial_errors"][:8],hard=layout["hard_errors"],
                       supply_pad_distance_changes=layout.get("supply_pad_distance_changes",[]),
                       entries=layout["blocked_entries"],crossings=layout["estimated_crossings"],
                       peak_load=layout["peak_load"])
            if layout["status"]=="READY":
                info,_,_=w.repair_plan(job,layout["job"],[],None)
                row.update(held=len(info["retained"]),release_reasons=info["reasons"],search=info["search"])
            else:
                row.update(fab=layout["fabrication"],access=layout["access"].get("errors",[]))
        except (ValueError,KeyError,TypeError,AttributeError) as ex:
            row.update(error=str(ex)[:260])
    return dict(source=job,alternatives=out,scope="Placement and invalidation only. Select a READY layout for resume.",
                seconds_left=w.remaining())


def plane_access(w,job,net,*,seconds=8):
    """Independent per-pad escape checks. No changes, reservations or chosen layout."""
    from time import monotonic
    from . import geometry, router
    from .review_permissions import apply_request
    f,r,d,p=w.state(job)
    if not r.get("partial_map") or net not in r["remaining"] or net not in d["c"]["planes"]:
        raise ValueError("Choose an unfinished inner-plane net on a partial job")
    d=apply_request(d,load(f/"request.json")["payload"].get("trial"),w.manifest.get("allow_project_trial",False))
    wire=load(f/"partial.json")
    pp=list(geometry.pads(d,p["poses"]))
    for q in pp:
        q["copper"]=router.pad_geometry(q,p["poses"][q["ref"]])
    step=router.routing_step(d,p,100000)
    live=router.Space(d,p,net,pp,wire["tracks"],wire["vias"],step)
    bare=router.Space(d,p,net,pp,[],[],step)
    end=monotonic()+max(0,min(seconds,w.remaining()))
    def check(space,q):
        space.hits.clear()
        if monotonic()>=end:
            return dict(status="UNTESTED")
        try:
            starts=space.terminals(q)
            path=router.search(space,starts,set(),min(end,monotonic()+.4),False,0,True)
            return dict(status="LOCAL_EXIT",steps=len(path)-1)
        except router.NoRoute as ex:
            return dict(status="FAILED",reason=str(ex),hits=space.hits.most_common(7))
        except TimeoutError:
            return dict(status="TIMEOUT")
    rows=[]
    for q in pp:
        if q["net"]!=net or q["plated"]:continue
        trial=check(live,q)
        item=dict(pin=q["ref"]+"."+q["pin"],xy_mm=[q["x"]/1e6,q["y"]/1e6],with_tracks=trial)
        if trial["status"]!="LOCAL_EXIT":
            item["without_tracks"]=check(bare,q)
        rows.append(item)
    return dict(job=job,net=net,physical_pads=sum(q["net"]==net for q in pp),
        drilled_pads=sum(q["net"]==net and bool(q["plated"]) for q in pp),
        independent_exit_counts=dict(Counter(t["with_tracks"]["status"] for t in rows)),pads=rows,
        scope="One at a time under actual via/keepout rules. Plated pads skipped. Excludes same-net sharing and mutual via competition. No board changes or proof of full routing.")


def supply_impact(d,before,after):
    """Nearest candidate capacitor by declared value at each supply pin, never a release rule."""
    from math import dist
    from . import geometry
    loops=d.get("power",{}).get("loops",[])
    if not loops or before["poses"]==after["poses"]:return []
    def distances(placement):
        xy=defaultdict(list)
        for t in geometry.pads(d,placement["poses"]):
            xy[t["ref"],t["pin"]].append((t["x"],t["y"]))
        out={}
        for row in loops:
            ref,pin=row["device"],row["pin"]
            for c,feed,ret in row["capacitors"]:
                value=d["items"][c]["value"].strip()
                k=(ref+"."+pin,row["net"],value)
                gap=min((dist(a,b) for a in xy[ref,pin] for b in xy[c,feed]),default=None)
                if gap is None:continue
                candidate=(round(gap/1e6,4),c)
                if k not in out or candidate<out[k]:out[k]=candidate
        return out
    old,new=distances(before),distances(after)
    return [dict(pin=pin,net=n,value=v,old_ref=a,old_mm=x,new_ref=b,new_mm=y,
                 delta_mm=round(y-x,4)) for pin,n,v in sorted(old.keys()&new.keys())
            for x,a in [old[pin,n,v]] for y,b in [new[pin,n,v]] if (x,a)!=(y,b)]


def feedback(w,layout,open_nets,stalled):
    """Trigger review on repeated attempted failures or failure swaps, never choose a layout."""
    gaps=set(open_nets)
    attempted=set(stalled)
    for f in sorted(w.jobs.glob("*/seal.json"),reverse=True):
        r=load(f.parent/"result.json")
        if r.get("layout")!=layout or not r.get("partial_map"):continue
        _,r=w.checked(int(f.parent.name))
        previous=set(r["remaining"])
        previous_attempts=set(r.get("stalled",{}))|{r.get("diagnostic",{}).get("net")}
        repeated=sorted(attempted&previous_attempts)
        if repeated or (gaps-previous and previous-gaps):
            return dict(previous=r["job"],repeated_attempted=repeated,
                        newly_open=sorted(gaps-previous),recovered=sorted(previous-gaps),
                        review="Review same-layout conflicts with retrospective. Propose a functional group and member tweaks with rearrange. Check the selected branch with resume and compare.")
    return None


def pin_delivery(w,old,job):
    # An explicit, separate review of the previous model's verified output only.
    # Never write into or re-open the previous selection.
    f,r,d,p=old.state(job)
    sel=old.root/"selection.json"
    row=load(sel)
    name=old.sch.with_suffix(".kicad_pcb").name
    if (r["status"]!="PASS" or r.get("trial") or row["job"]!=job or row["board"]!=name or
        row["status"]!="PASS" or row.get("trial") or row["layout"]!=r["layout"] or
        sha(old.root/"delivery"/name)!=r["board_sha256"] or row["board_sha256"]!=r["board_sha256"] or
        sha(f/r["variant"]/name)!=r["board_sha256"] or row["source_sha256"]!=sha(w.sch) or
        sha(old.root/"delivery"/old.sch.name)!=sha(w.sch)):
        raise ValueError("Require a sealed unmodified strict delivery")
    info,_,_=old.repair_plan(job,0,[],None)
    if info["search"] or info["previously_open"]:raise ValueError("Incomplete delivery")
    w.manifest.update(repair_anchor=dict(job=job,layout=r["layout"],seal=sha(f/"seal.json"),
        partial_sha256=sha(f/"measured.json"),retained=info["retained"],remaining=[],
        delivery=sha(sel),copper=digest(info["locked"]),contract=digest(d)))
