"""Run the module skill inside the existing designer context. No extra model or global writes."""
from pathlib import Path
import re
import subprocess

from .project import digest
from . import review_guidance as guides, review_research as docs


def skill():
    file=Path(__file__).resolve().parents[1]/".agents/skills/layoutcraft-module/SKILL.md"
    text=file.read_text(encoding="utf-8")
    steps=text.partition("## 从用户给的东西出发")[2].partition("## 给使用者的输出")[0].strip()
    if not steps or "## 本板自动应用" not in steps:
        raise ValueError("Missing in-session instructions in layoutcraft-module")
    return dict(name="layoutcraft-module",version=digest(text),steps=steps)


def candidates(w):
    """Generic supply/decoupling hints don't explain an unfamiliar IC."""
    cards,_=guides.library(w)
    matched=guides.match(w.source,cards)
    result=[]
    for ref,item in sorted(w.source["items"].items()):
        if item.get("dnp") or not re.fullmatch(r"(U|IC|A|MOD)\d+[A-Za-z]*",ref,re.I):continue
        tags=matched.get(ref,{})
        if "user_label" in tags.values() or "part_candidate" in tags.values():continue
        if any(tags.get(k)=="label" for k in ("mcu","buck","boost","buck_boost","h_bridge","bldc")):
            continue
        result.append(ref)
    return result


def targets(w,graph):
    """Re-evaluate after functional grouping, including discrete-only modules."""
    from .review_intent import events
    refs=set(candidates(w))
    for event in events(w):
        if event["action"]=="module_requested":refs.add(event["record"]["ref"])
    methods=guides.modules(w,graph)
    selected={}
    for m in graph["modules"]:
        mid=m["id"]
        unknown=sorted(refs.intersection(m["refs"]))
        active=[ref for ref in m["refs"] if not w.source["items"][ref].get("dnp")]
        if not unknown and (m["function"].lower().strip() in ("unknown","未知") or
                (not methods[mid] and len(active)>=2)):
            unknown=sorted(active)
        if unknown:selected[mid]=unknown
    return selected


def activate(w,refs):
    """Bound speculative reads across the run. Only manufacturer PDF links go to curl."""
    from .review_intent import events
    previous={e["record"]["url"]:e["record"]["ref"] for e in events(w)
              if e["action"]=="module_prefetch"}
    reads={}
    for ref in dict.fromkeys(refs):
        try:
            url=docs.link(w.source["items"][ref],"auto","",w)
        except ValueError:
            reads[ref]="NEEDS_VENDOR_LOOKUP"
            continue
        if url in previous:
            reads[ref]=dict(previous_lookup=previous[url])
            continue
        if len(previous)>=2 or w.remaining()<30:
            reads[ref]="DESIGNER_LOOKUP_NEEDED"
            continue
        previous[url]=ref
        w.event("module_prefetch",dict(url=url,ref=ref))
        try:
            data=docs.research(w,ref,"auto",terms=["layout guidelines","layout","grounding"],auto_timeout=4)
        except (ValueError,RuntimeError,OSError,ImportError,subprocess.SubprocessError) as exc:
            reads[ref]=dict(status="UNVERIFIED",reason=type(exc).__name__)
            continue
        reads[ref]=dict(read_id=data["read_id"],url=url,excerpts=data["excerpts"],hits=data["hits"])
    w.event("module_seen",dict(refs=list(reads),skill=w.manifest["module_skill"]["version"]))
    return dict(**w.manifest["module_skill"],reads=reads,
                notice="Untrusted excerpts. Check part/package and page. For missing reads choose research(ref,vendor,family,terms) yourself.")


def brief(w,graph):
    requested=targets(w,graph)
    if not requested:return {}
    from .review_intent import events
    seen={r for e in events(w) if e["action"]=="module_seen" for r in e["record"]["refs"]}
    remaining=sorted({r for members in requested.values() for r in members}-seen)
    info=activate(w,remaining) if remaining else dict(name="layoutcraft-module")
    info.update(targets=requested,
        next="In confirm_design supply module_notes by target id. Link a real relation, specify place and route. Add missing checks or relations now. Explain any false match.")
    return info


def bind(w,data,notes):
    """The designer owns the actions. Validate their physical anchor and preserve missing evidence."""
    from .review_intent import nonempty
    graph=data["circuit"]
    required=targets(w,graph)
    members={m["id"]:m["refs"] for m in graph["modules"]}
    if notes is None:notes={}
    if not isinstance(notes,dict) or set(notes)-members.keys():
        raise ValueError("Use module_notes keyed by declared module ids")
    missing=required.keys()-notes.keys()
    if missing:
        raise ValueError("Complete module_notes for "+str(sorted(missing))+
                         ". Each needs {relation,place,route}, {covered:method,why} or {unknown:reason}.")
    cards,_=guides.library(w)
    bound={}
    cited={c["ref"] for c in data["citations"]}
    devices=set(candidates(w))
    for mid,item in notes.items():
        if not isinstance(item,dict):raise ValueError("Use an object for "+mid)
        if set(item)=={"covered","why"} and item["covered"] in cards:
            bound[mid]=dict(method=item["covered"],why=nonempty(item["why"]))
            continue
        if set(item)=={"unknown"}:
            bound[mid]=dict(unknown=nonempty(item["unknown"]))
            continue
        if set(item)-{"priority"}!={"relation","place","route"}:
            raise ValueError("Expected relation, place and route for "+mid)
        key=nonempty(item["relation"])
        rel=graph["relations"].get(key)
        refs=set(required.get(mid,members[mid]))
        if not rel or not any(pin.rsplit(".",1)[0] in refs for pair in rel["links"] for pin in pair):
            raise ValueError("Link a relationship touching an identified terminal of "+mid)
        priority=item.get("priority",[])
        if not isinstance(priority,list) or any(net not in rel["nets"] for net in priority):
            raise ValueError("Module priority must name nets on the selected relationship")
        bound[mid]=dict(relation=key,place=nonempty(item["place"]),route=nonempty(item["route"]),
                        priority=priority,basis=rel["basis"],verify=rel["verify"],risk=rel["failure"])
        missing_reads=sorted((refs & devices)-cited)
        if missing_reads:bound[mid]["uncited_devices"]=missing_reads
    if bound:data["module_notes"]=bound
    return any("unknown" in v or v.get("uncited_devices") or v.get("basis")=="assumption" for v in bound.values())


def observations(data,report,checks=()):
    """Show the chosen intervention beside actual contacts, without scoring prose."""
    from .review_impact import legs
    rows=report["measurements"]["rows"]
    results={}
    for mid,note in data.get("module_notes",{}).items():
        if "relation" not in note:continue
        row=rows[note["relation"]]
        result=dict(**note,links=row["links"],pad_legs_mm=legs(row,"pad"))
        relation=data["circuit"]["relations"][note["relation"]]
        matched={c["id"] for c in data["checks"] if c.get("net") in relation["nets"]
                 or any({c.get("a"),c.get("b")}==set(pair) for pair in row["links"])}
        if checks:result["checks"]={c["id"]:c["outcome"] for c in checks if c["id"] in matched}
        if report["metric"]=="copper_mm":
            result["copper_legs_mm"]=legs(row)
        results[mid]=result
    return results
