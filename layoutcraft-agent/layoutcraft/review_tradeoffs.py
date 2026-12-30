"""Single-board conditional DC estimates and symmetric before/after evidence.

Nothing here accepts a board or chooses a layout. A geometric proxy, a declared DC
operating point and a simulated port are intentionally three separate quantities.
"""
from collections import Counter, defaultdict
import math
from . import review_current as dc

GUIDANCE = """先说明各工况下负载真正关心的量和容许值。可在 relation 加 dc_budget={series:true,drop_mv:上限,sense_uv:上限,why:依据}。只给有依据的字段，why 必需。明确串联同电流、各段网络不同且围成单环才用 series:true。缺依据不猜阈值。sense 不能拿激励端点重复充当敏感参考。
实布后看 gains、costs、unknown 和 dc_paths，按同一工况下的绝对量与剩余裕量判断。保护硬约束。可接受的代价说明原因，不把变化条数当成票数。不同解都能布通时，对照 history 的合格作业和不同布局；必要时 compare(first,second) 或 assess(job,other) 复核同工况瞬态。只有一种布局且关键目标未达时，优先改变有关模块的相对关系。由你决定保留、微调、重排或恢复，说明关键风险和未测项。"""


def enabled(w):
    return getattr(w, "manifest", {}).get("phase6", {}).get("version", 0) >= 6


def ring(links, nets):
    """One connected simple cycle of components, one injection per distinct net.

    This is a necessary structural check only. It cannot infer IC internal states.
    """
    if len(links)<2 or len(links)!=len(nets) or len(links)!=len(set(nets)):
        return False
    edges=defaultdict(list)
    used=set()
    for pair in links:
        a,b=(x.rsplit(".",1)[0] for x in pair)
        if a==b or used.intersection(pair):return False
        used.update(pair)
        edges[a].append(b)
        edges[b].append(a)
    if any(len(v)!=2 for v in edges.values()):return False
    seen=set()
    todo=[next(iter(edges))]
    while todo:
        k=todo.pop()
        if k not in seen:
            seen.add(k)
            todo.extend(edges[k])
    return len(seen)==len(edges)


def validate(rel):
    if "dc_budget" not in rel:return
    b=rel["dc_budget"]
    if (not isinstance(b,dict) or set(b)-{"series","drop_mv","sense_uv","why"}
            or not isinstance(b.get("why"),str) or not b["why"].strip()
            or "current_ma" not in rel or type(b.get("series",False)) is not bool):
        raise ValueError("dc_budget needs current_ma, why and optional series, drop_mv or sense_uv")
    if not (b.get("series") or "drop_mv" in b or "sense_uv" in b):
        raise ValueError("Give a limit or explicitly declare series")
    for name in ("drop_mv","sense_uv"):
        if name in b and (type(b[name]) not in (float,int) or not math.isfinite(b[name]) or b[name]<=0):
            raise ValueError("Use a finite positive DC limit")
    if b.get("series") and not ring(rel["links"],rel["nets"]):
        raise ValueError("series needs one closed component cycle with one pair per net")
    if "drop_mv" in b and len(rel["links"])>1 and not b.get("series"):
        raise ValueError("Split independent loads. Never sum drops without a declared series loop")
    if "sense_uv" in b and (not rel.get("sense") or any(set(rel["sense"])==set(p) for p in rel["links"])):
        raise ValueError("A sense budget requires a distinct measured reference pair")


def _number(x):
    return type(x) in (float,int) and math.isfinite(x)


def margin(value, limit):
    if not _number(value):return dict(status="UNKNOWN",value=None,limit=limit,remaining=None)
    if limit is None:return dict(status="NO_LIMIT",value=value)
    return dict(status="WITHIN" if value<=limit else "EXCEEDED",value=value,limit=limit,
                remaining=round(limit-value,9))


def paths(graph, rows, checks=()):
    """Explicit series paths use worst individual contacts, never simultaneous rail injection."""
    targets={frozenset((c["a"],c["b"])) for c in checks if c["metric"]=="path_mm"}
    out={}
    for key in graph["order"]:
        rel=graph["relations"][key]
        row=rows.get(key,{})
        if row.get("links")!=rel["links"]:raise ValueError("DC measurement endpoints changed")
        legs=row.get("sheet",[])
        limit=rel.get("dc_budget",{})
        ma=rel.get("current_ma")
        sense=rel.get("sense")
        alias=any(set(sense)==set(p) for p in rel["links"]) if sense else False
        entry=dict(priority=rel["priority"],assumed_ma=ma,legs=[])
        if sense:entry.update(sense=sense,same_as_drive=alias)
        for i,pair in enumerate(rel["links"]):
            leg=legs[i] if i<len(legs) else {}
            if leg and [leg["start"],leg["end"]]!=pair:raise ValueError("DC leg changed")
            known=(not leg.get("unverified") and _number(leg.get("max_mohm")))
            item=dict(pair=pair,path_target=frozenset(pair) in targets,
                      mohm=leg["max_mohm"] if known else None)
            if not known:item["unknown"]=leg.get("unverified","NO_SHEET_SOLUTION")
            if ma is not None:
                item["drop_mv"]=round(item["mohm"]*ma/1000,9) if known else None
            if sense and not alias and known:
                for probe in leg.get("transfer",[]):
                    if probe["sense"]==sense and _number(probe.get("abs_mohm")) and ma is not None:
                        item["sense_uv"]=round(probe["abs_mohm"]*ma,9)
            entry["legs"].append(item)
        series=limit.get("series",False)
        entry["scope"]="declared_series" if series else "single" if len(legs)==1 and len(rel["links"])==1 else "separate"
        if ma and (series or len(rel["links"])==1):
            drops=[x["drop_mv"] for x in entry["legs"]]
            value=round(sum(drops),9) if None not in drops else None
            entry["drop_mv"]=margin(value,limit.get("drop_mv"))
        if ma and sense and not alias:
            # Only a single injection on the monitored net is unambiguous.
            values=[x["sense_uv"] for x in entry["legs"] if "sense_uv" in x]
            entry["sense_uv"]=margin(values[0] if len(values)==1 and
                not any("unknown" in v for v in entry["legs"]) else None,limit.get("sense_uv"))
        out[key]=entry
    return out


def exceptions(accounts):
    return [{"relation":k,"metric":m,**v[m]} for k,v in accounts.items()
            for m in ("drop_mv","sense_uv") if m in v and v[m]["status"] in ("UNKNOWN","EXCEEDED")]


def _pair(p):
    return tuple(sorted(p))


def balanced(changes, relations=None):
    """One example per physical comparison and stimulus, with room for both directions."""
    relations=relations or {}
    buckets={k:[] for k in ("gains","costs","unknown")}
    unique={}
    for change in changes:
        pair=_pair(change["pair"])
        sense=_pair(change.get("sense",[]))
        rel=relations.get(change["relation"],{})
        ma=rel.get("current_ma")
        key=(pair,() if sense==pair else sense,ma)
        prev=unique.get(key)
        if prev is not None:
            if prev["before"]!=change["before"] or prev["after"]!=change["after"]:
                # Preserve inconsistent observations as a conflict, never as votes.
                prev.update(conflict=True,trend="unknown",after=None)
            elif prev["metric"]=="transfer_mohm" and not sense:
                unique[key]=dict(change)
            continue
        unique[key]=dict(change)
    for item in unique.values():
        before,after=item["before"],item["after"]
        missing=not (_number(before) and _number(after))
        kind="unknown" if missing else "gains" if after<before else "costs"
        if not missing and before==after:continue
        rel=relations.get(item["relation"],{})
        ma=rel.get("current_ma")
        item["priority"]=rel.get("priority","unknown")
        if not missing:
            delta=item["delta_mohm"]=round(after-before,9)
            if ma:
                item.update(assumed_ma=ma,delta_uv=round(delta*ma,7))
        buckets[kind].append(item)
    def order(item):
        return (item["priority"]!="P0",item["relation"].startswith("@"),
                "delta_uv" not in item,-abs(item.get("delta_uv",item.get("delta_mohm",0))),
                item["relation"],item["pair"])
    for group in buckets.values():group.sort(key=order)
    counts={k:len(v) for k,v in buckets.items()}
    # Round robin prevents six large decreases or six increases hiding the opposite side.
    take=Counter()
    for i in range(6):
        for k,group in buckets.items():
            if i<len(group) and sum(take.values())<6:take[k]+=1
    return dict(counts=counts,raw=len(changes),scope="Lower/higher magnitude by path, not votes or a verdict. delta_uv assumes the stated current.",
                **{k:v[:take[k]] for k,v in buckets.items()})


def brief_paths(accounts):
    """Always retain missing/exceeded budgets in the separate exception list."""
    data=[]
    for key,account in accounts.items():
        if account["assumed_ma"] is None:continue
        line={k:v for k,v in account.items() if k!="legs"}
        line.update(relation=key,legs=len(account["legs"]),
            no_path_target=[l["pair"] for l in account["legs"] if not l["path_target"]],
            unknown_legs=[l["pair"] for l in account["legs"] if "unknown" in l])
        data.append(line)
    return dict(rows=data[:8],total=len(data),attention=exceptions(accounts),
                scope="Independent worst contacts. Only declared series sums. Limits are design assumptions. No limit is not a pass.")


def compare(graph, old, new, checks=(), full=False):
    """Compare the exact requested boards, including a return to an earlier job."""
    prev=paths(graph,old["rows"],checks)
    now=paths(graph,new["rows"],checks)
    delta=balanced(dc.changes(old["rows"],new["rows"]),graph["relations"])
    grouped=[]
    geometry=[]
    for k in graph["order"]:
        a,b=prev[k],now[k]
        row=dict(relation=k,priority=b["priority"])
        for m in ("drop_mv","sense_uv"):
            if m not in b:continue
            x,y=a[m]["value"],b[m]["value"]
            if x==y and x is not None:continue
            row[m]=dict(before=x,**b[m],delta=round(y-x,9) if None not in (x,y) else None)
        if len(row)>2:grouped.append(row)
        for name in ("copper_mm","copper_worst_mm"):
            x,y=old["rows"][k].get(name),new["rows"][k].get(name)
            if x!=y:
                geometry.append(dict(relation=k,metric=name,before=x,after=y,
                                     delta_mm=round(y-x,6) if None not in (x,y) else None))
    result=dict(before=old["job"],after=new["job"],dc=delta,
                paths=grouped if full else grouped[:6],changed_paths=len(grouped),
                geometry=geometry if full else geometry[:6],changed_geometry=len(geometry),
                attention=exceptions(now))
    if full:result.update(dc_paths=now,previous_dc_paths=prev)
    return result
