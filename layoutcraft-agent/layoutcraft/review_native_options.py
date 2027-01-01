"""One shared branch for local redesign and conflicts between functional groups."""
import json
import math
import os
import time
from tempfile import NamedTemporaryFile
from .project import digest, sha
from .review_native_project import PCB
from .review_native_intent import meaningful, inspect_board


ELECTRICAL = """先看整板，按实际工况追激励、负载、回流和参考。用原理图参数区分同类件和接口各脚的职责，核对信号和电流怎样随状态变化。改前预测哪条功能链得益、谁会受损和什么证据会推翻预期。改后核对实际器件、所有受影响引脚及共用通道，用失效后果决定取舍。共网不证明共阻抗，投影、跨面和直流估算不能代替实测，缺证保留未知。"""
COMPARE = """同一工况下整板哪稿更好？忽略先后、工时和作者。先独立找反例，核对后可改判。落选稿的优势哪些能离开原位置、共享器件和边界条件仍成立？可兼得就以任一存稿为底实际试做，重建关系而非照搬坐标。不能兼得或无实质影响可直接选稿。"""
TRIAL = """用已恢复的基稿按你的提案实际试做。检查来源稿的成立条件和共享器件，可只改一个器件。保留锁定项，存 input.kicad_pcb。在 design.md 记下实际修复、连带退化和未证项。"""


def geometry_key(row):
    return digest([row.get(k) for k in ("poses","copper","outline","layers")])


def impact(base, row):
    """Read actual terminal fan-out. Include untouched peers, even outside A's named paths."""
    moved = sorted(r for r in base["poses"].keys() | row["poses"].keys()
                   if base["poses"].get(r) != row["poses"].get(r))
    def terminals(board):
        nets = {}
        for pin, contacts in board.get("pin_contacts", {}).items():
            for pad in contacts:
                if pad["net"]:
                    nets.setdefault(pad["net"], []).append(dict(pin=pad.get("endpoint", pin),
                        layers=pad["layers"], at_nm=pad.get("at")))
        return nets
    a, b = terminals(base), terminals(row)
    touched = {c["net"] for board in (base, row) for p, group in board.get("pin_contacts", {}).items()
               if p.rsplit(".", 1)[0] in moved for c in group if c["net"]}
    def common(entries):
        return sorted(set.intersection(*(set(p["layers"]) for p in entries))) if entries else None
    return dict(base=base["version"], candidate=row["version"], moved=moved, contacts_available=bool(a and b),
                affected={n:dict(before=a.get(n, []), after=b.get(n, []),
                                 common_before=common(a.get(n)), common_after=common(b.get(n)))
                          for n in sorted(touched)})


class Candidates:
    """Both workflows keep the same immutable inputs, choice, trial and rollback boundary."""
    def __init__(self, watcher):
        self.w = watcher
        self.rows = {}
        self.history = watcher.info["iterations"] = []

    def verify(self, expected):
        board = self.w.work / PCB
        if board.is_symlink() or not board.is_file() or sha(board) != expected:
            raise ValueError("CHANGED_DURING_CHOICE")
        for v, row in self.rows.items():
            src = self.w.out / "versions" / v / PCB
            if (row["version"] != v or self.w.info["versions"].get(v) != row["hash"]
                    or src.is_symlink() or sha(src) != row["hash"]):
                raise ValueError("CANDIDATE_CHANGED")

    def activate(self, version, expected):
        """Only the host restores. Capture and re-read the exact bytes, including rollback."""
        self.verify(expected)
        row = self.rows[version]
        if row.get("joint_process"):
            for folder in (self.w.out/"versions"/version, self.w.work):
                profile=folder/"input.kicad_pro"
                if (profile.is_symlink() or not profile.is_file() or sha(profile)!=row["joint_process"]
                        or (folder/"input.kicad_dru").exists()):
                    raise ValueError("ROUTE_PROCESS_CHANGED")
        board = self.w.work / PCB
        if expected != row["hash"]:
            with NamedTemporaryFile(dir=board.parent, delete=False) as temp:
                temp.write((self.w.out / "versions" / version / PCB).read_bytes())
            try:
                if sha(temp.name) != row["hash"] or sha(board) != expected:
                    raise ValueError("CHANGED_DURING_RESTORE")
                os.replace(temp.name, board)
            finally:
                if os.path.exists(temp.name):
                    os.unlink(temp.name)
            self.w.sample()
            self.w.pool.submit(lambda: None).result()
        self.verify(row["hash"])
        return row

    def select(self, version, expected, why):
        row = self.activate(version, expected)
        self.w.info["selected_candidate"] = dict(version=version, hash=row["hash"], why=why)
        return row

    def begin(self, version, expected, sources, prediction, focus):
        if any(v not in self.rows for v in sources.values()):
            raise ValueError("UNKNOWN_SOURCE")
        if sources and self.fused:
            raise ValueError("FUSION_ALREADY_TRIED")
        base = self.activate(version, expected)
        self.history.append(dict(base=version, base_hash=base["hash"], sources=sources,
                                 source_hashes={k:self.rows[v]["hash"] for k,v in sources.items()},
                                 prediction=prediction, focus=focus, benefit="UNVERIFIED"))
        return base

    @property
    def fused(self):
        return any(i["sources"] for i in self.history)

    def observe(self, base, trial, effect=None):
        event = self.history[-1]
        if event["base_hash"] != base["hash"]:
            raise ValueError("TRIAL_BASE_MISMATCH")
        repeated = any(geometry_key(c) == geometry_key(trial) for c in self.rows.values())
        event.update(version=trial["version"], hash=trial["hash"], seen_before=repeated,
                     impact=effect if effect is not None else impact(base, trial))
        return event

    def fresh(self, a, b):
        """One optional independent look. No intent, notes, scores, chronology or previous votes."""
        w = self.w
        if not w.info.get("fresh_review") or "fresh_result" in w.info:
            return None
        from .review_native_peer import compare_boards
        scope = {k:w.info[k] for k in ("basis","facts","circuit","versions")}
        now = time.time()
        if w.deadline - now < 16:
            w.info["fresh_result"] = dict(status="UNVERIFIED", error="INSUFFICIENT_BUDGET")
            return None
        w.used += 1
        # Give the optional reviewer a deadline halfway through the remaining design budget.
        result = compare_boards(w.out, scope, (a,b), w.model, now + (w.deadline-now)/2)
        w.info["fresh_result"] = result
        if result.get("status") != "ADVISORY":
            return None
        sides, answer = result["sides"], result["answer"]
        if {r["version"]:r["hash"] for r in sides.values()} != {r["version"]:r["hash"] for r in (a,b)}:
            result.update(status="UNVERIFIED",error="REVIEW_MAPPING_CHANGED")
            return None
        # Never present B's random X/Y as the designer's X/Y.
        choice = answer["choice"]
        return dict(status="ADVISORY", by_version={v["version"]:dict(hash=v["hash"],note=answer[k])
                    for k,v in sides.items()}, recommendation=sides[choice]["version"] if choice in sides else choice,
                    judgment=answer["judgment"], reviewer_labels={k:v["version"] for k,v in sides.items()})


def outlook(answer, row, intent):
    """A's assessment before the host returns this milestone's measurements."""
    for line in reversed(answer.splitlines()):
        if not line.strip().startswith("@look "):continue
        try:
            note=json.loads(line.strip()[6:])
            keys=("idea","challenge","alternative")
            if not isinstance(note,dict) or not all(meaningful(note.get(k)) for k in keys):continue
            refs=note.get("refs",[])
            protect=note.get("protect",[])
            if not isinstance(refs,list) or not isinstance(protect,list):continue
            if not set(refs)<=row["poses"].keys() or not set(protect)<=intent["paths"].keys():continue
            return dict({k:note[k] for k in keys},refs=sorted(set(refs)),protect=sorted(set(protect)))
        except (ValueError,TypeError,RecursionError):
            continue


def path_view(observed):
    """Absolute evidence for all versions under one set of claims. No path scoring."""
    def leg(item):
        return {k:item[k] for k in ("pins","net","gap","pad_mm","mm_mohm") if k in item}
    return {name:dict(poses=p["poses"],contacts_hash=digest(p.get("contacts",{})),
                      forward=[leg(t) for t in p["forward"]],
                      returns=[leg(t) for t in p["returns"]])
            for name,p in observed["paths"].items()}


def tradeoffs(intent, row, evidence, base):
    """Group measured legs by use case, including apparently untouched paths sharing a net."""
    modules=intent["plan"].get("modules",{})
    groups={n:set(refs) for n,refs in modules.items()}
    current=set(row.get("open_nets",[]))
    prior=set(base.get("open_nets",[])) if base else set()
    affected={}
    paths={}
    for name,p in evidence["paths"].items():
        change=p.get("change",{})
        refs=set(p["poses"])
        item=dict(modules=sorted(n for n,r in groups.items() if refs & r),
                  relative_change=relative_change(base,row,refs) if base and len(refs)>1 else None,
                  when=p["intent"]["when"],risk=p["intent"]["risk"],
                  prediction=p["intent"].get("place"), falsifier=p["intent"].get("unless"),
                  moved=change.get("affected_moved",[]),changed_nets=change.get("changed_nets",[]),
                  forward=[],returns=[],reference=p["intent"]["reference"],
                  unknown=intent["plan"]["paths"][name].get("unknown"))
        paths[name]=item
        for side in ("forward","returns"):
            for leg in p[side]:
                net=leg.get("net")
                if net:affected.setdefault(net,[]).append(name)
                fact=dict(pins=leg["pins"],net=net,mm_mohm=leg.get("mm_mohm",{}))
                if leg.get("gap") or net in current:
                    fact["gap"]=leg.get("gap","OPEN_NET")
                elif net in prior or change.get("remapped_contacts") or change.get("affected"):
                    fact["delta"]="UNVERIFIED"
                elif leg.get("delta_mm_mohm"):
                    fact["delta"]=leg["delta_mm_mohm"]
                item[side].append(fact)
    moved={r for r in row["poses"].keys()|base["poses"].keys()
           if row["poses"].get(r)!=base["poses"].get(r)} if base else set()
    # Consider all physical pins on a moved device, including pins omitted from the chosen path.
    touched={}
    for board in (base,row):
        if not board:continue
        for pin,contacts in board.get("pin_contacts",{}).items():
            if pin.rsplit(".",1)[0] in moved:
                for c in contacts:
                    if c["net"]:touched.setdefault(c["net"],set()).add(pin)
    for name,p in paths.items():
        legs=p["forward"]+p["returns"]
        pins={pin for leg in legs for pin in leg["pins"]}
        p["open_or_missing"]=[leg["pins"] for leg in legs if leg.get("gap")]
        p["other_moved_pins"]={net:sorted(touched[net]-pins) for net in p["changed_nets"]
                               if net in touched and touched[net]-pins}
        p["check_alongside"]=[n for n,q in evidence["paths"].items() if n!=name and
                              set(p["moved"]) & q["poses"].keys()]
    untracked=moved-{r for p in evidence["paths"].values() for r in p["poses"]}
    return dict(base=base["version"] if base else None,diagnostic_only=not qualified(row),
                revisit=[n for n,p in paths.items() if p["check_alongside"] or p["other_moved_pins"] or p["open_or_missing"]
                         or (p["changed_nets"] and not p["moved"])],
                moved_outside_paths=sorted(untracked),
                base_diagnostic_only=not qualified(base) if base else None,
                newly_open=sorted(current-prior) if base else None,
                no_longer_open=sorted(prior-current) if base else None,
                shared_nets={k:sorted(set(v)) for k,v in affected.items() if len(set(v))>1},
                paths=paths)


def review_paths(evidence):
    """Full scan across history. It is not a request to rewrite every comparison."""
    facts = evidence["tradeoffs"]
    paths = facts["paths"]
    focus = set(facts["revisit"])
    differences = evidence["path_differences"]
    if not differences or any(diff.get("gap") or diff.get("changed_nets") is None
                              for diff in differences.values()):
        return sorted(paths)
    nets = set(evidence.get("impact", {}).get("affected", {}))
    for diff in differences.values():
        focus.update(diff["paths"])
        nets.update(diff["changed_nets"])
    for name, p in paths.items():
        if (p["moved"] or p["open_or_missing"] or p["unknown"] or p["changed_nets"]
                or any(t["net"] in nets for t in p["forward"] + p["returns"])):
            focus.add(name)
    return sorted(focus)


def decision_scope(evidence, other, impact, protected):
    """Compare two snapshots. Preserve indirect risks separately from real endpoint changes."""
    paths=evidence["tradeoffs"]["paths"]
    diff=evidence["path_differences"].get(other,{})
    scope=dict(versus=other,individual=sorted(paths),related=[],unchanged=[])
    if diff.get("gap") or diff.get("stack_changed") or diff.get("changed_nets") is None:return scope
    if impact.get("moved") and not impact.get("contacts_available"):return scope
    direct=set(diff["paths"]) | (set(protected) & paths.keys())
    affected=set(impact.get("affected",{}))
    changed=set(diff["changed_nets"])
    affected.update(changed-evidence["tradeoffs"]["shared_nets"].keys())
    related=set()
    for name,p in paths.items():
        nets={leg["net"] for leg in p["forward"]+p["returns"] if leg.get("net")}
        if nets & affected:
            direct.add(name)
        elif nets & changed or p["open_or_missing"] or p["unknown"]:
            # Equal readings on a shared plane do not prove unchanged current distribution.
            related.add(name)
    scope.update(individual=sorted(direct),related=sorted(related-direct),
                 unchanged=sorted(paths.keys()-direct-related))
    return scope


def path_reply(scope, vote, name):
    """Never turn missing or expressly uncertain individual answers into group evidence."""
    replies=vote.get("paths",{})
    if not isinstance(replies,dict):return "paths",None
    if name not in replies and name not in scope.get("individual",()):
        for key in ("related","unchanged"):
            if name in scope.get(key,()):return key,vote.get(key)
    return "paths",replies.get(name)


def reconsider(evidence):
    """Signals for one design question, never votes or hard electrical limits."""
    facts=evidence["tradeoffs"]
    base=facts["base"]
    reasons=[]
    for run in evidence.get("routing",{}).values():
        for item in run.get("history",[]):
            if not item.get("version"):continue
            extra=item["impact"]
            if run.get("earlier_intent") or extra["untraced_nets"] or extra["untraced_pins"]:
                reasons.append(dict(route=item["version"],untraced_nets=extra["untraced_nets"],
                    question="按当前意图复查 routing 中涉及的其余引脚、铜面和未覆盖网络，是否把代价转给其他功能？"))
    if not base or base==evidence["version"]:return reasons
    changed_faces=[net for net,side in evidence.get("impact",{}).get("affected",{}).items()
                   if side["common_before"]!=side["common_after"]]
    if changed_faces:reasons.append(dict(pad_layers_changed=changed_faces,
        question="哪些工况的供回、参考端或受扰端实际改变？焊盘同面不保证布线同面。"))
    alternative=evidence.get("contrast",{})
    if alternative.get("planned_change") is False:
        reasons.append("原设想指定的器件相对布局未变。检查后来的方案是否解决了最初的使用风险，原判断可以有依据地撤回。")
    elif alternative.get("different_wording") is False or (
            alternative.get("relative_change") and facts["paths"] and not alternative["changed_paths"]):
        reasons.append("核对两稿的实际取舍。原关键关系中是否真的试过不同摆法，或仅改了模块间的位置？")
    if facts["newly_open"] and facts["no_longer_open"]:reasons.append("断网在不同路径间转移")
    up,down=set(),set()
    for name,path in facts["paths"].items():
        for leg in path["forward"]+path["returns"]:
            delta=leg.get("delta")
            if isinstance(delta,dict):
                for _,resistance in delta.values():
                    if resistance>0:up.add(name)
                    if resistance<0:down.add(name)
    if up and down and len(up|down)>1:
        reasons.append(dict(mohm_up=sorted(up),mohm_down=sorted(down)))
    sim=evidence.get("simulation") or {}
    if base in sim.get("unmatched_previous",{}):reasons.append("丢失原来的可比端口")
    for probe in sim.get("ports",[]):
        pair=probe.get("versus",{}).get(base)
        if not isinstance(pair,dict):continue
        shift=pair.get("delta_abs_ground_ir_uv")
        if (shift or 0)>0 or any(d>0 for k in ("droop_mv","overshoot_mv") for d in pair["delta"][k]):
            reasons.append(dict(port=probe["port"],delta=pair["delta"],delta_abs_ground_ir_uv=shift))
        if pair.get("previous_ground_ir_uv") is not None and shift is None:
            reasons.append(dict(lost_reference=probe["sense_pair"]))
    return reasons


def source_scope(intent,key):
    """A whole relationship, or just one part and the peers on its declared legs."""
    if key in intent["paths"]:return intent["paths"][key]["refs"]
    refs=set()
    for path in intent["paths"].values():
        for pair in path["legs"]+path["returns"]:
            ends={pin.rsplit(".",1)[0] for pin in pair}
            if key in ends:refs.update(ends)
    if not refs and key in intent.get("plan",{}).get("parts",{}):refs.add(key)
    return sorted(refs)


def local_evidence(paths,key):
    if key in paths:return paths[key]
    rows={}
    for name,path in paths.items():
        legs={side:[leg for leg in path[side] if any(k.rsplit(".",1)[0]==key for k in leg["pins"])]
              for side in ("forward","returns")}
        if any(legs.values()):rows[name]=dict(legs,when=path["when"],risk=path["risk"])
    return rows


def inheritance(out, intent, candidates, sources, child=None):
    """Show A the donors, then independently read the trial against each donor under one intent."""
    result={}
    for version in sorted(set(sources.values())):
        donor,observed=inspect_board(out,version,intent)
        if donor["hash"]!=candidates[version]["hash"]:raise ValueError("Changed donor")
        source_paths=tradeoffs(intent,donor,observed,None)["paths"]
        if child:
            actual,observed=inspect_board(out,child["version"],intent,donor)
            if actual["hash"]!=child["hash"]:raise ValueError("Changed trial")
            measured=tradeoffs(intent,child,observed,donor)["paths"]
        for name,v in sources.items():
            if v!=version:continue
            refs=source_scope(intent,name)
            if not refs or not set(refs)<=donor["poses"].keys():raise ValueError("Missing source parts")
            poses={r:donor["poses"].get(r) for r in refs}
            item=dict(source=v,board=v+".kicad_pcb",hash=donor["hash"],source_poses=poses,
                      source_qualified=bool(qualified(donor)),source_path=local_evidence(source_paths,name))
            if child:
                item["actual_path"]=local_evidence(measured,name)
                item["actual_poses"]={r:child["poses"].get(r) for r in refs}
                if (len(refs)>=2 and donor["poses"].keys()==child["poses"].keys()
                        and set(refs)<=donor["poses"].keys()):
                    item["same_relative_layout"]=not relative_change(donor,child,refs)
                item["benefit"]="UNVERIFIED"
            result[name]=item
    for key,item in result.items():
        item["shared_anchors"]=sorted({r for other in result.values() if other["source"]!=item["source"]
                                       for r in item["source_poses"].keys() & other["source_poses"].keys()})
    return result


def feedback(intent, row, report, answer, look=None):
    """Preserve who identified each conflict. A module map is a hypothesis, not a placement lock."""
    plan = intent["plan"]
    modules = plan.get("modules") or {"board": sorted(row["poses"])}
    groups = {name:set(refs) & row["poses"].keys() for name,refs in modules.items()}
    focus = {r for p in intent["paths"].values() for r in p["refs"]}
    conflicts = []

    def add(source, refs, issue):
        touched = sorted(name for name,members in groups.items() if members & refs)
        if refs and meaningful(issue):
            conflicts.append(dict(source=source,refs=sorted(refs),modules=touched,issue=issue))

    for line in answer.splitlines():
        if not line.strip().startswith("@conflict "):continue
        try:
            item = json.loads(line.strip()[10:])
            refs = set(item["refs"])
            if refs <= row["poses"].keys():add("A",refs,item["issue"])
        except (ValueError,KeyError,TypeError):continue
    if look:add("whole_board",set(look["refs"]),look["challenge"])
    for finding in report.get("findings",[]):
        refs = {pin.rsplit(".",1)[0] for pin in finding["pins"]}
        add("B",refs & row["poses"].keys(),finding["risk"])
    for entry in row.get("open_links",[]):
        add("KiCad",set(entry["refs"]),entry["detail"])
    related = {m for c in conflicts if len(c["modules"])>1 for m in c["modules"]}
    targets = {r for c in conflicts if c["source"]!="whole_board" and len(c["modules"])>1 for r in c["refs"]}
    if len(targets)<2:targets=focus
    if len(targets)<2:targets=set(row["poses"])
    return dict(base=row["version"],modules=modules,conflicts=conflicts,hypothesis=look,
                affected=sorted(related),focus=sorted(targets),key_refs=sorted(focus | targets),
                protect=list(intent["paths"]))


def contrast(branch, look, base, row, facts):
    """A changed explanation and a changed placement are separate observations."""
    original=branch.get("hypothesis") or {}
    later=look or {}
    proposed=original.get("refs",[])
    # Naming an unrelated pair cannot replace an actual change in the design focus.
    focus=branch.get("key_refs",branch["focus"])
    scope=proposed if len(proposed)>=2 and set(proposed)&set(focus) else focus
    planned_change=relative_change(base,row,proposed) if len(proposed)>=2 else None
    changed_paths=[k for k,p in facts["paths"].items() if p["relative_change"]]
    changed_focus=relative_change(base,row,focus)
    changed=changed_focus and relative_change(base,row,scope)
    actual=later.get("refs",[])
    if len(actual)>=2 and not changed and set(actual)&set(focus):
        scope=actual
        changed=changed_focus and relative_change(base,row,scope)
    ideas=[item.get("idea") for item in (original,later)]
    different=None
    if all(ideas):different=len({"".join(s.casefold().split()) for s in ideas})==2
    protected=set(original.get("protect",[])) | set(later.get("protect",[]))
    return dict(ideas=ideas,original_challenge=original.get("challenge"),proposed=original.get("alternative"),
                planned_refs=proposed,planned_change=planned_change,focus=scope,focus_changed=changed_focus,
                changed_paths=changed_paths,
                different_wording=different,relative_change=changed,
                revisit=sorted(protected | set(facts["revisit"])),
                hypothesis_effect="UNVERIFIED")


def relative_change(base, trial, focus):
    """Compare positions in a component's local frame. Ignore rigid rotation/translation."""
    a,b=base["poses"],trial["poses"]
    refs=sorted(set(focus) & a.keys() & b.keys())
    if len(refs)<2 or a.keys()!=b.keys():return False
    def local(poses):
        x,y,ang,_=poses[refs[0]]
        t=math.radians(ang)
        c,s=math.cos(t),math.sin(t)
        for ref in refs:
            u,v,q,side=poses[ref]
            yield ((u-x)*c-(v-y)*s,(u-x)*s+(v-y)*c,(q-ang)%360,side)
    return any(math.hypot(x-u,y-v)>.001 or abs(math.remainder(p-q,360))>.001 or f!=g
               for (x,y,p,f),(u,v,q,g) in zip(local(a),local(b)))


def board_status(row):
    return {k:row.get(k) for k in ("hard_native","errors","open","parity","warnings","locks","open_nets","tracks")}


def qualified(row):
    return row.get("hard_native")==0 and row.get("parity_checked") and not row.get("locks")


def check_locks(row, spec):
    """Compare component anchors in KiCad coordinates and the actual board polygon."""
    gaps=[]
    tol=spec.get("tolerance_mm",0.01)
    for r,(x,y,a,z) in spec.get("fixed",{}).items():
        p=row["poses"].get(r)
        if (not p or math.dist(p[:2],(x,y))>tol or
                abs(math.remainder(p[2]-a,360))>.001 or p[3]!=z):gaps.append(r)
    if spec.get("copper_layers") and len(row["layers"])!=spec["copper_layers"]:gaps.append("layers")
    if "circle" in spec:
        from shapely.geometry import Polygon,Point
        x,y,r=spec["circle"]
        outline=row.get("border",[])
        if len(outline)!=1 or len(outline[0])!=1:gaps.append("outline")
        else:
            poly=Polygon([(u/1e6,v/1e6) for u,v in outline[0][0]])
            if not poly.is_valid or poly.boundary.hausdorff_distance(Point(x,y).buffer(r,256).boundary)>tol:
                gaps.append("outline")
    return gaps
