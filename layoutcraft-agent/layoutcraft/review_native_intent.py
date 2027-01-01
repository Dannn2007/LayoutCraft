"""A proposes electrical intent. Code checks coverage and reads back *that* proposal."""
from collections import defaultdict
import json
import math
from .project import digest, save
from .review_native_engineering import trace
from .review_native_measure import physical_changes
from .review_terminals import role, check_links, validate_port


def template(circuit, hints):
    return dict(parts={r:"" for r,p in circuit["parts"].items() if not p.get("dnp")},
                pins={k:"" for group in hints.get("ports",{}).values() for k in group},
                paths={},local={},modules={})


def meaningful(value):
    return isinstance(value,str) and not value.lstrip().startswith(("?","？")) and value.strip().lower() not in (
        "", "-", "?", "unknown", "todo", "未定", "未知", "待定", "待核", "n/a")


def endpoint_checks(parts, legs, returns):
    """Topology warnings can be challenged. No inferred current or fixed pin policy."""
    warnings = []
    data = dict(items=parts,nets=defaultdict(list))
    for r,p in parts.items():
        if not p.get("dnp"):
            for k,n in p["pins"].items():
                data["nets"][n].append((r,k))
    try:
        check_links(data,legs+returns)
    except ValueError as exc:
        warnings.append(str(exc))
    for pair in returns:
        for low in pair:
            ref,pin = low.rsplit(".",1)
            if role(parts[ref],pin) in ("signal","switch_candidate"):
                warnings.append(low+" 功能名提示信号或开关端，核实是否真的承载这段回流")
            for feed in {p for leg in legs for p in leg if p.rsplit(".",1)[0]==ref}:
                try:
                    validate_port(data,feed,low)
                except ValueError as exc:
                    warnings.append(str(exc))
    return sorted(set(warnings))


def missing_ends(parts, nets, paths, local):
    """Question a one-sided branch. Peers are schematic clues, not assumed current paths."""
    owners=defaultdict(set)
    for name,p in paths.items():
        for a,b in p["legs"]+p["returns"]:
            owners[a].add(name)
            owners[b].add(name)
    by_net=defaultdict(list)
    for pin,net in nets.items():
        if net:by_net[net].append(pin)
    missing={}
    for ref,part in parts.items():
        if part.get("dnp") or len(part["pins"])!=2:continue
        a,b=(ref+"."+k for k in part["pins"])
        if bool(owners.get(a))==bool(owners.get(b)) or nets[a]==nets[b]:continue
        seen,other=(a,b) if owners.get(a) else (b,a)
        peers=[p for p in by_net[nets[other]] if p!=other]
        if not peers or meaningful(local.get(other)):continue
        related=[p for p in peers if owners[seen].intersection(owners.get(p,()))]
        missing[other]=dict(net=nets[other],declared=seen,paths=sorted(owners[seen]),
                            peers=sorted(related or peers)[:6],peer_count=len(peers))
    return missing


def read_intent(work, circuit, hints):
    """No classification fallback. Missing judgments must be visible to the next turn."""
    path = work/"intent.json"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size>2_000_000:
            raise ValueError()
        plan = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(plan,dict):
            raise ValueError()
        # The A session may express the same ordered paths as a list. Keep the
        # original file intact. Do not let a bad path erase unrelated tool choices.
        syntax=[]
        if isinstance(plan.get("paths"),list):
            named={}
            for i,item in enumerate(plan["paths"],1):
                name=item.get("name") if isinstance(item,dict) else None
                if not meaningful(name):name="P%02d"%i
                if name in named:
                    syntax.append("DUPLICATE_PATH "+name)
                    while name in named:name+="_"
                named[name]=item
            plan["paths"]=named
        for field in ("parts","pins","paths"):
            if not isinstance(plan.get(field),dict):
                syntax.append("EXPECTED_OBJECT "+field)
                plan[field]={}
        digest(plan)
    except (OSError,TypeError,ValueError,RecursionError):
        return dict(gaps=["INVALID_INTENT"],paths={},plan={})
    required = template(circuit,hints)
    parts = circuit["parts"]
    nets = {r+"."+k:n for r,p in parts.items() if not p.get("dnp") for k,n in p["pins"].items()}
    gaps, questions, paths = syntax,[],{}
    if circuit["status"]!="EXPORTED":gaps.append("SCHEMATIC_INDEX_UNAVAILABLE")
    if hints.get("status")!="HYPOTHESES_ONLY":gaps.append("HINTS_UNAVAILABLE")
    checks=plan.get("checks",{})
    if not isinstance(checks,dict):
        gaps.append("INVALID_CHECKS")
    for field,allowed in (("parts",required["parts"]),("pins",nets)):
        for key in required[field]:
            value = plan[field].get(key)
            if isinstance(value,str) and value.lstrip().startswith(("?","？")):
                gaps.append("UNKNOWN_DUTY "+key)
            elif not meaningful(value) or value.strip()==key:
                gaps.append("MISSING_DUTY "+key)
        for key in plan[field].keys()-allowed.keys():
            gaps.append("UNKNOWN_REFERENCE "+key)
    modules=plan.get("modules",{})
    if not isinstance(modules,dict) or any(not meaningful(n) or not isinstance(refs,list) or not refs
            or any(not isinstance(r,str) or r not in parts for r in refs) for n,refs in modules.items()):
        gaps.append("INVALID_MODULES")
        plan["modules"]={}
    for group in hints.get("same_two_nets",[]):
        duties = [plan["parts"].get(r) for r in group]
        if all(isinstance(v,str) for v in duties) and len(set(v.strip() for v in duties))==1:
            questions.append("并联件 "+", ".join(group)+" 责任描述相同。确认是否确实共同承担，或有不同频段、服务对象和落点。")
    for name,claim in plan["paths"].items():
        if not name.strip() or not isinstance(claim,dict):
            gaps.append("INVALID_PATH "+name)
            continue
        absent = [k for k in ("when","risk","basis","place","route","unless") if not meaningful(claim.get(k))]
        if absent:gaps.append(name+" 缺 "+",".join(absent))
        legs,returns = claim.get("legs"),claim.get("returns",[])
        if not isinstance(legs,list) or not legs or not isinstance(returns,list):
            gaps.append("MISSING_LEGS "+name)
            continue
        pairs = legs+returns
        if not all(isinstance(p,list) and len(p)==2 and all(isinstance(k,str) and k in nets for k in p)
                   and p[0]!=p[1] and nets[p[0]]==nets[p[1]] for p in pairs):
            gaps.append("CHECK_SAME_NET_OR_DNP "+name)
            continue
        if not returns and not meaningful(claim.get("reference")):
            gaps.append("RETURN_OR_REFERENCE "+name)
        if claim.get("unknown"):gaps.append("OPEN_ASSUMPTION "+name)
        warnings = endpoint_checks(parts,legs,returns)
        if warnings:
            questions.extend(name+" "+w for w in warnings)
            if not meaningful(claim.get("counterevidence")):
                gaps.append("CHECK_FUNCTIONAL_RETURN "+name)
        paths[name] = dict(legs=legs,returns=returns,refs=sorted({k.rsplit(".",1)[0] for p in pairs for k in p}))
    if not paths:gaps.append("NO_ENGINEERING_PATH")
    linked = {k for q in paths.values() for pair in q["legs"]+q["returns"] for k in pair}
    local = plan.get("local",{})
    if not isinstance(local,dict):
        gaps.append("INVALID_LOCAL")
        local = {}
    for k in local.keys()-(nets.keys()|required["parts"].keys()):
        gaps.append("UNKNOWN_REFERENCE "+k)
    members = {k.rsplit(".",1)[0] for k in linked}
    for k in sorted((required["parts"].keys()-members) | ((plan["pins"].keys()|required["pins"].keys())-linked)):
        if not meaningful(local.get(k)):
            gaps.append("NO_PATH_OR_LOCAL_REASON "+k)
    for k in sorted(plan["pins"].keys()-required["pins"].keys()):
        if not meaningful(plan["pins"][k]):gaps.append("UNKNOWN_DUTY "+k)
    skipped = sorted(k for k in required["pins"].keys()-linked if meaningful(local.get(k)))
    if skipped:
        questions.append("接口针 "+", ".join(skipped)+" 仅按局部处理。确认改变整个接口时没有遗漏供电、参考或负载路径。")
    untraced = sorted({r for group in hints.get("same_two_nets",[]) for r in group
                       if r not in members and meaningful(local.get(r))})
    if untraced:
        questions.append("共网件 "+", ".join(untraced)+" 没有独立路径。是否会漏掉某一工况或服务对象？确有依据可保留分组。")
    missing=missing_ends(parts,nets,paths,local)
    if missing:
        questions.append("以下二端件只追到一端，核实另一端 "+", ".join(missing)+
                         "。见 missing_ends。补入实际去程或返回段，或用 local[引脚] 说明局部处理理由。共网不代表必须直接相连。")
    return dict(gaps=gaps, questions=questions, paths=paths, plan=plan, missing_ends=missing,
                hash=digest([list(plan["paths"]),plan]))


def checks_only(old, new):
    """Tool choices can follow a board edit without silently changing the design brief."""
    def design(record):
        return digest([list(record["plan"]["paths"]),
                       {k:v for k,v in record["plan"].items() if k!="checks"}])
    return (bool(old.get("hash") and new.get("hash")) and "INVALID_CHECKS" not in new["gaps"]
            and sorted(new["gaps"])==sorted(old["gaps"]) and design(old)==design(new))


def extends_coverage(old,new):
    """In-place additions may resolve a branch, never silently revise a protected claim."""
    if not old.get("hash") or not new.get("hash") or set(new["gaps"])-set(old["gaps"]):return False
    missing=old.get("missing_ends",{}).keys()
    remaining=new.get("missing_ends",{}).keys()
    if not remaining < missing:return False
    a,b=old["plan"],new["plan"]
    def fixed(plan):
        return {k:v for k,v in plan.items() if k not in ("paths","local","pins","checks")}
    if fixed(a)!=fixed(b):return False
    if any(b["pins"].get(k)!=v for k,v in a["pins"].items()):return False
    if not (b["pins"].keys()-a["pins"].keys()) <= (missing-remaining):return False
    left,right=a.get("local",{}),b.get("local",{})
    if not isinstance(left,dict) or not isinstance(right,dict):return False
    for pin in (left.keys() | right.keys()) - (missing-remaining):
        if left.get(pin)!=right.get(pin):return False
    # Top-level path order expresses the designer's priorities.
    if [k for k in b["paths"] if k in a["paths"]]!=list(a["paths"]):return False
    for name,claim in a["paths"].items():
        revision=b["paths"][name]
        if claim==revision:continue
        if name not in old["paths"] or name not in new["paths"]:return False
        for field in claim.keys() | revision.keys():
            if field in ("legs","returns"):
                if any(pair not in revision.get(field,[]) for pair in claim.get(field,[])):return False
            elif claim.get(field)!=revision.get(field):return False
    return True


def observations(intent, row, index, base=None):
    """Check every protected path under the same proposed conditions, not only edited nets."""
    result = {}
    for name,path in intent["paths"].items():
        pairs = path["legs"]+path["returns"]
        pins = {k for p in pairs for k in p}
        legs = trace(index,row,pairs)
        for item,(a,b) in zip(legs,pairs):
            ends = [index["pins"].get(k,{}).get("contacts",[]) for k in (a,b)]
            item["pad_mm"] = [round(math.dist(x["at"],y["at"])/1e6,4) for x in ends[0] for y in ends[1]]
            nets={c["net"] for group in ends for c in group}
            if nets.intersection(row.get("open_nets",[])):item.setdefault("gap","OPEN_NET")
        split = len(path["legs"])
        proposal = intent["plan"]["paths"][name]
        facts = dict(intent={k:proposal.get(k) for k in ("when","risk","place","route","unless","basis","reference")},
                     poses={r:row["poses"].get(r) for r in path["refs"]},
                     contacts={k:index["pins"].get(k,{}).get("contacts",[]) for k in sorted(pins)},
                     forward=legs[:split],returns=legs[split:], benefit="UNVERIFIED")
        if base:
            changes = physical_changes(base,row,pins)
            facts["change"] = {k:v for k,v in changes.items() if k not in ("moved","arrangement","copper")}
            prior = base.get("mm_mohm",{})
            if not changes.get("remapped_contacts") and not changes.get("affected"):
                for leg in legs:
                    if leg.get("gap"):continue
                    prior_contacts=[base.get("pin_contacts",{}).get(pin,[]) for pin in leg["pins"]]
                    if any(c["net"] in base.get("open_nets",[]) for group in prior_contacts for c in group):
                        continue
                    leg["delta_mm_mohm"] = {}
                    for pair,value in leg.get("mm_mohm",{}).items():
                        prev = prior.get(pair,prior.get("~".join(reversed(pair.split("~")))))
                        if prev is not None and value is not None:
                            leg["delta_mm_mohm"][pair] = [round(v-u,4) for u,v in zip(prev,value)]
        result[name] = facts
    return result


def inspect_board(out, version, intent, base=None):
    from .review_native_project import read, PCB
    from .project import sha
    folder = out/"versions"/version
    row = read(folder/"measured.json")
    index = read(folder/"electrical.json")
    if not (sha(folder/PCB)==row["hash"]==index["hash"] and row["version"]==version):
        raise ValueError("Snapshot changed")
    evidence = observations(intent,row,index,base)
    plan = intent["plan"]
    local = plan.get("local",{})
    if not isinstance(local,dict):local={}
    owners = defaultdict(list)
    for name,path in intent["paths"].items():
        pins = {p for pair in path["legs"]+path["returns"] for p in pair}
        for key in pins.union(path["refs"]):
            owners[key].append(name)
    def duty(key,value):
        return dict(duty=value,paths=owners[key],local=local.get(key))
    missing={pin:dict(note,possible_legs=trace(index,row,[(pin,k) for k in note["peers"]]))
             for pin,note in intent.get("missing_ends",{}).items()}
    return row,dict(version=version,hash=row["hash"],intent=intent.get("hash"),paths=evidence,
                    missing_ends=missing,
                    parts={r:dict(duty(r,value),pose=row["poses"].get(r)) for r,value in plan.get("parts",{}).items()},
                    pins={k:dict(duty(k,value),pin=index["pins"].get(k)) for k,value in plan.get("pins",{}).items()},
                    compared_to=base["version"] if base else None,
                    native={k:row.get(k) for k in ("hard_native","errors","warnings","open","parity","project","unresolved")},
                    layout_history=row.get("layout_history"),gaps=index["gaps"])


def snapshot(watcher, name):
    record = read_intent(watcher.work,watcher.circuit,watcher.roles)
    record["seen_versions"] = list(watcher.info["versions"].copy())
    save(watcher.out/(name+".json"),record)
    save(watcher.shared/(name+".json"),record)
    return record
