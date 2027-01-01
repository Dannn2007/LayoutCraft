"""Project-mode engineering evidence. Facts first, editable hypotheses stay with A."""
from collections import defaultdict
from pathlib import Path
import json
import re
import shutil
import tempfile

from .dependencies import aliases, sheets
from .project import CLI, digest, execute, load_netlist, save, sha
from .review_terminals import associations, role
from .review_native_measure import physical_changes


def extract(out, facts):
    """Read the immutable staged copy before starting A. Never import a previous PCB."""
    with tempfile.NamedTemporaryFile(suffix=".xml",prefix="lc-circuit-") as tmp:
        root = out / "input.kicad_sch"
        if sha(root) != facts["schematic"] or sheets(root)!=facts["sheets"]:
            raise ValueError("Changed schematic")
        xml = Path(tmp.name)
        execute([CLI, "sch", "export", "netlist", "--format", "kicadxml",
                 "-o", str(xml), str(root)], timeout=30)
        items, nets = load_netlist(xml)
        mapping = aliases(xml, nets)
    return items, nets, mapping


def prepare(out, shared, info):
    """The neutral index is available to both readers. Suggestions never go to B."""
    try:
        items, nets, mapping = extract(out, info["facts"])
        circuit = dict(source=info["facts"]["schematic"], status="EXPORTED",
                       parts={r:{k:p[k] for k in ("value","fp","mpn","manufacturer","datasheet","dnp","pins","functions") if k in p}
                              for r,p in items.items()},
                       nets={n:[r+"."+k for r,k in nodes] for n,nodes in nets.items()},
                       pcb_aliases=mapping)
    except Exception as exc:
        circuit = dict(status="UNVERIFIED", reason=type(exc).__name__, parts={}, nets={})
        items, nets = {}, {}
    save(out/"circuit.json", circuit)
    shutil.copyfile(out/"circuit.json", shared/"circuit.json")
    info["circuit"] = dict(status=circuit["status"], checksum=sha(out/"circuit.json"))
    try:
        context = hypotheses(items, nets)
    except Exception as exc:
        context = dict(status="UNVERIFIED", reason=type(exc).__name__)
    save(out/"roles.json", context)
    return circuit, context


def hypotheses(items, nets):
    """Group for comparison, never assign purpose, load, current direction or rank."""
    from .circuits import inspect
    from .review_knowledge import PARTS, REFERENCES
    active = {r:p for r,p in items.items() if not p.get("dnp")}
    links = {n:[(r,k) for r,k in nodes if r in active] for n,nodes in nets.items()}
    kinds = {r+"."+k:role(p,k) for r,p in active.items() for k in p["pins"]}
    groups, parallel, ports, sources = defaultdict(list), defaultdict(list), {}, {}
    for r,p in active.items():
        family = re.sub(r"\d+[A-Za-z]*$", "", r)
        groups[family].append(r)
        if len(p["pins"]) == 2:
            parallel[tuple(sorted(p["pins"].values()))].append(r)
        if family.upper() in ("J","P","CN","CON","X") or re.search(
                "connector|terminalblock|pinheader|pinsocket",p["fp"],re.I):
            ports[r] = {r+"."+k:n for k,n in p["pins"].items()}
        for stem,(_,guide) in PARTS.items():
            if any(p.get(k,"").strip().lower().startswith(stem) for k in ("mpn","value")):
                sources[r] = [REFERENCES[q] for q in (stem,guide) if q in REFERENCES]
    # A connector may have four uninformative pin names. Keep its terminal identity
    # and point to every named function on the net, including separate return pins.
    named = {n:{r+"."+k:kinds[r+"."+k] for r,k in nodes if kinds[r+"."+k] != "unknown"}
             for n,nodes in links.items()}
    # Reuse topology recognition, discard policy weights and suggested ordering.
    design = dict(items=active, nets=links, causal=True)
    try:
        bundle = inspect(design)
    except (ValueError,IndexError,KeyError,TypeError) as exc:
        bundle = dict(intents=[],open_items=["UNVERIFIED "+type(exc).__name__])
    duties = [{**{k:item[k] for k in ("kind","owner","title","review","quiet","noisy")},
               "legs":[link["pads"] for link in item["links"]]} for item in bundle["intents"]]
    return dict(status="HYPOTHESES_ONLY" if active else "UNVERIFIED",
                pin_hints=kinds, named_endpoints=named,
                ports=ports, possible_duties=duties, ambiguities=bundle["open_items"], references=sources,
                same_family=[v for v in groups.values() if len(v)>1],
                same_two_nets=[v for v in parallel.values() if len(v)>1],
                possible_legs=list(associations(design)),
                source_leads={r:p["datasheet"] for r,p in active.items()
                              if p.get("datasheet","").startswith("https://")})


def contact_index(pads):
    """One mesh endpoint per physical copper pad, including back-only SMDs."""
    groups = defaultdict(list)
    for i,p in enumerate(pads):
        layers = sorted(z for z,shape in p["shapes"].items() if shape)
        if not p["pin"] or not layers:
            continue
        groups[p["ref"]+"."+p["pin"]].append(
            dict(id="pads/"+str(i), uuid=p.get("id",""), at=p["at"], layers=layers, net=p["net"]))
    for key,group in groups.items():
        group.sort(key=lambda c:(c["uuid"], c["at"], c["layers"], c["id"]))
        for i,c in enumerate(group,1):
            c["endpoint"] = key + ("#"+str(i) if len(group)>1 else "")
    return dict(groups)


def evidence(circuit, context, row):
    """Link physical contacts to the original pin, with explicit gaps even on a draft."""
    pads = row.get("pin_contacts", {})
    pins, gaps = {}, {}
    for ref,p in circuit["parts"].items():
        for k,n in p["pins"].items():
            key = ref+"."+k
            group = pads.get(key, [])
            pins[key] = dict(net=n, function=p["functions"].get(k), dnp=p.get("dnp",False),
                             contacts=group)
            if not group:
                gaps[key] = "PAD_NOT_FOUND"
            elif any(not c["layers"] or c["net"] not in (n,circuit["pcb_aliases"].get(n,n)) for c in group):
                gaps[key] = "CHECK_NET_OR_COPPER"
    for key in pads.keys()-pins.keys():
        gaps[key] = "NOT_IN_EXPORTED_PINS"
    index = dict(hash=row["hash"], source=circuit["status"], units="nm", pins=pins, gaps=gaps)
    index["possible_paths"] = [trace(index, row, legs) for legs in context.get("possible_legs",())]
    index["possible_duties"] = [dict(owner=d["owner"],kind=d["kind"],legs=trace(index,row,d["legs"]))
                                for d in context.get("possible_duties",())]
    index["port_peers"] = {p:[q for q in circuit["nets"][net] if q!=p] for port in
                           context.get("ports",{}).values() for p,net in port.items()}
    return index


def trace(index, row, legs):
    """Per-leg proxies, never infer a circuit through a device or sum parallel paths."""
    result = []
    for left,right in legs:
        item = dict(pins=[left,right])
        result.append(item)
        a,b = (index["pins"].get(k) for k in (left,right))
        if not a or not b or left == right or a["net"] != b["net"]:
            item["gap"] = "CHECK_SCHEMATIC_PAIR"
        elif a["dnp"] or b["dnp"]:
            item["gap"] = "DNP"
        elif left in index["gaps"] or right in index["gaps"]:
            item["gap"] = "CHECK_CONTACTS"
        else:
            item["net"] = a["net"]
            item["mm_mohm"] = {}
            for x in a["contacts"]:
                for y in b["contacts"]:
                    l,r = x["endpoint"],y["endpoint"]
                    data = row.get("mm_mohm",{})
                    value = data.get(l+"~"+r,data.get(r+"~"+l))
                    item["mm_mohm"][l+"~"+r] = value
                    if value is None:
                        item["gap"] = "NO_COPPER_MEASUREMENT"
    return result


def observe_layout(history, row):
    """Distinct copper versions with identical relative poses, even across branches."""
    poses = row.get("poses", {})
    if len(poses) < 2 or not row.get("copper"):
        return {}
    x,y = poses[min(poses)][:2]
    key = digest({r:[round(a-x,4),round(b-y,4),*rest] for r,(a,b,*rest) in poses.items()})
    variants = history.setdefault(key, {})
    variants.setdefault(row["copper"], row["version"])
    return dict(first=next(iter(variants.values())), distinct_copper=len(variants),
                reconsider="SAME_PLACEMENT_NEW_COPPER" if len(variants)>1 else None)


def cases(text, current, index, get_version, reviews):
    """Optional @case lines from A. Never execute notes or trust claims about board edits."""
    import re
    result = []
    known = {f["id"]:review for review in reviews for f in review.get("findings", [])
             if isinstance(f,dict) and "id" in f}
    for number,line in enumerate(text.splitlines(),1):
        if not line.startswith("@case "):
            continue
        entry = dict(line=number, benefit="UNVERIFIED")
        result.append(entry)
        try:
            case = json.loads(line[6:])
            if not isinstance(case,dict) or not all(isinstance(case.get(k),str) and case[k].strip()
                    for k in ("when","duty","risk","unless")):
                raise ValueError()
            legs = case.get("legs", [])
            if not isinstance(legs,list) or not all(isinstance(pair,list) and len(pair)==2 and
                    all(isinstance(p,str) and p for p in pair) for pair in legs):
                raise ValueError()
            entry["when"],entry["duty"] = case["when"],case["duty"]
            entry["risk"],entry["unless"] = case["risk"],case["unless"]
            focus = {p for pair in legs for p in pair}
            baseline = None
            for field in ("base","trial","on"):
                if field not in case:
                    continue
                version = case[field]
                if not isinstance(version,str) or not re.fullmatch(r"V[0-9]{3,}",version):
                    raise ValueError()
                row, pins = get_version(version)
                if row["version"] != version or row["hash"] != pins["hash"]:
                    raise ValueError()
                if field=="base":
                    baseline = row
                entry[field] = dict(version=version,hash=row["hash"],legs=trace(pins,row,legs),
                                    hard_native=row.get("hard_native"))
                if field=="trial" and baseline:
                    entry["trial_change"] = physical_changes(baseline,row,focus)
            entry["current"] = trace(index,current,legs)
            gaps = [leg for leg in entry["current"] if "gap" in leg]
            if baseline:
                entry["change"] = physical_changes(baseline,current,focus)
            issue = case.get("issue")
            if issue:
                if not isinstance(issue,str) or issue not in known or not baseline or known[issue]["hash"]!=baseline["hash"]:
                    entry["gap"] = "UNKNOWN_ISSUE_OR_BASE"
                    continue
                entry["issue"] = issue
            choice = case.get("decision")
            if choice is None:
                continue
            if choice not in ("keep","adopt","rollback","stop","block"):
                raise ValueError()
            if entry.get("on",{}).get("hash") != current["hash"]:
                entry["gap"] = "RECHECK_ON_SELECTED_BOARD"
                continue
            if choice=="block":
                entry["declared"] = choice
                continue
            if not all(isinstance(case.get(k),str) and case[k].strip() for k in ("evidence","cost")):
                entry["gap"] = "MISSING_BASIS_OR_SIDE_EFFECTS"
                continue
            if choice in ("rollback","adopt"):
                trial = entry.get("trial",{})
                if (not baseline or not trial or trial["hash"]==baseline["hash"] or
                        current["hash"]!=(baseline["hash"] if choice=="rollback" else trial["hash"]) or
                        not int(case["base"][1:])<int(case["trial"][1:])):
                    entry["gap"] = "NO_MATCHING_BRANCH"
                    continue
                if choice=="rollback" and int(current["version"][1:])<=int(case["trial"][1:]):
                    entry["gap"] = "NO_RECAPTURE_AFTER_TRIAL"
                    continue
            if gaps or (choice=="adopt" and (entry["change"].get("remapped_contacts") or
                                            any("gap" in leg for leg in entry["base"]["legs"]))):
                entry["gap"] = "INCOMPLETE_PATH_EVIDENCE"
            entry["stated_basis"],entry["stated_cost"] = case["evidence"],case["cost"]
            entry["declared"] = choice
        except (OSError,KeyError,IndexError,TypeError,ValueError,RecursionError):
            entry["gap"] = "CHECK_NOTE_OR_SNAPSHOT"
    return result


def disposition(native, entries, reviews, review_key, enabled, complete=True, *, answer=None):
    """Engineering stop intent is distinct from native checks and from approval."""
    active = reviews.get(review_key,{}) if enabled else {}
    addressed = {e["issue"] for e in entries if e.get("issue") and e.get("declared") and not e.get("gap")}
    vote = answer or {}
    if answer is not None:
        from .review_native_intent import meaningful
        replies = vote.get("issues")
        addressed = {k for k,v in replies.items() if meaningful(v)} if isinstance(replies,dict) else set()
    open_ids = [f["id"] for f in active.get("findings",[]) if isinstance(f,dict)
                and "id" in f and f["id"] not in addressed]
    if native=="NATIVE_FAILED" or vote.get("decision")=="block" or any(e.get("declared")=="block" for e in entries):
        status = "BLOCKED"
    elif native!="NATIVE_NO_ERRORS" or not complete or any(e.get("gap") for e in entries):
        status = "EVIDENCE_GAP"
    elif enabled and (active.get("status") not in ("ADVISORY","NO_FINDINGS") or
                      active.get("returned_after_close") or not active.get("overview") or
                      (answer is not None and (not active.get("challenge") or
                       active.get("layer_access") not in ("geometry","views")))):
        status = "REVIEW_GAP"
    elif open_ids or any(not e.get("declared") for e in entries):
        status = "OPEN_QUESTIONS"
    elif entries or vote.get("decision") in ("restore","keep"):
        status = "DESIGNER_STOPPED"
    else:
        status = "NO_STRUCTURED_DECISION"
    return dict(state=status, unanswered_current=open_ids, answered=sorted(addressed),
                cases=entries, engineering="UNVERIFIED")


def closeout(info, out):
    """Re-read the branch snapshots, independently of the designer's live client."""
    from .review_native_project import PCB, read, state_key
    def get_version(name):
        folder = out/"versions"/name
        row = read(folder/"measured.json")
        pins = read(folder/"electrical.json")
        if (sha(folder/PCB)!=info["versions"][name] or row["hash"]!=info["versions"][name]
                or pins["hash"]!=row["hash"] or row["version"]!=name):
            raise ValueError("Mismatched version")
        return row,pins
    relevant = {k:r for k,r in info["reviews"].items() if info["peer"] and r.get("hash") and
                k==r.get("key")==state_key(info,r["hash"]) and r["hash"] in info["versions"].values()}
    earlier = [r for r in info.get("previous_judgments",[]) if r.get("key") in relevant]
    entries, complete = [],False
    if info["selected"]:
        try:
            current,pins = get_version(info["selected"])
            entries = cases(info["notes"], current, pins, get_version, [*earlier,*relevant.values()])
            complete = pins["source"]=="EXPORTED" and not pins["gaps"]
        except (OSError,KeyError,TypeError,ValueError):
            pass
    answer = None
    if "milestones" in info:
        from .review_native_intent import inspect_board, meaningful
        from .review_native_options import path_reply, path_view
        selection = info.get("selection",{})
        answer = selection.get("answer",{})
        intent = info.get("intent",{})
        gaps = info["flow_gaps"]
        gaps.extend(intent.get("gaps",["NO_INTENT"]))
        if not complete:gaps.append("INCOMPLETE_CONTACT_INDEX")
        if not intent.get("hash") or selection.get("intent")!=intent["hash"]:
            gaps.append("NO_BOUND_INTENT")
        if not info["board"] or selection.get("target")!=info["board"]:
            gaps.append("NO_BOUND_CHOICE")
        if answer.get("decision")=="wait":gaps.append("WAITING_FOR_EVIDENCE")
        if answer.get("decision")=="restore" and answer.get("version")!=selection.get("restored"):
            gaps.append("UNCONFIRMED_RESTORE")
        if info.get("note_error"):gaps.append("HANDOFF_UNREADABLE")
        if info["selected"] and intent.get("hash"):
            try:
                selected_row,selected = inspect_board(out,info["selected"],intent)
                if selected["hash"]!=selection.get("target"):raise ValueError("Selection changed")
                initial=info.get("first_looks",{}).get(selected["hash"])
                selected["first_look"]=initial
                selected["decision_reason"]=answer.get("why")
                scope={}
                if selection.get("comparison"):
                    source=selection["candidate"]
                    review=read(out/selection["comparison"])
                    entry=review["candidate_paths"][source]
                    scope=review.get("scope",{}).get(source,{})
                    selected["comparison"]=dict(file=selection["comparison"],candidate=source,
                                                alternatives=list(review["candidate_paths"]))
                    if (review.get("intent")!=intent.get("hash") or
                        review.get("hash")!=selection["on"] or entry["hash"]!=selected["hash"] or
                        entry.get("copper")!=selected_row.get("copper") or entry.get("paths")!=path_view(selected)):
                        gaps.append("SELECTION_EVIDENCE_CHANGED")
                if "first_looks" in info and (not initial or not initial.get("note")):
                    gaps.append("NO_WHOLE_BOARD_OBSERVATION")
                if initial and initial.get("intent")!=intent.get("hash"):
                    selected["first_look_context"]="EARLIER_INTENT"
                for pin in selected["missing_ends"]:
                    gaps.append("UNRESOLVED_BRANCH "+pin)
                for ref,item in selected["parts"].items():
                    if item["pose"] is None:gaps.append("NO_SELECTED_POSE "+ref)
                for name,observed in selected["paths"].items():
                    for leg in observed["forward"]+observed["returns"]:
                        if "gap" in leg:gaps.append(name+" "+leg["gap"]+" "+"~".join(leg["pins"]))
                    field,reason=path_reply(scope,answer,name)
                    if not meaningful(reason):
                        gaps.append("UNANSWERED_PATH "+name)
                    else:observed.update(designer_statement=reason,statement_source=field)
                save(out/"selected-evidence.json",selected)
            except (OSError,KeyError,ValueError,TypeError):
                gaps.append("SELECTED_READBACK_GAP")
        complete = complete and not gaps
    state = disposition(info["native"], entries, relevant, info["review_key"], info["peer"], complete, answer=answer)
    answered = set(state["answered"])
    prior_reports = earlier+[r for k,r in relevant.items() if k!=info["review_key"]]
    state["other_findings_to_revisit"] = sorted({
        f["id"] for r in prior_reports for f in r.get("findings",[])
        if isinstance(f,dict) and "id" in f}-answered-set(state["unanswered_current"]))
    if state["other_findings_to_revisit"] and state["state"]=="DESIGNER_STOPPED":
        state["state"] = "OPEN_QUESTIONS"
    return state
