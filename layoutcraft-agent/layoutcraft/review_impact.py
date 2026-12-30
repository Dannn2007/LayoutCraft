"""Operating conditions, physical review groups and missing endpoint screens (v6)."""
from collections import defaultdict
from .project import digest
from . import review_terminals as pins

KINDS = ("sensitive", "switching", "fast_edge", "power", "static", "unknown")
GUIDANCE = """每个关键关系可附 impact={kind:sensitive|switching|fast_edge|power|static|unknown,condition:工况和依据}。按允许误差、干扰源、边沿、负载和故障后果解释优先级。低速线路的毫米变化本身不要求返工，高阻输入或快边沿不能仅凭低频降级。自定几何目标 MET 不能证明方案好。先查 impact 中的缺失闭环、端到端、预算和候选差距。候选只有一类且仍有风险时，主动按引脚关系重组，哪怕全达标。比较关键回路的供回两端，区分焊盘已远与铜路绕行。
rearrange 的 groups 可用 {relations:[关系id,...],pivot:位号,turn:90,tweaks:{位号:[dx,dy,角度]}} 跨模块联动。可加 from_job:已布通作业号 继承局部相对姿态，默认把源组 pivot 放到当前 pivot 位置。看 strengths 选其他版本的优势，再组合不同组。必须重布后看 inheritance 和其余副作用，必要时恢复。无需为了单一代理数字硬改板。复审说明最重要的使用风险、为何继续或停止、哪些局部收益确实保留。"""


def validate(r):
    if "impact" not in r:
        return
    v=r["impact"]
    if (not isinstance(v,dict) or set(v)!={"kind","condition"} or v["kind"] not in KINDS
        or not isinstance(v["condition"],str) or not v["condition"].strip()):
        raise ValueError("impact needs condition and kind: "+", ".join(KINDS))


def _pair(x):
    return tuple(sorted(x))


def screen(source,graph):
    """Extra measurements. A topological possibility does not imply a switching state."""
    seen={_pair(p) for r in graph["relations"].values() for p in r["links"]}
    extra={}
    def offer(kind,links):
        if kind!="commutation" and all(_pair(p) in seen for p in links):
            return
        if not all(pins.contacts(source["items"][x.rsplit(".",1)[0]],x.rsplit(".",1)[1])
                   for p in links for x in p):
            return
        key="@"+kind+"-"+digest(links)[:12]
        extra[key]=links

    # Supply capacitor + switch terminal + two-terminal rectifier to that
    # capacitor's return. Test every eligible capacitor, not just the bulk part.
    items=source["items"]
    for path in pins.associations(source):
        if len(path)!=2:continue
        (feed,cap),(ret,tail)=path
        ref,low=ret.rsplit(".",1)
        device=items[ref]
        for k,net in sorted(device["pins"].items()):
            if not net or (pins.role(device,k)!="switch_candidate" and
                           pins.function(device,k) not in ("OUT","OUTPUT","SWOUT")):
                continue
            if net in (device["pins"][low],device["pins"][feed.rsplit(".",1)[1]]):continue
            for part,pin in sorted(source["nets"][net]):
                diode=items[part]
                if len(diode["pins"])!=2 or pins.function(diode,pin) not in ("K","CATHODE"):
                    continue
                for a,n in diode["pins"].items():
                    if n==device["pins"][low] and pins.function(diode,a) in ("A","ANODE"):
                        offer("commutation",[[cap,feed],[ref+"."+k,part+"."+pin],[part+"."+a,tail]])

    # Measure the full path of a split net directly. Parallel copper invalidates
    # summing two separately excited paths, even when they share one pad.
    for key in graph["order"]:
        adj=defaultdict(set)
        for a,b in graph["relations"][key]["links"]:
            adj[a].add(b)
            adj[b].add(a)
        for via,ends in sorted(adj.items()):
            if len(ends)==2:
                offer("direct",[sorted(ends)])
        # Endpoints of a longer non-branching chain.
        for start in sorted(x for x in adj if len(adj[x])==1):
            prev,cur=start,next(iter(adj[start]))
            while len(adj[cur])==2:
                prev,cur=cur,next(iter(adj[cur]-{prev}))
            if start<cur and len(adj[cur])==1:
                offer("direct",[[start,cur]])
    # Include implicit rail pairs as group handles as well as explicit ones.
    for path in pins.associations(source):
        if len(path)==2:
            offer("bypass",path)
    return extra


def catalogue(source,graph):
    """A device can belong to several review groups regardless of module membership."""
    out={k:dict(r) for k,r in graph["relations"].items()}
    for k,links in screen(source,graph).items():
        kind=k.split("-")[0]
        out[k]=dict(links=links,priority="unknown",basis="topology",
                    failure="Check whether these endpoints form one functional path",
                    impact=dict(kind="switching" if kind=="@commutation" else "unknown",
                                condition="Topology only. Verify function and excitation."))
    owners=defaultdict(set)
    for m in graph["modules"]:
        for ref in m["refs"]:owners[ref].add(m["id"])
    for k,r in out.items():
        refs=sorted({pin.rsplit(".",1)[0] for pair in r["links"]+[r.get("sense",[])] for pin in pair})
        r["refs"]=refs
        r["modules"]=sorted({m for ref in refs for m in owners[ref]})
        if "impact" not in r:
            functions=[pins.function(source["items"][ref],num) for pair in r["links"]
                       for ref,num in (pin.rsplit(".",1) for pin in pair)]
            kind=("sensitive" if set(functions)&{"+","-","FB","SENSE","IN+","IN-","REF"}
                  else "switching" if any(f in {"SW","LX","PHASE"} for f in functions)
                  else "unknown")
            r["impact"]=dict(kind=kind,condition="Pin hint only. Check actual operating conditions.")
    return out


def preflight(source,brief):
    groups=catalogue(source,brief["circuit"])
    hints=[dict(relation=k,links=r["links"],refs=r["refs"]) for k,r in groups.items() if k.startswith("@")]
    checks={_pair((v["a"],v["b"])) for v in brief["checks"] if v["metric"]=="path_mm"}
    gaps=[dict(relation=k,missing_pairs=uncovered) for k,r in groups.items()
          if not k.startswith("@") and r["priority"]=="P0"
          and (uncovered:=[p for p in r["links"] if _pair(p) not in checks])]
    return dict(possible_paths=hints[:6],total=len(hints),without_path_goal=gaps[:5],
                scope="Check against the schematic. Geometry limits are self-set. Missing length goals do not require invented limits.")


def legs(row,metric="copper"):
    """Compare worst contacts consistently. Missing contacts cannot count as zero."""
    vals=row.get(metric+"_legs",[])
    contacts=row.get(metric+"_contacts")
    if not contacts:return vals
    return [max(v) if v and None not in v else None for v in contacts]


def total(row,metric="copper"):
    v=legs(row,metric)
    return round(sum(v),6) if v and len(v)==len(row["links"]) and None not in v else None


def priorities(groups,rows,checks,accounts,routed):
    """Order questions by operating evidence. Never turn a proxy into a verdict."""
    queue=[]
    for k,r in groups.items():
        row=rows[k]
        limits=accounts.get(k,{})
        effect=r["impact"]["kind"]
        known={m:limits[m] for m in ("drop_mv","sense_uv") if m in limits}
        budgets=[v for v in known.values() if v.get("limit") is not None]
        gaps=[p for p in r["links"] if not any(c["metric"]=="path_mm" and
              _pair([c["a"],c["b"]])==_pair(p) for c in checks)]
        distances=legs(row,"pad")
        routed_lengths=legs(row)
        missing=any(v["status"]=="UNKNOWN" for v in known.values()) or (
            routed and (total(row) is None or any("unknown" in l for l in limits.get("legs",[]))))
        reason=("EXCEEDED" if any(v["status"]=="EXCEEDED" for v in budgets) else
                "MISSING" if missing else
                "CHECK_DYNAMIC" if effect in ("sensitive","switching","fast_edge") else
                "CHECK_ENDPOINTS" if k.startswith("@") else
                "STATIC" if effect=="static" else "REVIEW")
        usage=max((v["value"]/v["limit"] for v in budgets if v["value"] is not None),default=None)
        route=[]
        for i,pair in enumerate(row["links"]):
            pad=distances[i]
            cu=routed_lengths[i] if routed else None
            measured=row["sheet"][i] if i<len(row.get("sheet",[])) else {}
            route.append(dict(pair=pair,pad_mm=pad,copper_mm=cu,
                              excess_mm=round(cu-pad,5) if None not in (cu,pad) else None,
                              **{m:measured[m] for m in ("max_mohm","assumed_ma","drop_mv","unverified")
                                 if m in measured}))
        priority=dict(EXCEEDED=0,MISSING=1,CHECK_DYNAMIC=2,CHECK_ENDPOINTS=3,REVIEW=4,STATIC=5)[reason]
        # Comparable budget consumption precedes generic geometric proxies.
        if usage is not None and priority>2:priority=2
        queue.append(((priority,-(usage or 0), {"P0":0,"P1":1,"unknown":2,"P2":3}[r["priority"]],
                       k),dict(relation=k,reason=reason,effect=effect,priority=r["priority"],
                       condition=r["impact"]["condition"],risk=r["failure"],refs=r["refs"],modules=r["modules"],
                       measurements=known,budget_fraction=usage,without_path_goal=gaps,path=route,
                       **({"loop_xy_mm":total(row)} if k.startswith(("@commutation","@bypass")) and routed else {}))))
    queue.sort(key=lambda t:t[0])
    return [row for _,row in queue]


def compact(queue):
    return dict(first=queue[:5],total=len(queue),possible_paths=[x["relation"] for x in queue
                if x["relation"].startswith("@")][:8],
                scope="Review order only. Check absolute margins and failure impact even if every geometric target is MET. "
                      "XY excess is a detour screen, not inductance, noise or signal quality.")


def audit_goals(checks,groups,values,job):
    """An attained aspiration may still have a demonstrated alternative."""
    results=[]
    for spec in checks:
        if spec["metric"]!="path_mm" or spec["op"]!="<=":continue
        pair=_pair([spec["a"],spec["b"]])
        for key,r in groups.items():
            match=next((p for p in r["links"] if _pair(p)==pair),None)
            if not match:continue
            metric="xy_mm" if len(r["links"])==1 else " ".join(match)+" mm"
            present=values[job][key].get(metric)
            choices=[(v[key][metric],j) for j,v in values.items() if v[key].get(metric) is not None]
            if present is not None and present<=spec["limit"] and choices:
                better,who=min(choices)
                if better<present:
                    results.append(dict(check=spec["id"],relation=key,pair=list(pair),target_mm=spec["limit"],
                                        actual_mm=present,other_mm=better,from_job=who))
            break
    return results


def challenge(d,p,queue,checks):
    """Try in-place rotations at fixed part centres. No mutation, routing or acceptance."""
    from . import geometry
    from .review_session import centers
    poses=p["poses"]
    pos=centers(d,poses)
    pads=pins.grouped(geometry.pads(d,poses))
    goals={_pair((x["a"],x["b"])):x["id"] for x in checks if x["metric"] in ("pad_mm","path_mm")}
    links=defaultdict(dict)
    for row in queue:
        for leg in row["path"]:
            a,b=pair=_pair(leg["pair"])
            for ref in (a.rsplit(".",1)[0],b.rsplit(".",1)[0]):
                links[ref].setdefault(pair,(row["relation"],leg["pad_mm"]))
    candidates=[]
    attempts=0
    for ref in list(links)[:16]:
        if ref in d["c"]["fixed"]:continue
        x,y,a=pos[ref]
        for delta in (180,90,270):
            angle=(a+delta)%360
            l,t,u,v=geometry.transform(d["items"][ref]["bbox"],[0,0,angle])
            pose=[round(x*1e6-(l+u)/2),round(y*1e6-(t+v)/2),int(angle)]
            attempts+=1
            if geometry.errors(d,dict(size=p["size"],poses={**poses,ref:pose})):continue
            new=pads|pins.grouped(geometry.pads(d,{ref:pose}))
            effects=[]
            for pair,(key,before) in links[ref].items():
                vals=pins.pad_lengths(new,*pair)
                if not vals or before is None:continue
                change=round(max(vals)-before,5)
                if abs(change)>.00001:
                    effects.append(dict(pair=list(pair),relation=key,check=goals.get(pair),delta_mm=change))
            gains=[x for x in effects if x["delta_mm"]<0]
            costs=[x for x in effects if x["delta_mm"]>0]
            if gains:
                candidates.append(dict(ref=ref,turn=delta,gains=gains, costs=costs))
    order={v["relation"]:i for i,v in enumerate(queue)}
    def rank(x):
        return min((order[y["relation"]],y["delta_mm"],bool(x["costs"])) for y in x["gains"])
    choices=sorted(candidates,key=rank)
    return dict(examples=choices[:3],count=len(choices),checked=attempts,
                scope="Worst pad spacing, mm, declared and screened pairs only. Fixed-centre rotations passed geometry only. "
                      "Check all tradeoffs, accessibility, actual routing and noise independently. No example does not prove optimality.")
