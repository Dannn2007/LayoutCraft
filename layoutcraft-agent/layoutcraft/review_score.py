"""Evidence-bounded board scorecards. Score policy is owned by the evaluator, never a design tool."""
from copy import deepcopy
from pathlib import Path
import json
import math
import re
from .project import digest, sha, save

AXES = ("功能与连接","机械与使用","供电、回流与热","关键路径与信号","制造、装配、测试与接手","成本与资源")
WEIGHTS = {"general":(25,15,20,20,15,5), "motor":(20,10,30,25,10,5),
           "converter":(20,10,35,20,10,5), "tec":(20,10,25,30,10,5)}
DOMAINS = {
    "motor":("起动、换向、制动与保护", "功率桥压降及换流回路","回灌母线与器件电压余量",
             "三相上下管、分流器与接插件温升", "栅极振铃、死区与误导通","逐相电流采样、开尔文回路与编码器抗扰"),
    "converter":("降压、升压、过渡与保护","最差负载下的输入输出压降和热回路","启动、纹波及负载阶跃",
                 "功率级与电感热点","开关节点过冲及干扰","反馈取样、回流与环路稳定性"),
    "tec":("加热、制冷、停止及限流","驱动压降和桥臂换流","电源扰动与测量参考稳定度",
           "驱动与端子温升","四平台最后 60 秒最大绝对偏差","四平台最后 60 秒峰峰值"),
    "general":("必需功能与边界模式","最差供电与地回流","逐脚去耦与负载瞬态","最差热点",
               "关键网络完整性与回流","敏感信号与干扰裕量")}
KINDS={"native","geometry","inspection","simulation","measurement","quote","process"}
STATIC={"opens","parity","erc","drc"}
STATES=("PASS","FAIL","UNKNOWN","REVIEW")


def template(profile="general",stage="design"):
    if stage not in ("design","hardware"):
        raise ValueError("Expected design or hardware")
    goals=DOMAINS[profile]
    items=[]
    def add(axis,key,label,parts,kind,unit="项",limit=0,**more):
        items.append(dict(id=key,axis=axis,label=label,share=parts,hard=key!="cost",
                          kind=kind,unit=unit,limit=limit,direction="max",cases=["all"],
                          source="KiCad 项目规则" if key in STATIC else "评审清单，须有独立记录",
                          tolerance=0,**more))
    electrical="measurement" if stage=="hardware" else ("inspection" if profile=="general" else "simulation")
    add(1,"opens","实际铜网未连接数",3,"native")
    add(1,"parity","原理图与板级网络差异",2,"native")
    add(1,"erc","原理图 ERC 未处理错误",1,"native")
    add(1,"modes",goals[0],4,"measurement" if stage=="hardware" else "inspection")
    add(2,"outline","板框各向尺寸上限",4,"geometry","mm",None)
    items[-1]["cases"]=["width","height"]
    add(2,"fit","安装、限高、操作及插接干涉",6,"inspection")
    add(3,"supply",goals[1],3,electrical)
    add(3,"transient",goals[2],4,electrical)
    add(3,"thermal",goals[3],3,electrical)
    add(4,"signal",goals[4],5,electrical)
    add(4,"sense",goals[5],5,electrical)
    if profile=="tec":
        for c,limit in zip(items[-2:],(.030,.060)):
            c.update(unit="°C",limit=limit,kind="measurement",cases=["25","35","45","50"],
                     source="用户 TEC T_nom 原始样本验收条件")
    add(5,"drc","目标工程 DRC 未处理错误",4,"native")
    add(5,"process","板厂规则、焊接、极性与返修不符合项",3,"process")
    add(5,"service","烧录、测试点、工程可编辑性不符合项",3,"inspection")
    add(6,"cost","同批次含装配单价",1,"quote","元/板",None)
    # Physical quantities need a project limit. There is no universal safe ripple or junction temperature.
    def metric(key,label,unit,cases):
        c=next(x for x in items if x["id"]==key)
        c.update(label=label,unit=unit,cases=cases,limit=None,source="待按项目工况和器件资料填入限值")
    modes={"motor":["启动","正转","反转","再生制动","过流保护"],
           "converter":["降压","升压","过渡","启动","保护"],"tec":["加热","制冷","停止","限流"]}
    if profile in modes:
        items[3]["cases"]=modes[profile]
    if profile=="motor":
        phases=["A","B","C"]
        gates=[p+k for p in phases for k in ("H","L")]
        metric("supply","各相功率通路最差压降","mV",phases)
        metric("transient","母线峰值电压","V",["启动","换向","再生制动"])
        metric("thermal","功率器件、分流器与端子最高温度","°C",gates+["分流器","接插件"])
        metric("signal","六路栅源电压绝对峰值","V",gates)
        metric("sense","各相采样误差绝对峰值","mV",phases)
        add(4,"deadtime","各相最短有效死区",3,electrical,"ns",None)
        items[-1].update(direction="min",cases=phases)
        add(4,"immunity","误导通、编码器与通信受扰事件",2,electrical,"次")
        items[-1].update(cases=["误导通","反馈","通信"])
    if profile=="converter":
        modes=["升压","过渡","降压"]
        metric("supply","最差负载供电路径压降","mV",modes)
        metric("transient","输出相对目标电压的最大绝对偏差","mV",[m+k for m in modes for k in ("启动过冲","加载","卸载")])
        metric("thermal","功率级与电感最高温度","°C",["功率级","电感"])
        metric("signal","开关节点电压绝对峰值","V",modes)
        metric("sense","反馈取样噪声峰峰值","mV",modes)
        add(3,"ripple","输出稳态纹波峰峰值",2,electrical,"mV",None)
        items[-1].update(cases=modes)
        add(4,"phase_margin","最小相位裕度",3,electrical,"°",None)
        items[-1].update(direction="min",cases=modes)
    if profile=="tec":
        metric("supply","桥臂供电路径压降","mV",["加热","制冷"])
        metric("transient","采样参考扰动峰峰值","mV",["加热","制冷","停止"])
        metric("thermal","驱动与接线端子最高温度","°C",["驱动","端子"])
    return dict(version=2,profile=profile,stage=stage,weights=list(WEIGHTS[profile]),items=items)


def finite(n):
    return type(n) in (float,int) and math.isfinite(n)


def threshold(item,case,field="limit"):
    x=item.get(field)
    return x[case] if isinstance(x,dict) else x


def validate(spec):
    base=template(spec["profile"],spec["stage"])
    ids=[r["id"] for r in spec["items"]]
    if (spec["version"]!=2 or len(spec["weights"])!=6 or any(not finite(v) or v<=0 for v in spec["weights"])
        or not math.isclose(sum(spec["weights"]),100) or len(ids)!=len(set(ids))
        or not set(r["id"] for r in base["items"]).issubset(ids)):
        raise ValueError("Invalid scorecard, missing requirements, repeated IDs or weights")
    for r in spec["items"]:
        if (type(r["axis"])!=int or not 1<=r["axis"]<=6 or not finite(r["share"]) or r["share"]<=0
            or type(r["hard"])!=bool or r["kind"] not in KINDS or r["direction"] not in ("max","min")
            or not isinstance(r["cases"],list) or not r["cases"] or len(r["cases"])!=len(set(r["cases"]))
            or not all(isinstance(s,str) and s.strip() for s in [r["id"],r["source"],r["unit"],r["label"],*r["cases"]])
            or not finite(r["tolerance"]) or r["tolerance"]<0):
            raise ValueError("Invalid requirement")
        old=next((x for x in base["items"] if x["id"]==r["id"]),None)
        if old and (old["axis"]!=r["axis"] or old["hard"] and not r["hard"]):
            raise ValueError("Cannot drop a mandatory requirement")
        if old and old["cases"]!=["all"] and (r["unit"]!=old["unit"] or r["direction"]!=old["direction"]
                                              or not set(old["cases"]).issubset(r["cases"])):
            raise ValueError("Cannot erase a prescribed mode or substitute units")
        if r["id"] in STATIC and r!=old:
            raise ValueError("Native checks are fixed")
        if r["id"]=="outline" and (r["cases"]!=["width","height"] or r["unit"]!="mm" or r["direction"]!="max"):
            raise ValueError("Use width and height limits in mm")
        if spec["profile"]=="tec" and r["id"] in ("signal","sense") and old!=r:
            raise ValueError("TEC qualification is fixed")
        if old and old["kind"]=="measurement" and r["kind"]!="measurement":
            raise ValueError("Physical evidence required")
        if old and old["kind"]=="simulation" and r["kind"] not in ("simulation","measurement"):
            raise ValueError("Geometric proxies cannot replace dynamic evidence")
        for case in r["cases"]:
            limit=threshold(r,case)
            target=threshold(r,case,"target")
            if limit is not None and not finite(limit):
                raise ValueError("Invalid limit")
            if target is not None and (not finite(limit) or not finite(target)
                  or (target-limit)*(1 if r["direction"]=="max" else -1)>=0):
                raise ValueError("Target must improve the limit")
    return spec


def observation(value,kind,unit,record,review=False):
    return dict(value=value,kind=kind,unit=unit,record=record,review=review)


def evaluate(spec,board,source,observations,*,notes=None,context=""):
    validate(spec)
    totals=[sum(x["share"] for x in spec["items"] if x["axis"]==i) for i in range(1,7)]
    rows=[]
    for item in spec["items"]:
        axis,key=item["axis"],item["id"]
        cap=spec["weights"][axis-1]*item["share"]/totals[axis-1]
        details=[]
        sign=1 if item["direction"]=="max" else -1
        for case in item["cases"]:
            limit=threshold(item,case)
            target=threshold(item,case,"target")
            ob=observations.get(key,{}).get(case,{})
            val=ob.get("value")
            detail=dict(case=case,value=val,unit=item["unit"],limit=limit,target=target,record=ob.get("record"),
                        kind=ob.get("kind"),state="UNKNOWN",fraction=None)
            if not finite(val) or not ob.get("record"):
                detail.update(value=None,why="缺证据")
            elif ob.get("kind")!=item["kind"] or ob.get("unit")!=item["unit"]:
                detail.update(value=None,why="证据类型或单位不匹配")
            elif ob.get("review"):
                detail.update(state="REVIEW",why="工具告警或证据冲突，须复核")
            elif limit is None:
                detail["why"]="没有预先约定的限值"
            else:
                margin=round((limit-val)*sign,12)
                fraction=(float(margin>=0) if target is None else max(0.,min(1.,margin/abs(limit-target))))
                detail.update(state="PASS" if margin>=0 else "FAIL",margin=round(margin,10),fraction=fraction)
            details.append(detail)
        state=next(s for s in ("FAIL","REVIEW","UNKNOWN","PASS") if any(t["state"]==s for t in details))
        score=0. if state=="FAIL" else None if state!="PASS" else cap*min(t["fraction"] for t in details)
        rows.append(dict(id=key,axis=axis,name=item["label"],source=item["source"],hard=item["hard"],state=state,
                         weight=round(cap,8),earned=None if score is None else round(score,8),
                         direction=item["direction"],tolerance=item["tolerance"],cases=details))
    def aggregate(rr):
        earned=sum(x["earned"] for x in rr if x["earned"] is not None)
        pending=sum(x["weight"] for x in rr if x["earned"] is None)
        return dict(confirmed=round(earned,4),pending=round(pending,4),possible=round(earned+pending,4),
                    score=round(earned,4) if pending==0 else None,
                    assessed=sum(x["earned"] is not None for x in rr),total=len(rr))
    gates=[x for x in rows if x["hard"]]
    blockers=[x["id"] for x in gates if x["state"]=="FAIL"]
    unknown=[x["id"] for x in gates if x["state"] in ("UNKNOWN","REVIEW")]
    state="FAIL" if blockers else "HOLD" if unknown else "PASS"
    priority=sorted((x for x in rows if x["state"]!="PASS"),
                    key=lambda x:(not x["hard"],["FAIL","REVIEW","UNKNOWN"].index(x["state"]),-x["weight"]))
    tally=aggregate(rows)
    return dict(profile=spec["profile"],stage=spec["stage"],policy=digest(spec),source=source,board=board,
                context=context,gate=state,blocked=blockers,required_missing=unknown,
                coverage_weight_pct=round(100-tally["pending"],4),**tally,
                eligible_for_ranking=state=="PASS" and tally["score"] is not None,
                priority=[x["id"] for x in priority],
                axes=[dict(name=n,max=spec["weights"][i-1],**aggregate([x for x in rows if x["axis"]==i]))
                      for i,n in enumerate(AXES,1)],rows=rows,notes=notes or [])


def compare(a,b):
    """Current vs previous. A weighted improvement cannot hide a protected regression."""
    if any(a[k]!=b[k] for k in ("policy","source","context")):
        return dict(status="INCOMPARABLE",reason="目标、原理图或工况未对齐")
    lost=[];gains=[];missing=[]
    for x,y in zip(a["rows"],b["rows"],strict=True):
        for now,old in zip(x["cases"],y["cases"],strict=True):
            tag=x["id"]+"@"+now["case"]
            if now["state"] not in ("PASS","FAIL") or old["state"] not in ("PASS","FAIL"):
                missing.append(tag)
                continue
            diff=(now["value"]-old["value"])*(1 if x["direction"]=="max" else -1)
            if diff>x["tolerance"] or now["state"]=="FAIL" and old["state"]=="PASS":
                lost.append(dict(key=tag,protected=x["hard"]))
            elif -diff>x["tolerance"]:
                gains.append(tag)
    status=("BLOCKED" if a["gate"]=="FAIL" else "REGRESSION" if any(q["protected"] for q in lost)
            else "INCOMPLETE" if missing else "TRADEOFF" if lost and gains else "WORSE" if lost
            else "BETTER" if gains else "TIED")
    return dict(status=status,losses=lost,gains=gains,not_comparable=missing,
                resolved=[x["id"] for x,y in zip(a["rows"],b["rows"],strict=True)
                          if x["earned"] is not None and y["earned"] is None])


def native(report,record,external):
    out={}
    def add(key,num,unit="项",review=False):
        out[key]={"all":observation(num,"native",unit,record,review)}
    if external:
        add("opens",report["native_unconnected"],review=(report.get("analyzer_unrouted") not in (None,report["native_unconnected"]) and not report["native_unconnected"]))
        add("parity",report["parity_findings"],review=bool(report["parity_findings"]))
        for key in ("erc","drc"):
            n=sum(report[key+"_errors"].values())
            add(key,n,review=bool(n))
        size=report["board_mm"]
    else:
        for key,k in [("opens","unconnected"),("parity","parity"),("drc","drc_errors")]:
            add(key,report[k],review=key=="drc" and bool(report[k]))
        size=report["rules"]["joint"]["size_mm"]
    out["outline"]={k:observation(x,"geometry","mm",record) for k,x in zip(["width","height"],size,strict=True)}
    return out


def external(folder,spec,measurements=None):
    folder=Path(folder)
    report=json.loads((folder/"report.json").read_text())
    sig=report["evidence"]
    if not re.fullmatch("[0-9a-f]{64}",sig):
        raise ValueError("Invalid external evidence")
    root=folder/sig
    proof=json.loads((root/"summary.json").read_text())
    if digest(proof)!=sig or report!=dict(proof["result"],evidence=sig):
        raise ValueError("Changed external summary")
    for name,h in proof["outputs"].items():
        if name not in ("erc","drc","pcb","schematic","thermal","cross") or digest(json.loads((root/(name+".json")).read_text()))!=h:
            raise ValueError("Changed analyzer output")
    source=digest({k:v for k,v in proof["inputs"].items() if k.endswith(".kicad_sch")})
    board,=[v for k,v in proof["inputs"].items() if k.endswith(".kicad_pcb")]
    notes=[dict(thermal_missing=report["bridge_switches_not_assessed"],thermal_assessed=report["thermal_estimates"]),
           dict(native_unconnected=report["native_unconnected"],analyzer_estimate=report["analyzer_unrouted"],
                drc=report["drc_errors"],erc=report["erc_errors"])]
    obs=native(report,sig,True)
    pcb=json.loads((root/"pcb.json").read_text())
    notes.append(dict(paths=[dict(net=t["net"],mm=t["total_length_mm"],vias=t["via_count"])
                              for t in pcb["net_lengths"] if re.search(r"/(G[HL][ABC]|SXX_[PN])$",t["net"])],
                      measurement="各网铜线总长，仅定位复核，不代表时延或抗扰度"))
    if measurements:
        obs=supplement(spec,obs,board,source,measurements)
    methods={k:dict((case,v.get("method")) for case,v in rows.items()) for k,rows in obs.items() if any(x.get("method") for x in rows.values())}
    return evaluate(spec,board,source,obs,notes=notes,context=digest([proof["analyzers"],methods]))


def compact(result):
    return {**{k:v for k,v in result.items() if k!="rows"},
            "next":[dict(id=x["id"],goal=x["name"],state=x["state"]) for key in result["priority"][:5]
                    for x in result["rows"] if x["id"]==key]}


def tec_samples(platforms):
    """All 600 raw nominal readings. No filtering, clipping, or calibrated accuracy claim."""
    data={}
    for t in ("25","35","45","50"):
        block=platforms.get(t,{})
        values=block.get("last_60s_T_nom",[])
        if (not finite(block.get("hold_min")) or not 30<=block["hold_min"]<=60 or
            block.get("hz")!=10 or block.get("raw") is not True or not isinstance(values,list)
            or len(values)!=600 or not all(finite(x) for x in values)):
            continue
        data[t]=(round(max(abs(v-int(t)) for v in values),12),round(max(values)-min(values),12))
    return data


def supplement(spec,base,board,source,path):
    """Evaluator-side, never exposed as an MCP writer. Audit the underlying records separately."""
    bundle=json.loads(path.read_text())
    if (bundle.get("board"),bundle.get("source"),bundle.get("policy"))!=(board,source,digest(spec)):
        raise ValueError("Measurements belong to a different board, circuit or policy")
    out=deepcopy(base)
    index={x["id"]:x for x in spec["items"]}
    for ev in bundle["records"]:
        name=ev["id"]
        if name not in index or name in STATIC or name=="outline":
            raise ValueError("Cannot replace an automatic check")
        file=(path.parent/ev["file"]).resolve()
        if not file.is_relative_to(path.parent.resolve()) or sha(file)!=ev["sha256"]:
            raise ValueError("Missing or changed evidence file")
        raw=json.loads(file.read_text())
        if (raw.get("board")!=board or raw.get("source")!=source or raw.get("policy")!=digest(spec)
            or not isinstance(raw.get("author"),str) or not raw["author"].strip()):
            raise ValueError("Unbound evaluator record")
        dest=out.setdefault(name,{})
        if dest:
            raise ValueError("Duplicate record")
        if spec["profile"]=="tec" and name in ("signal","sense"):
            if raw["kind"]!="measurement":
                raise ValueError("TEC needs raw measurement data")
            for t,values in tec_samples(raw["platforms"]).items():
                dest[t]=observation(values[int(name=="sense")],"measurement","°C",ev["sha256"])
        else:
            if raw.get("id")!=name or raw["kind"]=="native" or not raw.get("method"):
                raise ValueError("Missing measurement method or wrong record")
            for k,value in raw["values"].items():
                if k not in index[name]["cases"] or not finite(value):
                    raise ValueError("Unexpected case")
                dest[k]=dict(observation(value,raw["kind"],raw["unit"],ev["sha256"]),method=raw["method"])
    return out


def policy(w):
    spec=w.manifest.get("scorecard",template())
    if w.manifest.get("scorecard_hash",digest(spec))!=digest(spec):
        raise ValueError("Changed score policy")
    return validate(spec)


def spice_metrics(sim):
    if sim.get("status")!="COMPUTED" or sim.get("scope")!="copper_port":
        return {}
    metrics={}
    for row in sim["rows"]:
        port="/".join(row["port"])
        for x in row["cases"]:
            case=port+"@"+str(x["nh_per_mm"])
            for k in ("droop_mv","overshoot_mv","pulse_ir_mv"):
                metrics.setdefault(k,{})[case]=observation(x[k],"simulation","mV",sim["evidence"])
        if "ground_ir_uv" in row:
            key=port+"@"+"/".join(row["sense_pair"])
            metrics.setdefault("ground_ir_uv",{})[key]=observation(abs(row["ground_ir_uv"]),"simulation","µV",sim["evidence"])
    return metrics


def from_job(w,job,spec,simulation):
    from .review_session import load
    f,r,d,p=w.state(job)
    if "variant" not in r or r["status"]!="PASS":
        raise ValueError("Only score a strict routed checkpoint")
    out=f/r["variant"]
    pcb=out/w.sch.with_suffix(".kicad_pcb").name
    v=load(out/"verify.json")
    if (v["board_sha256"]!=r["board_sha256"] or sha(pcb)!=r["board_sha256"]
        or sha(w.sch)!=v["schematic_sha256"] or v["status"]!="PASS"):
        raise ValueError("Changed board, schematic or verification")
    observations=native(v,sha(out/"verify.json"),False)
    notes=[dict(scope="设计读回，不代表实测",layers=v["layers"],area_mm2=v["rules"]["joint"]["area_mm2"],
                vias=v["vias"],trace_mm=v["copper_mm"])]
    from . import mating
    if mating.has_terminals(d):
        readback=load(out/"readback.json")
        if digest(readback)!=v["readback_hash"]:
            raise ValueError("Changed wire-entry readback")
        entry=mating.terminal_rows(d,p,readback)
        notes.append(dict(wire_entry=entry,scope="2D only, enclosure and tool clearance unverified"))
        # A blocked mouth disproves mechanical fit. A clear corridor alone cannot prove fit.
        failures=sum(row["status"]=="FAIL" for row in entry.values())
        if failures and any(i["id"]=="fit" and i["kind"]=="inspection" and i["cases"]==["all"]
                            for i in spec["items"]):
            observations["fit"]={"all":observation(failures,"inspection","项",v["readback_hash"])}
    if simulation.get("status")=="COMPUTED":
        if simulation.get("board")!=r["board_sha256"]:
            raise ValueError("Simulation board mismatch")
        raw=spice_metrics(simulation)
        notes.append(dict(conditional_evidence=simulation["evidence"],limits=simulation["limits"]))
        for item in spec["items"]:
            key=item["id"]
            if key in raw:
                if set(item["cases"])!=set(raw[key]):
                    raise ValueError("Mismatched declared port cases")
                observations[key]=raw[key]
    # A separate static analyzer may provide ERC evidence, never replace native verified opens.
    from .review_intent import events
    for e in events(w):
        if e["action"]!="external_review_result":continue
        data=e["record"]
        token=data.get("evidence","")
        if not re.fullmatch("[0-9a-f]{64}",token):continue
        folder=w.root/"evidence"/"external"/token
        proof=load(folder/"summary.json")
        if digest(proof)!=token or proof["inputs"].get(w.sch.name)!=v["schematic_sha256"]:
            raise ValueError("Changed static review evidence")
        if digest(load(folder/"erc.json"))!=proof["outputs"]["erc"]:
            raise ValueError("Changed ERC evidence")
        n=sum(proof["result"]["erc_errors"].values())
        observations["erc"]={"all":observation(n,"native","项",token,review=n>0)}
        if proof["inputs"].get(pcb.name)==r["board_sha256"]:
            warnings=proof["result"]
            if warnings["analyzer_unrouted"] and not v["unconnected"]:
                observations["opens"]["all"]["review"]=True
            if warnings["drc_errors"]:
                observations["drc"]["all"]["review"]=True
            notes.append(dict(thermal_missing=warnings["bridge_switches_not_assessed"],external=token))
    context=digest(dict(tool=v["kicad"],catalog=v["rules"].get("catalog_sha256"),
                        stimulus=simulation.get("conditions"),stage=spec["stage"]))
    result=evaluate(spec,r["board_sha256"],v["schematic_sha256"],observations,notes=notes,context=context)
    from .review_intent import evaluate as review_claims
    goals=review_claims(w,job)
    result["design_goals"]=dict(brief=goals["brief"],total=len(goals["checks"]),
       met=sum(q["outcome"]=="MET" for q in goals["checks"]),
       unknown=[q["id"] for q in goals["checks"] if q["outcome"]=="UNKNOWN"],
       missed=[q["id"] for q in goals["checks"] if q["outcome"]=="MISSED"],
       scope="模型事前提出的几何目标，单列且不计入产品总分")
    return result


def score(w,job=0,other=0,simulation=None):
    from .review_intent import frozen
    from . import review_spice
    spec=policy(w)
    if job==0:
        return dict(policy=digest(spec),profile=spec["profile"],stage=spec["stage"],
                    axes=dict(zip(AXES,spec["weights"])),goals=spec["items"])
    plan=frozen(w).get("simulation")
    def run(i,sim):
        if sim is None:
            sim=review_spice.assessment(w,i,0,plan) if plan else {}
        return from_job(w,i,spec,sim),sim
    current,sim=run(job,simulation)
    if other:
        _,prior=w.checked(other)
        if prior.get("status")!="PASS":
            current["comparison"]=dict(status="INCOMPARABLE",reason="对照尚无合格布线")
        else:
            old,old_sim=run(other,None)
            current["comparison"]=compare(current,old)
            current["comparison"]["other"]=other
            if sim and old_sim:
                change=review_spice.compare(sim,old_sim)
                current["comparison"]["pulse_change"]=change
                if any(c["droop_mv"]>0 or c["overshoot_mv"]>0 or c["pulse_ir_mv"]>0
                       or row.get("delta_abs_ground_ir_uv",0)>0
                       for row in change.get("rows",[]) for c in row["delta"]):
                    current["comparison"]["attention"]="局部条件估算有退化，先复核工况与副作用"
                    if current["comparison"]["status"] in ("BETTER","TIED"):
                        current["comparison"]["status"]="REVIEW"
    folder=w.root/"evidence"/"scores"
    folder.mkdir(exist_ok=True)
    token=digest(current)
    save(folder/(token+".json"),current)
    return dict(compact(current),evidence=token)


def verify(w,job,summary):
    from .review_session import load
    if not summary or not re.fullmatch(r"[a-f0-9]{64}",summary.get("evidence","")):
        raise ValueError("Missing assessment scorecard")
    token=summary["evidence"]
    doc=load(w.root/"evidence"/"scores"/(token+".json"))
    if (digest(doc)!=token or doc["policy"]!=digest(policy(w)) or doc["board"]!=w.checked(job)[1]["board_sha256"]
        or summary!=dict(compact(doc),evidence=token)):
        raise ValueError("Altered scorecard")
    if doc["gate"]=="FAIL":
        raise ValueError("Confirmed requirement failed: "+", ".join(doc["blocked"]))


def markdown(r):
    def fmt(n):
        return "待证" if n is None else f"{n:g}"
    def safe(s):
        import html
        return html.escape(str(s)).replace("|","／").replace("\\","／").replace("[","［").replace("]","］").replace("\n"," ")
    states={"PASS":"达标","FAIL":"未达标","UNKNOWN":"待证","REVIEW":"需复核"}
    ncases=sum(len(x["cases"]) for x in r["rows"])
    counts={s:sum(t["state"]==s for x in r["rows"] for t in x["cases"]) for s in states}
    verdict={"HOLD":"暂缓结论","FAIL":"硬要求未通过","PASS":"本阶段硬要求通过"}[r["gate"]]
    lines=[f"# 整板评分卡 · {r['profile']} · {verdict}","",
           f"阶段为 {r['stage']}。已判定 {r['assessed']}/{r['total']} 个目标，按权重覆盖 {r['coverage_weight_pct']:g}%。",
           f"共 {ncases} 项工况，"+ "，".join(f"{states[k]} {v}" for k,v in counts.items())+"。","",
           ("仍有待证项目，暂不发布总分。" if r["score"] is None else f"同一目标下的得分为 {r['score']:g}/100。"),
           "未通过硬要求时禁止按分数选版。仅限所列工况。","",
           "|维度|权重|已判定目标|维度分|","|---|---:|---:|---:|"]
    for x in r["axes"]:
        lines.append(f"|{x['name']}|{x['max']:g}|{x['assessed']}/{x['total']}|{fmt(x['score'])}|")
    lines+=["","## 优先复核",""]
    for key in r["priority"][:5]:
        q=next(x for x in r["rows"] if x["id"]==key)
        missing=[c for c in q["cases"] if c["state"]!="PASS"]
        why=("先确定最差工况和限值" if any(x["limit"] is None for x in missing) else
             "检查冲突工具的原始证据" if q["state"]=="REVIEW" else "修复后重测" if q["state"]=="FAIL" else "补充独立证据")
        lines.append(f"- {safe(q['name'])} · {why}。")
    lines+=["","## 逐项记录","","|目标|工况|要求|结果|状态|","|---|---|---|---|---|"]
    for q in r["rows"]:
        for t in q["cases"]:
            op="≤" if q["direction"]=="max" else "≥"
            req="未设限值" if t["limit"] is None else op+fmt(t["limit"])+" "+safe(t["unit"])
            lines.append(f"|{safe(q['name'])}|{safe(t['case'])}|{req}|{fmt(t['value'])}|{states[t['state']]}|")
    for note in r["notes"]:
        if note.get("thermal_missing"):
            lines+=["","热分析未覆盖的桥臂器件包括 "+ "、".join(map(safe,note["thermal_missing"]))+"。"]
        if "native_unconnected" in note:
            lines+=["",f"KiCad 未连接项 {note['native_unconnected']}，第三方估计未布网络 {note['analyzer_estimate']}。两者统计对象不同。"]
        if note.get("paths"):
            lines+=["","## 关键网络几何观察","","铜线总长用于定位复核，不能单独证明波形质量。","",
                    "|网络|铜线合计 / mm|过孔|","|---|---:|---:|"]
            for v in note["paths"]:lines.append(f"|{safe(v['net'])}|{v['mm']}|{v['vias']}|")
    lines+=["",f"目标摘要 `{r['policy']}`  ",f"板件摘要 `{r['board']}`",""]
    return "\n".join(lines)


def main():
    import argparse
    p=argparse.ArgumentParser(description="Freeze project goals or score independent evidence")
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--template",choices=WEIGHTS)
    mode.add_argument("--external",type=Path)
    mode.add_argument("--compare",nargs=2,type=Path,metavar=("CURRENT","PREVIOUS"))
    p.add_argument("--stage",choices=["design","hardware"],default="design")
    p.add_argument("--policy",type=Path)
    p.add_argument("--measurements",type=Path)
    p.add_argument("--markdown",type=Path)
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    def read(path):return json.loads(path.read_text())
    if args.out.exists() or (args.markdown and (args.markdown.exists() or args.markdown.resolve()==args.out.resolve())):
        p.error("Choose a fresh file to preserve earlier records")
    if args.template:
        data=template(args.template,args.stage)
    elif args.compare:
        data=compare(*[read(x) for x in args.compare])
    else:
        if not args.policy:p.error("Specify a frozen policy")
        data=external(args.external,validate(read(args.policy)),args.measurements)
    if args.markdown:
        if not args.external:p.error("Markdown expects --external")
        args.markdown.write_text(markdown(data))
    save(args.out,data)
    print(json.dumps({k:data[k] for k in ("gate","status","coverage_weight_pct","confirmed","pending","score","profile") if k in data}))
    return 0


if __name__=="__main__":
    main()
