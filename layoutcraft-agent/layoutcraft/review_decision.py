"""Small, non-binding engineering challenges. No target, board or tool action is selected here."""
from math import isfinite, sqrt

FOCUSED_PROMPT = """你是唯一设计者。用 schematic、score、research 确认用途和硬要求。复杂电路先看 simulators。用 design_brief 简述方案、模块、供回与风险，只列会改变取舍的 checks 和有区分力的探针。读布前意见后 confirm_design，遇 module_skill 按需核实和填 module_notes。
尽早 place → route。目标只是可推翻的假设。若 rethink 显示改线够不到自定目标，或反复受同一区域限制，先质疑相对位置。目标确实影响工况时，主动用 place(base=布局号) 或 rearrange(job=已布号,experiments=...) 移动或旋转功能组并微调成员，再实布对照。也可自定 copper。别为达标牺牲更重要的性能。
首个严格 PASS 自动保存。趁预算足，找一个能推翻初案的反例，检验未覆盖的端口、边沿或不同布局。用 assess(job,other) 对比真实得失，不按达标数选。可回退。最终 blind_review(job) 可自动补评估，再 review 回应 required、deliver 交卷。HOLD 仅候选。说明决定性证据和未知。"""


def focused(w):
    return (getattr(w,"manifest",{}).get("phase6") or {}).get("version",0)>=8


REVIEW = """首个 PASS 自动保留，先当作一份别人的设计。假设产品在实际使用中失败，哪一条证据最能推翻这份初案？从使用者能观察到的结果选工况、观测位置和判据。自己提出一种原理或空间关系不同的设计及其代价。先用 assess 的 challenge 记录，再测，别让已有检查项替你选问题。
能区分两种方案且值得验证时，趁早从保留版做分支、实布，用 assess(job,other) 同条件对照。如果只改铜无法改变主因，回到摆位。反例缺少依据时可以保留原案。选版做 blind_review，再 review 逐项回应 required、deliver 交卷。交代收益、副作用、未证项和改变决定的条件。HOLD 仅候选。"""
ENGINEERING_PROMPT = FOCUSED_PROMPT.rsplit("\n",1)[0]+"\n"+REVIEW


def challenges(w):
    return (getattr(w,"manifest",{}).get("phase6") or {}).get("version",0)>=9


def product_test(w,record,challenge=None):
    """Optional designer-defined falsification case, separate from the sealed contract."""
    from . import review_intent,review_choices,review_spice
    from .project import digest
    job=record["job"]
    pool=record.get("alternatives",{}).get("inventory",{})
    if job not in pool.get("eligible",[]):
        if challenge is not None:
            raise ValueError("Choose a strict original PASS for the challenge")
        return {}
    out=dict(layout_families=pool.get("families",[]),hardware="UNVERIFIED")
    if challenge is not None:
        keys={"risk","test","alternative"}
        if not isinstance(challenge,dict) or not keys<=challenge.keys()<=keys|{"probes"}:
            raise ValueError("Use challenge={risk, test, alternative, probes?}")
        for k in keys:
            review_intent.nonempty(challenge[k])
        if "probes" in challenge:
            review_spice.copper.normalize(w.source,challenge["probes"],physical=True)
        case=dict(base=job,claim=challenge,source=w.manifest["source"])
        w.event("challenge_opened",dict(case=case,proof=digest(case)))
    else:
        latest=None
        for e in review_intent.events(w):
            if e["action"]=="challenge_opened":
                latest=e["record"]
        if latest is None:
            return dict(out,status="OPEN",question="哪些使用条件还没测？先提出失效假设、能推翻它的验证和独立备选。")
        case=latest["case"]
        if (digest(case)!=latest["proof"] or case["source"]!=w.manifest["source"]
                or case["base"] not in pool["eligible"]):
            raise ValueError("Challenge record or baseline changed")
    out.update(case,proof=digest(case))
    probes=case["claim"].get("probes")
    if not probes:
        return dict(out,status="MANUAL",note="用适用的实证对照。没有自动测量，不判通过。")
    other=record.get("against") or (case["base"] if job!=case["base"] else 0)
    sim=review_spice.consult(w,job,other,probes)
    paired=review_choices.port_change(sim) if other else None
    ok=sim.get("status")=="COMPUTED" and (not other or paired["status"]=="COMPUTED")
    result=dict(out,status=("PAIRED" if other else "SINGLE") if ok else "UNVERIFIED",
                current=job,against=other or None,measurement=sim,pair=paired,
                note="同工况逐触点比较。只覆盖列出的测量，未测不代表通过。")
    w.event("challenge_measured",dict(job=job,against=other,proof=out["proof"],
            status=result["status"],evidence=sim.get("evidence"),previous=sim.get("previous_evidence")))
    return result

PROMPT = """你负责机电设计、评审和取舍，只有原理图。用 schematic 读图、score 读目标、research 查适用手册。区分硬要求、工作条件和假设。复杂电路先查 simulators，自选 simulate 或在 simulation 说明缺口。
用 design_brief 简要声明模块、端点、风险、依据、少数能推翻方案的 checks 和探针。对自定预算问：即使达标，哪个负载仍会失效？看实际供回两端和受扰参考，区分器件本地、负载及不同边沿。审查独立意见，再 confirm_design，可补关系或收紧目标。遇 module_skill 按其核实并给 module_notes，未覆盖可 research(vendor="guide",family="@new")。
尽早 place、route。READY 已预检，首个严格 PASS 自动保留。读 decision 中未被目标覆盖的证据。通过自定检查后仍可推翻初案。自己选择改法和顺序：能直接给 route/resume 的 copper 画逐段异宽铜、过孔和局部重布，也能 place(base=...) 改层分配与任意布局、rearrange 跨模块重排或组合不同候选。几何重排不比直接改铜优先。预算允许时实际尝试最能消除主要风险的不同解，避免重复同一假设。
用 assess(job,other) 比较真实铜线和相同工况的得失。可追加 simulate 检验其他端口和边沿，局部仿真不能证明整机。按绝对影响与未知选版，可恢复任何合格版。对选定版本 assess 后 blind_review，再 review 逐一回应 required，最后 deliver。HOLD 只交候选。交代最大剩余风险、放弃另一方案的证据和实测计划。"""


def enabled(w):
    return (getattr(w, "manifest", {}).get("phase6") or {}).get("version", 0) >= 7


def _number(x):
    return type(x) in (int, float) and isfinite(x)


def operating_cases(data):
    """Only declared operating conditions, never the designer's narrative or prior results."""
    return [{k:p[k] for k in ("supply", "return_pin", "capacitor", "rise_ns", "step_ma", "voltage_v")
             if k in p} for p in (data.get("simulation") or {}).get("probes", [])]


def challenge(data):
    probes = operating_cases(data)
    pairs = {frozenset((c["a"], c["b"])) for c in data["checks"] if c["metric"] == "path_mm"}
    gaps, limits = [], []
    for key, r in data["circuit"]["relations"].items():
        b = r.get("dc_budget") or {}
        if b:
            limits.append(dict(relation=key, **{k:b[k] for k in ("drop_mv", "sense_uv") if k in b}))
        if r["priority"] == "P0" and len(r["links"]) > 1:
            uncovered = [p for p in r["links"] if frozenset(p) not in pairs]
            if uncovered:
                gaps.append(dict(relation=key, no_path_goal=uncovered[:2], count=len(uncovered)))
    return dict(ports=probes, distinct_edges_ns=sorted({p["rise_ns"] for p in probes}),
                check_operating_budget=limits[:5], inspect_both_legs=gaps[:4],
                question="首版前反证：只有局部探针或只限焊盘间距时，哪段真实供回、取样误差或负载响应可能被漏掉？"
                         "预算从产品余量推导。缺证可保留，不强加长度限值。")


def feedback(queue, checks, simulation=None, alternatives=None):
    """Keep operating units and locations separate. No sum across unrelated current paths."""
    targets = {frozenset((c["a"], c["b"])):c["limit"] for c in checks
               if c.get("metric") == "path_mm" and c.get("op") == "<=" and "a" in c and "b" in c}
    legs, margins = {}, []
    for row in queue:
        key = row["relation"]
        for name, m in row.get("measurements", {}).items():
            if not _number(m.get("limit")): continue
            value = m.get("value")
            margins.append(dict(relation=key, metric=name, value=value, own_limit=m["limit"],
                status=m.get("status"), half_budget=("unknown" if not _number(value) else
                    "over" if value > m["limit"]/2 else "within")))
        if row.get("priority") != "P0" and row.get("effect") not in ("sensitive","switching","fast_edge"): continue
        for p in row.get("path", []):
            pair = frozenset(p["pair"])
            length = p.get("copper_mm")
            if not _number(length): continue
            q = {k:p[k] for k in ("pair","pad_mm","copper_mm","max_mohm","drop_mv","excess_mm") if k in p}
            q.update(relation=key, path_goal_mm=targets.get(pair))
            legs.setdefault(pair, q)
    paths = list(legs.values())
    def worst(k):
        values = [p for p in paths if _number(p.get(k))]
        return max(values, key=lambda p:p[k]) if values else None
    card = dict(budget_challenge=margins[:6], largest_observed_leg_drop=worst("drop_mv"),
                largest_detour=worst("excess_mm"), longest_without_pair_goal=next(
                    (p for p in sorted(paths,key=lambda p:-p["copper_mm"]) if p["path_goal_mm"] is None),None),
                scope="半预算仅作敏感性追问，单段和绕行只提示核查。没有列出的项不代表合格。")
    if simulation is not None:
        probes = operating_cases({"simulation":simulation})
        rows = []
        measured=simulation.get("rows",[])
        for i,p in enumerate(measured):
            values = [c["droop_mv"] for c in p.get("cases",[]) if _number(c.get("droop_mv"))]
            ref = p.get("zero_link",{}).get("droop_mv")
            case=p.get("condition")
            if case is None and len(measured)==len(probes):
                q=probes[i]
                if all(q.get(k,v)==v for k,v in zip(("supply","return_pin","capacitor"),p.get("port",[]))):
                    case=q
            entry = dict(port=p.get("port"), contacts=p.get("contacts"),
                         condition=case, status=p.get("status") if case else "UNVERIFIED")
            if values and entry.get("status")=="COMPUTED":
                entry.update(low=min(values), high=max(values))
                if _number(ref):
                    entry["added_vs_zero_link_mv"] = [round(x-ref,6) for x in (min(values),max(values))]
            rows.append(entry)
        valid=rows and all(x.get("status")=="COMPUTED" for x in rows)
        card.update(simulation_status=simulation.get("status") if valid else "UNVERIFIED",pulse_ranges_mv=rows,
                    scope_of_pulse="仅覆盖列出的触点与激励。负载边沿不能验证局部开关瞬态。寄生斜率是假设，未测为未知。")
    if alternatives:
        card["eligible"] = alternatives.get("inventory",{}).get("eligible",[])
        card["matched_pulse_change"] = (alternatives.get("pulse") or {}).get("rows",[])
    card["choice"] = ("先判断最有影响的物理机制。自设裕量不等于已优化。"
                      "若只改过位置，考虑局部铜形或层分配；反之也可重排。可保留旧版，说明什么证据会改变决定。")
    return card


def path_bounds(checks, pads, step_mm):
    """Same worst contact convention as the checker. Allow both endpoints to snap to grid."""
    from .review_terminals import pad_lengths
    out=[]
    for c in checks:
        if c.get("metric")!="path_mm" or c.get("op")!="<=":
            continue
        lengths=pad_lengths(pads,c["a"],c["b"])
        if not lengths:
            continue
        largest=max(lengths)
        # Unrounded clearance includes up to half a diagonal at either endpoint.
        floor=max(0.,largest-step_mm*sqrt(2)-.000002)
        if floor>c["limit"]:
            out.append(dict(id=c["id"],pair=[c["a"],c["b"]],limit_mm=c["limit"],
                            pad_mm=largest,lower_mm=int(floor*1e6)/1e6))
    return sorted(out,key=lambda x:x["limit_mm"]-x["lower_mm"])


def rethink(w,job,brief,inventory=None):
    from . import geometry,power_metrics,review_terminals
    from .project import MM
    _,r,d,p=w.state(job)
    pads=review_terminals.grouped(geometry.pads(d,p["poses"]))
    gaps=path_bounds(brief["checks"],pads,power_metrics.STEP/MM)
    inv=inventory or {}
    failures=inv.get("repeated_failures",[])
    result=dict(layout=r["layout"],geometry_conflicts=len(gaps),examples=gaps[:3],
                repeated=failures[:2],saved_candidates=inv.get("eligible",[]),
                layouts_seen=inv.get("families",[]))
    if gaps:
        refs={k.rsplit(".",1)[0] for c in gaps[:3] for k in c["pair"]}
        result["groups"]={v["id"]:v["refs"] for v in brief["circuit"]["modules"]
                          if refs.intersection(v["refs"])}
        result["question"]="当前摆位下即使直连也超过自定上限。若影响真实工况，趁早试不同模块相对位置或微调元件，再实布。若目标不重要，保留证据。非硬违规。"
    elif failures or r["status"] in ("SEARCH_FAILED","BLOCKED","FAIL"):
        result["question"]="对照失败位置和相关引脚。若多次改铜仍受阻，试换相对摆位或出线方向。搜索失败不能证明无解。"
    elif r["status"]=="PASS" and len(result["layouts_seen"])<=1:
        result["question"]="还没有不同布局的实布对照。什么负载或回流证据能推翻这套摆位？可从本版分支，原铜保留。"
    return result


def _only(record,*fields):
    return {k:record[k] for k in fields if k in record}


def focus_assessment(w,record):
    from .review_intent import frozen
    alt=record.get("alternatives",{})
    comp=alt.get("comparison",{})
    dc=comp.get("dc",{})
    score=record.get("scorecard",{})
    out=_only(record,"status","job","layout","against","changes","wire_entry","rule_findings","readback","decision")
    if record.get("product_test"):
        test=dict(record["product_test"])
        sim=test.pop("measurement",None)
        if sim:
            test["measured"]=_only(sim,"reason","conditions","evidence","previous_evidence")
            test["measured"]["ports"]=[_only(x,"port","contacts","condition","cases","reason","ground_ir_uv") for x in sim.get("rows",[])]
        out["product_test"]=test
    out["rethink"]=rethink(w,record["job"],frozen(w),alt.get("inventory"))
    out["goals"]=[x for x in record["checks"] if x["outcome"]!="MET"]
    out["effects"]={k:v for k,v in dc.items() if isinstance(v,list)}
    out["release"]=_only(score,"gate","required_missing","blocked","priority","next")
    out["comparison"]=_only(comp,"attention","changed_paths","changed_geometry")
    out["detail"]="Non-met goals and selected effects only. assess(full=true) for every path, prediction, risk and raw probe. Missing is unknown."
    return out


def focus_job(w,row,brief):
    """Discard duplicated presentation only. Safety fields and the sealed ledger stay intact."""
    explore=row.get("exploration",{})
    inv=explore.get("candidates",{})
    out=dict(row)
    out["rethink"]=rethink(w,row["job"],brief,inv)
    out["exploration"]=_only(explore,"saved","centers","geometry_only","fallback","change_from_saved")
    effects=row.get("side_effects",{})
    out["side_effects"]=_only(effects,"status","error","more","unmet_predictions","orientation_example","module_review")
    if "precheck" in row:
        out["precheck"]=[c for c in row["precheck"] if c.get("outcome")=="MISSED"]
        out["precheck_scope"]="Misses only. Unrouted paths are unknown. rethink checks straight-line bounds separately."
    return out


def view(w,action,result,full=False):
    if not focused(w) or not isinstance(result,dict) or "error" in result or full:
        return result
    if action=="assess":
        return focus_assessment(w,result)
    if action in ("place","move_group","route","resume","rearrange") and not result.get("preview"):
        from .review_intent import frozen
        brief=frozen(w)
        if "alternatives" in result and action=="rearrange":
            return dict(result,alternatives=[focus_job(w,dict(x,job=x["layout"]),brief)
                        if x.get("layout") else x for x in result["alternatives"]])
        if result.get("job"):
            return focus_job(w,result,brief)
    if action=="blind_review":
        return _only(result,"required","proof","assessment","note","dc_attention","measured")
    if action=="review":
        return dict(_only(result,"recorded","seconds_left","other"),**_only(result.get("disposition",{}),"accept","hold"))
    if action=="deliver" and result.get("sealed"):
        return _only(result,"job","sealed","board_sha256","source_sha256","status","release","trial")
    return result
