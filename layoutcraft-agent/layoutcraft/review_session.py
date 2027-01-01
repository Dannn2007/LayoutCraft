"""A schematic-only review workspace. The caller owns every layout and release decision."""
from collections import Counter
from copy import deepcopy
import json
from math import ceil, floor, dist
from pathlib import Path
import shutil
import time
from types import SimpleNamespace

from . import (fabrication, freerouting, geometry, mating, objectives, pdn, power,
               protection, router, rulebook, topology, verify, views)
from .project import CLI, MM, bridge, canonical, contract, digest, execute, import_design, nm, save, sha
from .review_permissions import apply_request, classify
from . import review_repair as repair
from . import review_branch as branch_tools
from . import review_copper
from .dependencies import sheets, stage


def load(path):
    return json.loads(path.read_text())


def diagnostic(failure):
    """Return observations, including counterexamples, without selecting a remedy."""
    p = failure.get("progress", failure)
    net = failure.get("net") or p.get("target")
    repairs = [r for r in p.get("local_repairs", []) if r.get("target") == net]
    trials, chain, blockers, protected = [], [], {}, set()
    for r in repairs:
        blockers.update(r.get("blockers", {}))
        protected.update(r.get("protected", []))
        trials.extend(r.get("trials", []))
        chain.extend(r.get("chain", []))
    retries = p.get("restarts", [])
    return dict(net=net, reason=failure.get("reason"), partial_count=p.get("completed", 0),
                search_hits=blockers, protected=sorted(protected), conflict_chain=chain[:8],
                trials=trials[:10], failed_searches=dict(Counter(q.get("net") or "unknown" for q in retries)),
                retry_count=len(retries), attempted=len(trials), chain_size=len(chain),
                scope="One search frontier, not a cause. Partial copper is unverified. Counts are not proof of infeasibility.")


def centers(d, poses):
    def center(r, pose):
        l,t,u,v = geometry.transform(d["items"][r]["bbox"], pose)
        return [(l+u)/2/MM, (t+v)/2/MM, pose[2]]
    return {r:center(r, pose) for r,pose in poses.items()}


def legalize(d, requested, movable, allowance):
    """Only correct geometric overlaps within explicit per-axis bounds. Never rotate or choose relations."""
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    refs = sorted(requested)
    if set(refs) != set(d["items"]):
        raise ValueError("Missing/extra refs "+str(set(refs)^set(d["items"])))
    if not 0 <= allowance <= 10:
        raise ValueError("Invalid movement allowance")
    size, c = d["c"]["size"], d["c"]
    poses = {}
    for r, (x,y,a) in requested.items():
        if a not in (0,90,180,270):
            raise ValueError("Use 0/90/180/270 degrees")
        l,t,u,v = geometry.transform(d["items"][r]["bbox"], [0,0,int(a)])
        poses[r] = [round(nm(x)-(l+u)/2), round(nm(y)-(t+v)/2), int(a)]
    errors = geometry.errors(d,dict(poses=poses,size=size))
    if not errors or not allowance:
        return poses, errors
    step = 50000
    bounds, cost, rows = [], [], []
    def var(lo,hi,w=0):
        if lo>hi:
            raise ValueError("Insufficient movement allowance for board or edge constraints: "+str(errors))
        bounds.append([lo,hi])
        cost.append(w)
        return len(cost)-1
    m = floor(nm(allowance)/step)
    maximum = var(0,m,10)
    xy, boxes = {}, {}
    for r in refs:
        box = boxes[r] = geometry.transform(d["items"][r]["bbox"],poses[r])
        lim = m if r in movable else 0
        face = d["c"]["sides"].get(r)
        axis = mating.axis(d["items"][r])
        if axis:
            face = mating.SIDES[geometry.rotate(*axis,poses[r][2])]
        for k in range(2):
            lo = max(-lim,ceil((c["edge"]-box[k])/step))
            hi = min(lim,floor((size[k]-c["edge"]-box[k+2])/step))
            if face == ("left","top")[k]:
                hi = min(hi,floor((c["edge"]+MM-box[k])/step))
            if face == ("right","bottom")[k]:
                lo = max(lo,ceil((size[k]-c["edge"]-MM-box[k+2])/step))
            j = xy[r,k] = var(lo,hi)
            a = var(0,lim,1)
            rows.extend([({j:1,a:-1},0),({j:-1,a:-1},0),({a:1,maximum:-1},0)])
    for i,r in enumerate(refs):
        for s in refs[:i]:
            ways = []
            for a,b in [(r,s),(s,r)]:
                for k in range(2):
                    x,y = xy[a,k],xy[b,k]
                    bound = floor((boxes[b][k]-boxes[a][k+2]-c["gap"])/step)
                    ways.append((x,y,bound,bounds[x][1]-bounds[y][0]))
            if any(top<=v for x,y,v,top in ways):
                continue
            flags = {}
            for x,y,v,top in ways:
                if bounds[x][0]-bounds[y][1] > v:
                    continue
                flag = var(0,1)
                flags[flag] = -1
                rows.append(({x:1,y:-1,flag:top-v},top))
            if not flags:
                return poses, errors
            rows.append((flags,-1))
    A = np.zeros((len(rows),len(cost)))
    for k,(row,_) in enumerate(rows):
        for i,value in row.items():
            A[k,i] = value
    result = milp(cost, integrality=1, bounds=Bounds(*zip(*bounds)),
                  constraints=LinearConstraint(A,-np.inf,[b for _,b in rows]),options={"time_limit":2})
    if result.success:
        for (ref,k),i in xy.items():
            poses[ref][k] += step*round(result.x[i])
    return poses, errors


def prepare(source, spec, inherited=None):
    d = deepcopy(source)
    raw = dict(size_mm=spec["size_mm"],layers=spec["layers"],plane_nets=spec["planes"],
               width_mm=spec.get("width_mm",0.2),clearance_mm=spec.get("clearance_mm",0.2),
               edge_mm=0.5,gap_mm=0.35,edge_side=spec.get("edge_side",{}),
               net_widths_mm=spec.get("widths",{}),critical_nets=spec.get("priority",[]))
    if raw["layers"] not in [2,4] or len(raw["plane_nets"]) != raw["layers"]-2:
        raise ValueError("Specify either 2 layers and [] or 4 layers and two inner plane nets")
    duplicate = raw["layers"]==4 and len(set(raw["plane_nets"]))==1
    if duplicate:
        raw["plane_nets"] = raw["plane_nets"][:1]
    c = d["c"] = contract(raw,d["items"],d["nets"])
    if duplicate:
        c["planes"] = list(spec["planes"])
    c["via_nm"] = [nm(spec.get("via_mm",.60)),300000]
    if not 500000 <= c["via_nm"][0] <= 1200000:
        raise ValueError("Via diameter outside tool domain")
    d.update(context={},router={"name":"native"},access_version=23,integrity_version=24,
             placement_version=25,joint_search_version=27,exploration_version=26,regional=True,
             wave_version=16,fabrication_version=17,electrical_version=19,joint_version=19,
             pdn_version=1,reference_overlay=True,protected_version=1,return_pin_policy="ground-function-v1",
             topology=True,decision_policy=topology.POLICY,review_evidence=True)
    d["joint"] = objectives.identify(d)
    if duplicate and c["planes"][0] not in d["joint"]["groups"]["ground"]:
        raise ValueError("Repeated plane requires recognized ground")
    d["power"] = power.identify(d)
    freerouting.infer_fanout(d,SimpleNamespace(router="native",freerouting_net=[]),{},{})
    d["paths"],d["tests"] = pdn.paths(d,{"intents":[]}),[]
    d["fanout_order"] = fabrication.escapes(d)
    d["route_first"] = list(dict.fromkeys(c["critical"]+d["fanout_order"]["sequence"]+objectives.priority(d)))
    rulebook.attach(d,{})
    if "protect" in spec or inherited:
        review_copper.protect(d,spec.get("protect",{}),inherited)
    return d


def diff(a,b):
    return {k:[a.get(k),b.get(k)] for k in sorted(set(a)|set(b)) if a.get(k)!=b.get(k)}


def net_summary(wire):
    rows = {}
    for n,z,a,b,w in wire["tracks"]:
        row = rows.setdefault(n, [0.,0.,0,None])
        row[z] += dist(a,b)/MM
        row[3] = min(row[3] or w/MM,w/MM)
    for n,pt in wire["vias"]:
        rows.setdefault(n,[0.,0.,0,None])[2] += 1
    return {n:[round(a,4),round(b,4),vias,width] for n,(a,b,vias,width) in rows.items()}


def write_board(folder,sch,d,p,wire):
    folder.mkdir()
    source = folder/sch.name
    shutil.copyfile(sch,source)
    stage(sch,source,d)
    pcb = source.with_suffix(".kicad_pcb")
    c = d["c"]
    save(folder/"snapshot.json",dict(candidate=p,copper=wire))
    bridge("create",items=d["items"],file=str(pcb),nets=d["nets"],net_aliases=d["net_aliases"],
           via_nm=c["via_nm"],fixed={},libroot=d["libroot"],size=p["size"],poses=p["poses"],
           **{k:c[k] for k in ("layers","planes","edge","clearance","keepouts")},**wire)
    execute([CLI,"pcb","drc","--refill-zones","--save-board","--format","json","-o",str(folder/"fill.json"),str(pcb)])
    return verify.verify(source,pcb,d,p,wire,folder)


def index_source(d):
    def mm(values):
        return [round(t/MM,6) for t in values]
    parts,lib = {},{}
    for r,it in d["items"].items():
        parts[r]=[it["value"],it["fp"],it["pins"],it["functions"]]
        if it["fp"] in lib:
            continue
        l,t,u,v=it["bbox"]
        lib[it["fp"]]=dict(width_height=mm([u-l,v-t]),mouth=mating.axis(it),
            pads=[[q["pin"],*mm([q["x"]-(l+u)/2,q["y"]-(t+v)/2,
                      q["bbox"][2]-q["bbox"][0],q["bbox"][3]-q["bbox"][1]]),q["through"]] for q in it["pads"]])
        if mating.is_terminal(it):
            vector,basis=mating.profile(it)
            lib[it["fp"]]["wire_entry"]=dict(
                status="PROFILED" if vector else "UNVERIFIED",basis=basis,
                rule="Rotate mouth with part. Clear full envelope width to facing edge, gap 0.50..1.50 mm."
                     if vector else "Check actual part before release. Candidate only.")
    return dict(source=d["source_hash"],parts_value_footprint_pinNet_pinFunction=parts,
        footprint_mm=lib,pad_format="pin, dx, dy, width, height, through relative to bbox center at 0 degrees; mouth is lateral facing vector or unknown",
        axes="top left origin, +X right, +Y down, 90 deg maps (x,y) to (y,-x)",routable_nets=sum(len(v)>1 for v in d["nets"].values()))


class Workspace:
    """Append-only checkpoints. Changing the active job never changes a previous file."""
    @classmethod
    def create(cls, root, schematic, budget=1800):
        root=Path(root).resolve()
        root.mkdir(parents=True, exist_ok=False)
        for child in ("input","evidence","jobs"):
            (root/child).mkdir()
        sch=root/"input"/schematic.name
        shutil.copyfile(schematic,sch)
        stage(schematic,sch,{"sheets":sheets(schematic)})
        source=import_design(sch,{},root/"evidence")
        save(root/"evidence"/"source.json",source)
        save(root/"run.json",dict(sch=sch.name,source=sha(sch),source_data=digest(source),budget=budget,
                                   created=time.time(),tool_version=2,contact_feedback=1))
        return cls(root)

    def __init__(self,root):
        self.root=Path(root).resolve()
        self.manifest=load(self.root/"run.json")
        self.sch=self.root/"input"/self.manifest["sch"]
        self.source=load(self.root/"evidence"/"source.json")
        if sha(self.sch)!=self.manifest["source"] or digest(self.source)!=self.manifest["source_data"]:
            raise ValueError("Changed input")
        if self.source.get("sheets") and sheets(self.sch)!=self.source["sheets"]:
            raise ValueError("Changed schematic dependency")
        self.jobs=self.root/"jobs"

    def remaining(self):
        start=self.root/"start.json"
        return self.manifest["budget"]-int(time.time()-load(start)["time"]) if start.exists() else self.manifest["budget"]

    def event(self,action,data):
        with (self.root/"evidence"/"events.jsonl").open("a") as f:
            f.write(canonical(dict(when=time.time(),action=action,record=data))+"\n")

    def folder(self,i):
        if type(i)!=int or i<=0:
            raise ValueError("Use a positive job id from this run")
        return self.jobs/f"{i:04d}"

    def new(self,kind,parent,request,*,forecast=None):
        if self.manifest.get("tuning") and kind!="tune":raise ValueError("Only local native tuning is authorized")
        if self.remaining()<=0:
            raise ValueError("Budget ended, review or deliver existing jobs")
        if (self.root/"selection.json").exists():
            raise ValueError("Selection sealed")
        i=max([int(q.name) for q in self.jobs.iterdir()]+[0])+1
        f=self.folder(i)
        meta=dict(job=i,kind=kind,parent=parent,payload=request)
        if self.manifest.get("phase6"):
            from . import review_circuit
            meta["forecast"]=review_circuit.forecast(self,kind,parent,forecast)
            from . import review_change
            if review_change.enabled(self):
                review_change.guard(self,kind,parent,request)
        f.mkdir()
        save(f/"request.json",meta)
        if "forecast" in meta:
            self.event("forecast_sealed",dict(job=i,request=digest(meta)))
        return i,f

    def commit(self,f,result):
        result.update(job=int(f.name),seconds_left=self.remaining())
        from . import review_change
        if review_change.enabled(self) and result.get("status")=="PASS":
            original=review_change.duplicate(self,f,result)
            if original:
                result.update(duplicate_of=original,rework="NO_CHANGE",next_action="Use the original job for review, selection or a different branch.")
        save(f/"result.json",result)
        hashes={str(p.relative_to(f)):sha(p) for p in sorted(f.rglob("*")) if p.is_file() and
                p.suffix in {".json",".kicad_sch",".kicad_pcb",".kicad_pro",".kicad_dru"}}
        save(f/"seal.json",hashes)
        self.event("sealed",dict(job=int(f.name),seal=digest(hashes)))
        return result

    def checked(self,i):
        f=self.folder(i)
        h=load(f/"seal.json")
        if any(sha(f/q)!=v for q,v in h.items()):
            raise ValueError("Checkpoint changed")
        records=map(json.loads,(self.root/"evidence"/"events.jsonl").read_text().splitlines())
        prospective=not self.manifest.get("phase6")
        for row in records:
            if row["action"]=="forecast_sealed" and row["record"].get("job")==i:
                prospective=row["record"]["request"]==digest(load(f/"request.json"))
            if row["action"]=="sealed" and row["record"]==dict(job=i,seal=digest(h)):
                if not prospective:
                    raise ValueError("Missing or altered pre-action forecast")
                break
        else:
            raise ValueError("Unregistered checkpoint")
        return f,load(f/"result.json")

    def state(self,i):
        f,r=self.checked(i)
        base,_=self.checked(r["layout"])
        d,p=load(base/"design.json"),load(base/"candidate.json")
        if d["source_hash"]!=sha(self.sch):
            raise ValueError("Changed schematic")
        return f,r,d,p

    def move_group(self,base,refs,pivot,expectation,dx_mm=0,dy_mm=0,turn=0,tweaks=None,*,forecast=None):
        _,_,d,p=self.state(base)
        if not expectation.strip():
            raise ValueError("Give the engineering prediction")
        targets=repair.transform(centers(d,p["poses"]),refs,pivot,dx_mm,dy_mm,turn,tweaks or {})
        meta=dict(refs=refs,pivot=pivot,dx_mm=dx_mm,dy_mm=dy_mm,turn=turn,
                  tweaks=tweaks or {},expectation=expectation)
        return self.place(dict(centers=targets),base,group=meta,forecast=forecast)

    def place(self,proposal,base=0,adjust_mm=0,*,group=None,forecast=None,inheritance=None):
        branch_tools.rooted(self,base,layout=True)
        if self.manifest.get("repair_anchor") and set(proposal)-{"centers"}:
            raise ValueError("Pinned repair uses pose edits only, design contract unchanged")
        spec,old={},{}
        if base:
            f,r,d,p=self.state(base)
            base_placement=p
            spec=load(self.folder(r["layout"])/"spec.json")
            old=centers(d,p["poses"])
        if set(proposal)-{"centers","size_mm","layers","planes","widths","priority","edge_side","via_mm","width_mm","clearance_mm","intent","protect"}:
            raise ValueError("Unexpected proposal fields")
        requested=old|proposal.get("centers",{})
        spec.update(proposal)
        spec["centers"]=requested
        # A position-only branch must inherit its parent's exact copper policy.
        legacy = bool(base) and "reference_overlay" not in d
        d=prepare(self.source,spec,d.get("protect") if base else None)
        if "protect" in d:spec["protect"]=d["protect"]
        if legacy:
            d.pop("reference_overlay")
        poses,errors=legalize(d,requested,set(proposal.get("centers",{})),adjust_mm)
        i,f=self.new("place",base,dict(proposal=proposal,adjust_mm=adjust_mm,**({"group":group} if group else {}),
                                     **({"inheritance":inheritance} if inheritance else {})),forecast=forecast)
        p=dict(id=str(i),size=d["c"]["size"],poses=poses,search={"style":2,"turn":0,"method":"pin_banks"},affinities=[])
        p.update(geometry.evaluate(d,p,[]))
        p.update(topology=topology.plan_layers(d,p),mechanical=protection.mechanical(d,p))
        report=geometry.check_before_route(d,p,i)
        fab=fabrication.inspect(d,self.sch,{})
        # Check declared parameters even when the older default-process estimator is active.
        if fab["inputs"]["via_nm"]!=d["c"]["via_nm"] or fab["inputs"]["clearance"]!=d["c"]["clearance"] or fab["inputs"]["trace"]!=min([d["c"]["width"],*d["c"]["widths"].values()]):
            fab=fabrication.inspect({k:v for k,v in d.items() if k!="auto_fanout"},self.sch,{})
        for k,v in [("design",d),("candidate",p),("spec",spec),("pre-route",report),("fabrication",fab)]:
            save(f/(k+".json"),v)
        actual=centers(d,poses)
        access_probe=repair.pad_probe(d,p) if report["verdict"]=="pass" and fab["verdict"]=="PASS" else None
        if access_probe is not None:
            save(f/"pad-entry.json",access_probe)
        return self.commit(f,dict(layout=i,parent=base,status="READY" if report["verdict"]=="pass" and fab["verdict"]=="PASS" else "BLOCKED",
            supply_pad_distance_changes=branch_tools.supply_impact(d,base_placement,p) if base else [],
            blocked_entries=(access_probe or {}).get("rows",[])[:12],
            centers=actual if not base else None,changed=diff(old,actual) if base else {},
            legalization=diff(requested,actual),initial_errors=errors,hard_errors=report["hard_errors"],
            fabrication=fab["issues"],access=report["mating"],violations=report["violations"],
            estimated_crossings=p["topology"]["crossings"],peak_load=p["metrics"]["peak_load"],
            reference_overlay=pdn.reference(d,for_pour=True),
            estimates_only=True,board=[spec["size_mm"],spec["layers"],spec["planes"]],
            **({"protect":d["protect"]} if "protect" in d else {})))

    def repair_plan(self,job,layout,release,trial):
        src,r,original,old=self.state(job)
        layout=layout or r["layout"]
        branch_tools.rooted(self,job)
        branch_tools.rooted(self,layout,layout=True)
        _,target,strict,p=self.state(layout)
        if strict!=original and "protect" in strict:
            # Permit a stricter descendant without forcing a complete reroute.
            original=deepcopy(original)
            review_copper.protect(original,strict["protect"],original.get("protect"))
        if target["status"]!="READY" or target["layout"]!=layout or strict!=original:
            raise ValueError("Need a READY layout under the same design contract. Use route for contract changes")
        allowed=self.manifest.get("allow_project_trial",False)
        prev=load(src/"request.json")["payload"].get("trial")
        d=apply_request(strict,trial,allowed)
        if bool(prev)!=bool(trial) or d!=apply_request(strict,prev,allowed):
            raise ValueError("Resume requires unchanged explicit permissions")
        if r.get("partial_map"):
            log=load(src/"failure.json")["progress"]
            wire=load(src/"partial.json")
            completed=log["order"]
            if wire!=log["partial_copper"] or len(completed)!=log["completed"]:
                raise ValueError("Stale partial geometry")
        elif r["status"] in ("PASS","CONDITIONAL"):
            wire=load(src/r["variant"]/"snapshot.json")["copper"]
            if repair.signatures(wire)!=repair.signatures(load(src/"measured.json")):
                raise ValueError("Board readback differs from checkpoint")
            completed=wire["routing"]["order"]
        else:
            raise ValueError("Select a route with partial_map or verified copper")
        info,seed,intent=repair.plan(d,old,p,job,wire,completed,release)
        if set(info["previously_open"])!=set(r.get("remaining",[])):
            raise ValueError("Incomplete checkpoint")
        info.update(layout=layout)
        return info,seed,intent

    def resume(self,job,expectation,release=None,layout=0,promote=None,seconds=90,attempt=0,trial=None,preview=False,negotiate=False,reuse_planes=None,*,forecast=None,copper=None):
        if not expectation.strip():
            raise ValueError("Give the engineering prediction")
        branch=self.repair_plan(job,layout,release or [],trial)
        info=branch[0]
        if copper is not None and (reuse_planes or preview):
            raise ValueError("Preview or reuse planes separately from a copper experiment")
        reuse=None
        if reuse_planes:
            from .review_planes import source_for
            reuse=source_for(self,job,info,reuse_planes,trial)
        if preview:
            return dict(preview=True,**({"reuse_sources":{k:v["job"] for k,v in reuse["by_net"].items()}} if reuse else {}),**{k:v for k,v in info.items() if k!="locked"})
        if not info["search"] and copper is None:
            raise ValueError("No open nets. Specify release or a changed layout")
        if set(promote or [])-set(info["search"]):
            raise ValueError("Promote only nets in the preview search set")
        return self.route(info["layout"],expectation,promote,seconds,attempt=attempt,trial=trial,
                          branch=branch,release=release or [],negotiate=negotiate,reuse=reuse,forecast=forecast,copper=copper)

    def route(self,layout,expectation,promote=None,seconds=90,launch=-1,order=0,share=True,attempt=0,trial=None,
              *,branch=None,release=None,negotiate=False,reuse=None,forecast=None,copper=None):
        if self.manifest.get("repair_anchor") and not branch:
            raise ValueError("Use resume from the pinned job or a descendant")
        f,r,d,p=self.state(layout)
        if r["status"]!="READY" or r["layout"]!=layout:
            raise ValueError("Use a READY layout id, or resume(job=...) for existing copper")
        mating.require_terminals(d,p)  # Includes resume and previously sealed READY layouts.
        if not (launch in range(-1,11) and order in range(4) and attempt in range(3) and 5<=seconds<=200):
            raise ValueError("Invalid routing parameters")
        if set(promote or [])-set(d["nets"]):
            raise ValueError("Unknown promoted nets")
        if not expectation.strip():
            raise ValueError("Give the engineering prediction")
        authorized=self.manifest.get("allow_project_trial",False)
        strict=d
        d=apply_request(strict,trial,authorized)
        params=dict(expectation=expectation,promote=promote,seconds=seconds,attempt=attempt,trial=trial)
        if copper is not None:params["copper"]=copper
        extra={}
        if branch:
            info,seed,intent=branch
            if reuse:params["reuse_planes"]=reuse["nets"]
            i,g=self.new("resume",info["source"],dict(**params,layout=layout,release=release,negotiate=negotiate),forecast=forecast)
            save(g/"repair.json",info)
            if reuse:save(g/"reuse-sources.json",{k:[v["job"],v["source"]] for k,v in reuse["by_net"].items()})
        else:
            i,g=self.new("route",layout,dict(**params,launch=launch,order=order,share=share),forecast=forecast)
        if not share:
            p["search"]["method"]="standard"
        if launch>=0:
            d.update(launch_mode=launch,access_order=order)
        report=geometry.check_before_route(d,p,layout)
        save(g/"pre-route.json",report)
        start=time.monotonic()
        deadline=start+min(seconds,self.remaining())
        if copper is not None:
            parent={"tracks":[],"vias":[]}
            if branch:
                src,old=self.checked(info["source"])
                parent=load(src/("partial.json" if old.get("partial_map") else "measured.json"))
            try:
                seed,joint=review_copper.plan(d,p,report,layout,seed if branch else {},parent,copper,deadline,promote or [])
            except (ValueError,TimeoutError) as exc:
                return self.commit(g,dict(layout=layout,status="TIMEOUT" if isinstance(exc,TimeoutError) else "BLOCKED",
                                          copper_error=str(exc),seconds=round(time.monotonic()-start,2)))
            save(g/"joint.json",joint)
            extra["joint"]={k:v for k,v in joint.items() if k!="signatures"}
            if seed is None:
                return self.commit(g,dict(layout=layout,status="BLOCKED",seconds=round(time.monotonic()-start,2),**extra))
            if branch:
                changed={n for n,h in joint["signatures"].items() if info["locked"].get(n)!=h}
                for n in sorted(changed):
                    info["locked"].pop(n,None)
                    info["reasons"].setdefault(n,[]).append("local copper proposal")
                info["retained"]=sorted(set(info["retained"])-changed)
                info["search"]=sorted(set(info["search"])-set(joint["selected"]))
                save(g/"repair.json",info)
        try:
            if branch or copper is not None:
                raw=router._route(d,p,report,layout,attempt,deadline,step=router.routing_step(d,p,100000),
                                  priority=promote or [],resume=seed,negotiate=negotiate,**({"reuse":reuse} if reuse else {}))
            else:
                step=100000 if launch<0 else router.routing_step(d,p,100000)
                raw=router.route(d,p,report,layout,attempt,deadline,step=step,priority=promote or [])
            if branch:
                original=raw
                locked=info["locked"] if copper is None else {**info["locked"],**joint["signatures"]}
                raw,receipt=repair.canonical_copper(original,locked)
                if receipt:
                    save(g/"before-canonical.json",original)
                    save(g/"canonical.json",receipt)
                    extra["canonical"]=receipt
                repair.refill(d,p,raw,intent)
                repair.check(info,raw)
        except (router.NoRoute,TimeoutError) as ex:
            log=getattr(ex,"progress",{})
            failure=dict(net=getattr(ex,"net",None),reason=str(ex),progress=log)
            save(g/"failure.json",failure)
            diag=diagnostic(failure)
            from . import review_change
            if review_change.enabled(self) and not isinstance(ex,TimeoutError):
                review_change.failures(self,diag,ex)
            net=diag["net"]
            completed=set(log.get("order",[]))
            remaining=[n for n,v in d["nets"].items() if len(v)>1 and n not in completed]
            available="partial_copper" in log
            if branch and available:
                if intent:
                    log["partial_copper"]["resume_power"]=intent
                save(g/"failure.json",failure)
                extra.update(continuity=repair.check(info,log["partial_copper"]),stalled=log.get("stalled",{}))
            if available:
                save(g/"partial.json",log["partial_copper"])
                if net in d["nets"]:
                    access_probe=repair.pad_probe(d,p,log["partial_copper"],net)
                    save(g/"pad-entry.json",access_probe)
                    extra["entry_check"]=[q for q in access_probe["rows"]
                        if not q.get("with_traces",{}).get("straight_exits")][:8]
                if branch:
                    before=set(info["previously_open"])
                    extra.update(search_gained=sorted(before-set(remaining)),search_lost=sorted(set(remaining)-before))
                    if set(remaining) & before:
                        extra["review_prompt"]="Repeated open nets. Check retrospective and geometry before repeating. Compare gains AND losses."
                if self.manifest.get("tool_version",0)>=2:
                    trigger=branch_tools.feedback(self,layout,remaining,set(log.get("stalled",{}))|({net} if net else set()))
                    if trigger:extra["placement_review"]=trigger
            blocked=getattr(ex,"blocked_pad",None) or log.get("stalled",{}).get(net,{}).get("blocked_pad")
            if branch:
                extra["exchange_trials"]=sum(len(r.get("trials",[])) for r in log.get("local_repairs",[]))
                extra["exchange_commits"]=[r["target"] for r in log.get("local_repairs",[]) if r.get("committed") or any(t.get("committed") for t in r.get("trials",[]))]
                extra["negotiation_steps"]=sum(len(r.get("chain",[])) for r in log.get("local_repairs",[]))
            return self.commit(g,dict(status="TIMEOUT" if isinstance(ex,TimeoutError) else "SEARCH_FAILED",
                layout=layout,diagnostic=diag,remaining=remaining,partial_map=available,**extra,
                blocked_pads=[blocked] if blocked else [],net_members=d["nets"].get(net,[]),seconds=round(time.monotonic()-start,2)))
        save(g/"raw.json",raw)
        if branch:
            variants=[("preserved",raw)]
        elif copper is not None:
            # Keep normal power/ground fill options only if chosen copper is intact.
            variants=[]
            optimized=power.optimize(d,p,deepcopy(raw),deadline)
            for key,wire in pdn.variants(d,p,raw,optimized):
                hashes=repair.signatures(wire)
                if all(hashes.get(n)==h for n,h in joint["signatures"].items()):
                    variants.append((key,wire))
            if not variants:variants=[("designed",raw)]
        else:
            optimized=power.optimize(d,p,raw,deadline)
            save(g/"optimized.json",optimized)
            variants=pdn.variants(d,p,raw,optimized)
        attempts=[]
        for name,wire in variants:
            v=write_board(g/name,self.sch,strict,p,wire)
            status=classify(v,trial,authorized)
            attempts.append(dict(variant=name,status=status,failures=v["failures"]))
            if status in ("PASS","CONDITIONAL"):
                break
        back=load(g/name/"readback.json")
        measured=dict(tracks=back["tracks"],vias=[[n,pt] for n,pt,*_ in back["vias"]])
        if branch:
            extra.update(continuity=repair.check(info,measured))
        if copper is not None:
            hashes=repair.signatures(measured)
            extra["copper_mismatch"]=[n for n,h in joint["signatures"].items() if hashes.get(n)!=h]
            if extra["copper_mismatch"]:status="FAIL"
        if "protection" in v:extra["protection"]=v["protection"]
        save(g/"measured.json",measured)
        summary=net_summary(measured)
        save(g/"net-summary.json",summary)
        return self.commit(g,dict(layout=layout,variant=name,attempts=attempts,seconds=round(time.monotonic()-start,2),
            status=status,trial=trial,strict_status=v["status"],strict_mcu=v["rules"].get("mcu",{}),**extra,
            **{k:v[k] for k in ("board_sha256","unconnected","parity","warnings","drc_errors","failures","vias","copper_mm")},
            issues=[{k:row.get(k) for k in ("id","level","net","evidence")} for row in v["rules"]["issues"] if row["blocking"]][:6],
            measured_net_mm_F_B_vias_minwidth=summary,review="Independent readback available. Inspect actual copper before selection."))

    def observe(self,job,net="",refs=None,pad="",zoom=1,layer=0):
        f,r,d,p=self.state(job)
        if not 0<=zoom<=4 or layer not in [0,1,2]:
            raise ValueError("Use zoom 0..4 and layer 0..2")
        wire=None
        kind="placement + airwires"
        if "variant" in r:
            wire=load(f/"measured.json")
            kind="board readback"
        elif r.get("partial_map"):
            wire=load(f/"partial.json")
            kind="unverified partial search, NOT routed"
        refs=list(refs or [])
        pin=None
        if pad:
            ref,pin=pad.rsplit(".",1)
            refs=[ref]
            if not any(x["pin"]==pin for x in d["items"][ref]["pads"]):
                raise ValueError("Unknown pad")
        if net and net not in d["nets"]:
            raise ValueError("Unknown net")
        view=views.spatial(d,p,refs,None if pad else net or None,zoom,pin,copper=wire,layer=layer)
        return dict(job=job,basis=kind,view=view,exact_pads_mm=[
            [a["ref"]+"."+a["pin"],a["net"],a["x"]/MM,a["y"]/MM] for a in geometry.pads(d,p["poses"])
            if (net and a["net"]==net) or a["ref"] in refs],
            copper_policy_nm=d["policy"].get(net),protect=d.get("protect",{}),
            tracks_nm=[t for t in (wire or {}).get("tracks",[]) if t[0]==net],
            vias_nm=[t for t in (wire or {}).get("vias",[]) if t[0]==net])

    def compare(self,first,second):
        a,b=self.state(first),self.state(second)
        changes=diff(centers(a[2],a[3]["poses"]),centers(b[2],b[3]["poses"]))
        row=dict(jobs=[first,second],actual_centers=changes,contract=diff(a[2]["c"],b[2]["c"]),
                 states=[v[1]["status"] for v in (a,b)])
        if a[2]["source_hash"]==b[2]["source_hash"]:
            row["supply_pad_distance_changes"]=branch_tools.supply_impact(b[2],a[3],b[3])
        row["failures"]=[t[1].get("diagnostic",{}).get("net") for t in (a,b)]
        row["remaining"]=[t[1].get("remaining") for t in (a,b)]
        row["predictions"]=[s.get("expectation") or s.get("group",{}).get("expectation")
                            for s in [load(v[0]/"request.json")["payload"] for v in (a,b)]]
        if all("variant" in v[1] or v[1].get("partial_map") for v in (a,b)):
            wires=[load(v[0]/("measured.json" if "variant" in v[1] else "partial.json")) for v in (a,b)]
            row["before_after_mm_F_B_vias_minwidth"]=diff(*map(net_summary,wires))
            row["changed_track_or_via_nets"]=sorted(diff(*map(repair.signatures,wires)))
            row["continuity"]=b[1].get("continuity")
            if all(v[1].get("partial_map") or v[1]["status"] in ("PASS","CONDITIONAL") for v in (a,b)):
                x,y=[set(v[1].get("remaining",[])) for v in (a,b)]
                row.update(search_gained=sorted(x-y),search_lost=sorted(y-x))
        if not all(v[1]["status"] in ("PASS","CONDITIONAL") for v in (a,b)):
            row["limits"]="No verified pair of finished copper snapshots"
        return row

    def evidence(self,job,topic):
        f,r,d,p=self.state(job)
        if topic=="joint" and "joint" in r:return load(f/"joint.json")
        if topic=="repair":
            if "continuity" in r:
                return load(f/"repair.json")
            return dict(resumable=bool(r.get("partial_map")) or r["status"] in ("PASS","CONDITIONAL"),
                        remaining=r.get("remaining"),basis="Original job. Use resume with preview for the projected scope.")
        if topic=="pad_entry":
            if "pad-entry.json" in load(f/"seal.json"):
                return load(f/"pad-entry.json")
            if r.get("partial_map") and r["diagnostic"].get("net"):
                d=apply_request(d,load(f/"request.json")["payload"].get("trial"),
                                self.manifest.get("allow_project_trial",False))
                return repair.pad_probe(d,p,load(f/"partial.json"),r["diagnostic"]["net"])
            return repair.pad_probe(d,p)
        if topic=="failure":
            if "variant" in r:
                return dict(failures=r.get("failures"),issues=r.get("issues"))
            if not (f/"failure.json").exists():return {"unavailable":"No failure record"}
            return load(f/"failure.json")["progress"].get("local_repairs",[])
        if topic=="layout":
            return dict(centers=centers(d,p["poses"]),board=d["c"],request=load(f/"request.json"))
        if topic=="requests":
            return load(f/"request.json")
        if topic=="result":
            if "blocked_pads" in r and "net_members" not in r:
                r["net_members"]=r.pop("blocked_pads")
                r["blocked_pads"]=None
                r["legacy_scope"]="Original record listed net membership, no verified failing pad."
            return r
        if topic=="preflight":
            return load(self.folder(r["layout"])/"pre-route.json")["checks"]
        if topic=="topology":
            return p["topology"]
        if "variant" not in r:
            return {"unavailable":"No completed board for this job. No KiCad DRC or measured copper."}
        if topic=="drc":
            return load(f/r["variant"]/"drc.json")
        joint=load(f/r["variant"]/"verify.json")["rules"].get("joint",{})
        if topic=="metrics":
            return list(joint)
        return joint[topic]

    def deliver(self,job,review):
        branch_tools.rooted(self,job)
        if self.manifest.get("offline_only"):
            raise ValueError("Diagnostic replay cannot be delivered")
        f,r,d,p=self.state(job)
        if r["status"] not in ("PASS","CONDITIONAL") or not review.strip():
            raise ValueError("Only a reviewed, fully verified route can be selected")
        trial=load(f/"request.json")["payload"].get("trial")
        verified=load(f/r["variant"]/"verify.json")
        verdict=classify(verified,trial,self.manifest.get("allow_project_trial",False))
        if verdict!=r["status"]:
            raise ValueError("Selection scope mismatch")
        actual=f/r["variant"]/self.sch.with_suffix(".kicad_pcb").name
        if sha(actual)!=r["board_sha256"]:
            raise ValueError("Candidate changed")
        terminals={}
        if mating.has_terminals(d):
            readback=load(f/r["variant"]/"readback.json")
            if verified.get("board_sha256")!=r["board_sha256"] or digest(readback)!=verified.get("readback_hash"):
                raise ValueError("WIRE_ENTRY: unbound board readback")
            terminals=mating.require_terminals(d,p,readback)
        sim={}
        if self.manifest.get("simulation_policy"):
            from . import review_intent
            review_intent.before(self,"deliver",dict(job=job))
            record=review_intent.assessed(self,job)
            sim=dict(simulation=record["simulation"])
            if "scorecard" in record:
                sim.update(scorecard=record["scorecard"],release="CANDIDATE_ONLY" if record["scorecard"]["gate"]!="PASS" else "STAGE_PASS")
        if self.manifest.get("phase6"):
            from . import review_blind, review_intent
            if not self.manifest.get("simulation_policy"):
                review_intent.before(self,"deliver",dict(job=job))
            decision=review_blind.verify(self,job,recompute=True)
            sim["phase6"]=decision
            if "bound" in decision:
                sim["electrical_limits"]=decision["bound"]
            if decision["hold"]:
                sim["release"]="CANDIDATE_ONLY"
        if terminals:
            sim["wire_entry"]=terminals
            if any(row["status"]!="PASS_2D" for row in terminals.values()):
                sim["release"]="CANDIDATE_ONLY"
        target=self.root/"delivery"
        target.mkdir()
        for path in [actual, self.sch]:
            shutil.copyfile(path,target/path.name)
        stage(self.sch,target/self.sch.name,d)
        selection=dict(job=job,layout=r["layout"],status=verdict,**sim,trial=trial,review=review,board=actual.name,
                       board_sha256=sha(target/actual.name),source_sha256=sha(target/self.sch.name))
        save(self.root/"selection.json",selection)
        return dict(sealed=True,**selection)
