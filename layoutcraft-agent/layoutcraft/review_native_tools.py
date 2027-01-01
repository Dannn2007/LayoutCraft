"""Native sidecar. All effects stay in sealed snapshots; A alone can adopt a trial."""
from pathlib import Path
import json
import math
import os
import re
import shutil
import time
from .project import digest, save, sha
from . import review_native_project as project

HELP="""# 原生项目工程工具
原生编辑始终可用。摆位后可运行 "$PCB_KPY" "$PCB_FIRST_PASS" 新目录 --passes 20 用 FreeRouting 在独立副本初布，读回 candidate.kicad_pcb 并自选是否采用。也可自己调用 FreeRouting。检查既有铜有没有被改。实布稿保存后，系统自动尝试自研增量补线，不覆盖工作稿。工程工艺来自冻结规则或同名 KiCad 工程。原生编辑与分支选择仍由你负责。
intent.json 中 checks 对象支持下列可选项。仅据资料和使用条件选取，勿照抄占位符。
实布和试稿保存前可单独更新 checks，当轮生效。profile 选 general、motor、converter 或 tec，仅供外部检查。
- repair 是增量布线约束对象，可选 protected、top_only、exact_pours（各填网络名列表）及 min_width（mm）。默认冻结全部铜区，显式指定 exact_pours 可只逐点冻结其中一部分。其余铜区的连通和面积仍会核查，损失转人工复核。可填 nets 指定希望补的网络。
- match 为需要配长的端点对数组，每项有 legs（两条同网引脚对）、limit_mm、basis。只对独立双端走线判长，分支、铺铜或跨层路径须复核。没有依据不强制绕线。
- 仅主机显式开启编辑器时，单个超差 match 可用 tune 申请原生 PNS 副本。填 segment（按回读顺序）、add_mm、side（left/right）、start/end（0..1）、min_amp_mm、max_amp_mm、spacing_mm、single_sided。仅对合格原板的较短支路试做。
- 每项 paths 的 basis 写资料出处与适用条件，涉及参数时可在该项 limits_mm 中给每一对 legs 再接 returns 的同序上限，null 表示无上限。按现板读回反馈，超限不等于硬违规。"""

SIMULATION_HELP="""
port、regen 各最多四项，保留需对照的原工况。根据结果选下一步动作，复查同一负载及相邻功能，缺测时先排除断网和模型局限。
- 按实际使用工况决定测什么，不能从板名套用。simulation_reason 简述哪种失效会影响哪个模块、哪种结果会改变布局决定和工具盲区。如果无需仿真或缺模型，也说明理由。不同试稿可以补充新的问题。
- port 是数组，每项填 supply、return_pin（负载供电、回脚，均为位号.引脚）、capacitor（位号）、voltage_v、step_ma、rise_ns。可选 esr_mohm、esl_nh、source_mohm、source_nh、copper_um。对实板去回铜路做 ngspice 单端口负载阶跃敏感性，无法覆盖并联分流、热、电机、EMI。
- 若还关心该回流对别处参考电位的影响，在 port 中加 sense_pair（同一返回网上两个有序的位号.引脚）。按所选负载回脚到该电容回脚的电流估算两点直流电位差。不能据此断言 ADC 精度或开关噪声。
- regen 是数组，每项填 positive_net、negative_net、voltage_v、current_a（净回灌）、pulse_us、cap_fraction。仅计算母线电容电荷，不能给布局排名。
"""


def stage(w, env, allow_simulation=False):
    support=w.shared
    backend="disabled"
    if allow_simulation:
        from . import spice
        backend=spice.engine()["kind"]
    from .review_native_joint import HELP as JOINT_HELP
    (support/"tools.md").write_text(HELP+JOINT_HELP+(SIMULATION_HELP+"本机 ngspice 可用性 "+backend+"。" if allow_simulation else ""))
    profile=w.out/"input.kicad_pro"
    if profile.is_file():shutil.copyfile(profile,w.work/profile.name)
    env["PCB_KPY"]="/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3"
    if not env.get("FREEROUTING_JAR") and os.environ.get("FREEROUTING_JAR"):
        from .freerouting import tools
        java,jar=tools()
        home=java.parent.parent
        if not (home/"lib/modules").is_file():raise ValueError("Supply a local JRE (bin/java)")
        target=support/"jre"
        shutil.copytree(home,target,symlinks=True)
        shutil.copyfile(jar,support/"freerouting.jar")
        env.update(JAVA_HOME=str(target),FREEROUTING_JAVA=str(target/"bin/java"),
                   FREEROUTING_JAR=str(support/"freerouting.jar"))
    if env.get("FREEROUTING_JAR") and env.get("FREEROUTING_JAVA"):
        entry=support/"first_pass.py"
        shutil.copyfile(Path(__file__).with_name("review_native_router.py"),entry)
        env["PCB_FIRST_PASS"]=str(entry)
    info=dict(ngspice=backend,allow_simulation=allow_simulation,first_pass="PCB_FIRST_PASS" in env,
              incremental="joint",joint="resistive.eco",process=w.info["facts"].get("rule_file"))
    w.info["services"]=info
    return info


def repair(folder, shared, row, policy, deadline):
    from .agent import Agent
    if not row["open"]:return dict(status="NO_OPEN")
    if not row["tracks"]:return dict(status="NO_FIRST_PASS")
    if len(row["layers"])!=2:return dict(status="UNSUPPORTED_STACK")
    board=folder/project.PCB
    pro=folder/"input.kicad_pro"
    if not pro.is_file():return dict(status="MISSING_PROCESS")
    if sha(board)!=row["hash"]:raise ValueError("STALE_PARENT")
    seconds=int(min(120,deadline-time.time()-5))
    if seconds<10:return dict(status="NO_BUDGET")
    opts=dict(policy)
    nets=opts.pop("nets",[])
    if not isinstance(nets,list) or any(not isinstance(x,str) for x in nets):raise ValueError("Invalid nets")
    opts.update(input_sha256=row["hash"],project_sha256=sha(pro))
    out=folder/"joint"
    result=Agent.repair_incremental(board,out,opts,nets,seconds,"joint")
    keys=("engine","strategy","status","before","after","fixed","pending","excluded","added_issues",
          "timeout","changed_fills","attempts","lost_physical_pairs","protected_fill_loss","all_connected")
    record={k:result[k] for k in keys if k in result}
    record["parent"]=row["hash"]
    if sha(board)!=record["parent"]:raise ValueError("PARENT_MUTATED")
    path=result.get("pcb") or result.get("review_pcb")
    if path:
        pcb=(out/path).resolve(strict=True)
        h=result.get("candidate_sha256",result["current"])
        if not pcb.is_relative_to(out.resolve()) or sha(pcb)!=h:raise ValueError("CANDIDATE_MISMATCH")
        name=row["version"]+"-joint.kicad_pcb"
        shutil.copyfile(pcb,shared/name)
        if sha(shared/name)!=h:raise ValueError("STALE_COPY")
        record.update(candidate=name,sha256=h,requires_decision=True)
    return record


def attempt(fn,*args):
    try:return fn(*args)
    except Exception as exc:
        reason=str(exc)[:160] if isinstance(exc,ValueError) and "/" not in str(exc) else type(exc).__name__
        return dict(status="UNVERIFIED",reason=reason)


def external(folder,profile):
    from . import review_external,review_score
    out=folder/"external"
    report=review_external.analyze(folder/project.SCH,folder/project.PCB,out)
    if not report.get("evidence"):return report
    save(out/"report.json",report)
    card=review_score.external(out,review_score.template(profile))
    if card["board"]!=sha(folder/project.PCB):raise ValueError("STALE_SCORE")
    save(out/"score.json",card)
    return dict(gate=card["gate"],profile=profile,blocked=card["blocked"],missing=card["required_missing"],
                erc=report["erc_errors"],drc=report["drc_errors"],unconnected=report["native_unconnected"],
                thermal=report["thermal_status"],hardware="UNVERIFIED",evidence=report["evidence"])


def params(plan):
    config=plan.get("checks",{})
    return config if isinstance(config,dict) else {}


def simulation(circuit,row,checks,folder):
    from . import spice,spice_copper as copper,spice_bus
    from .review_terminals import validate_port
    parts={r:dict(p,value=re.sub(r"(?i)([pnuµμm]f)\s*/\s*\d+(?:\.\d+)?\s*v\s*$",r"\1",p["value"]))
           for r,p in circuit["parts"].items() if not p.get("dnp")}
    trials={}
    if any(not isinstance(checks.get(k,[]),list) for k in ("port","regen")):
        raise ValueError("Expected arrays for port and regen")
    if checks.get("regen"):
        trials["charge_only"]=[attempt(spice_bus.bench,parts,case,circuit["source"],folder/"charge")
                               for case in checks["regen"][:4]]
    metal=None
    def transfer(c):
        nonlocal metal
        from .rulebook import collect
        aliases=circuit.get("pcb_aliases",{})
        if metal is None:
            board=collect(folder/project.PCB)
            if board["original"]!=row["hash"]:raise ValueError("STALE_COPPER")
            metal=copper.Metal(board,aliases)
        leg=copper.leg(metal,aliases,c["return_leg"],c["copper_um"],c["sense_pair"])
        return dict(status="COMPUTED",ground_ir_uv=round(c["step_ma"]*leg["ground_transfer_mohm"],5),
                    return_leg=leg)
    def port(probe):
        c=copper.normalize({"items":parts},[probe])[0]
        validate_port({"items":parts},c["supply"],c["return_pin"])
        numbers=[]
        for net,a,b in [c["forward"],c["return_leg"]]:
            names={net,circuit.get("pcb_aliases",{}).get(net,net)}
            if names.intersection(row["open_nets"]):raise ValueError("OPEN_NET")
            for pin in (a,b):
                touches=row["pin_contacts"].get(pin,[])
                if len(touches)!=1 or touches[0]["net"] not in names:raise ValueError("Missing, mismatched or multiple contacts")
            v=row.get("mm_mohm",{}).get(a+"~"+b) or row.get("mm_mohm",{}).get(b+"~"+a)
            if not v:raise ValueError("No measured supply or return copper")
            numbers.append(v)
        length,resistance=map(sum,zip(*numbers))
        resistance*=35/c["copper_um"]
        backend=spice.engine()
        data=[spice.port(c,resistance,length*s,backend) for s in copper.SLOPES]
        sense=attempt(transfer,c) if c.get("sense_pair") else None
        proof=dict(board=row["hash"],case=c,backend=backend,legs=numbers,results=data,sense=sense)
        save(folder/(digest(proof)+".json"),proof)
        return dict(status="COMPUTED",case=c,mm=length,mohm=resistance,evidence=digest(proof),backend=backend,sense=sense,
                    assumed_nH_per_mm=copper.SLOPES,results=[v for v,_ in data])
    if checks.get("port"):
        trials["port"]=[dict(attempt(port,item),request=item) for item in checks["port"][:4]]
    return dict(engine=spice.engine()["kind"],board=row["hash"],trials=trials,reason=checks.get("simulation_reason"),
                omitted={k:len(checks[k])-4 for k in ("port","regen") if len(checks.get(k,[]))>4},
                status="SEE_CASES" if trials else "NOT_RUN",diagnostic_only=bool(
                    row["hard_native"] or not row.get("parity_checked") or row.get("locks")),
                limits="母线电荷不区分布局。端口用实铜代理与假设寄生。参考电位差仅为给定回流的直流估算。")


def port_review(row, checks, previous, paths):
    """Join actual probes by physical terminals, load, parasitics and backend, never by list order."""
    sim=checks.get("simulation",{})
    if checks.get("parent")!=row["hash"] or sim.get("board")!=row["hash"]:
        return dict(status="UNVERIFIED",reason=sim.get("reason",checks.get("reason","NO_BOUND_SIMULATION")))
    result=dict(status=sim["status"],report=checks["report"],diagnostic_only=not (
        row.get("hard_native")==0 and row.get("parity_checked") and not row.get("locks")),
        ports=[],omitted=sim.get("omitted",{}),reason=sim.get("reason"),unmatched_previous={},
        charge_only=sim["trials"].get("charge_only",[]))
    def comparable(a,b):
        return (a["status"]==b["status"]=="COMPUTED" and
                all(a[k]==b[k] for k in ("case","backend","assumed_nH_per_mm")))
    ports=sim["trials"].get("port",[])
    for name,prior in previous.items():
        missing=[p["request"] for p in prior["simulation"]["trials"].get("port",[])
                 if p["status"]=="COMPUTED" and not any(comparable(p,i) for i in ports)]
        if missing:result["unmatched_previous"][name]=missing
    def readings(item):
        return {k:[s[k] for s in item["results"]] for k in ("droop_mv","overshoot_mv","pulse_ir_mv")}
    for item in ports:
        if item["status"]!="COMPUTED":
            result["ports"].append(item)
            continue
        case=item["case"]
        legs=[set(case[k][1:]) for k in ("forward","return_leg")]
        if case.get("sense_pair"):legs.append(set(case["sense_pair"]))
        overlap={name:[pair for pair in path["legs"]+path["returns"] if set(pair) in legs]
                 for name,path in paths.items()}
        entry=dict(port=[case[k] for k in ("supply","return_pin","capacitor")],
                   V_mA_ns=[case[k] for k in ("voltage_v","step_ma","rise_ns")],
                   nH_per_mm=item["assumed_nH_per_mm"],shared_legs={n:p for n,p in overlap.items() if p},
                   current=readings(item),versus={},evidence=item["evidence"])
        if item["sense"]:
            entry.update(sense_pair=case["sense_pair"],sense=item["sense"])
        for name,prior in previous.items():
            old=prior.get("simulation",{})
            match=next((p for p in old["trials"].get("port",[]) if comparable(p,item)),None)
            if not match:
                entry["versus"][name]="NO_COMPARABLE_RESULT"
                continue
            before=readings(match)
            entry["versus"][name]=dict(report=prior["report"],previous=before,
                diagnostic_only=bool(old["diagnostic_only"] or result["diagnostic_only"]),
                delta={k:[round(x-y,6) for x,y in zip(vals,before[k])] for k,vals in entry["current"].items()})
            if item["sense"]:
                a,b=(p["sense"].get("ground_ir_uv") for p in (match,item))
                entry["versus"][name].update(previous_ground_ir_uv=a,
                    delta_abs_ground_ir_uv=round(abs(b)-abs(a),5) if None not in (a,b) else None)
        result["ports"].append(entry)
    return result


def path_checks(intent,evidence):
    result={}
    for name,p in evidence["paths"].items():
        claim=intent["plan"]["paths"][name]
        bounds=claim.get("limits_mm")
        legs=p["forward"]+p["returns"]
        row=dict(basis=claim.get("basis"),basis_verified=False,placement=p["poses"],checks=[])
        result[name]=row
        if bounds is not None and (not isinstance(bounds,list) or len(bounds)!=len(legs)):
            row["gap"]="LIMIT_COUNT";continue
        for i,item in enumerate(legs):
            xs=[v[0] for v in item.get("mm_mohm",{}).values() if v is not None]
            limit=bounds[i] if bounds is not None else None
            state="NO_BOUND" if xs else "NO_MEASUREMENT"
            if xs and limit is not None:
                state="UNVERIFIED"
                if type(limit) in (float,int) and limit>0 and len(xs)==1:
                    state="ABOVE" if xs[0]>limit else "WITHIN"
            row["checks"].append(dict(pins=item["pins"],mm=xs,limit_mm=limit,state=state))
    return result


def fabrication(b):
    """Reuse verified footprint axes. Unknown connectors remain explicit inspection items."""
    from . import terminal_access as ta
    from pcb_rules.topology import polygon
    from shapely import affinity
    from shapely.geometry import box
    board=polygon(b["outline"])
    result={}
    for p in b["parts"]:
        ref=p["ref"]
        if not ta.is_terminal(p):
            if re.fullmatch(r"(J|CN|P)\d+",ref):
                result[ref]=dict(status="CHECK_ACCESS",reason="接口位置与焊接、插拔空间需据实际连接方式复核")
            continue
        x,y=p["at"]
        a=math.radians(p["angle"])
        local=[]
        for pad in b["pads"]:
            if pad["ref"]!=ref:continue
            u,v=pad["at"][0]-x,pad["at"][1]-y
            local.append(dict(pin=pad["pin"],x=round(u*math.cos(a)-v*math.sin(a)),y=round(v*math.cos(a)+u*math.sin(a))))
        axis,basis=ta.profile(dict(p,pads=local))
        if not axis or not p["polygons"]:
            result[ref]=dict(status="UNVERIFIED",reason=basis);continue
        turn=p["angle"]+(180 if p["layer"]=="B.Cu" else 0)
        def align(g):return affinity.rotate(g,turn,origin=(x,y))
        edge=align(board)
        left,_,right,front=align(polygon(p["polygons"])).bounds
        channel=edge.intersection(box(left,front,right,max(edge.bounds[3],front)+1))
        blockers=[o["ref"] for o in b["parts"] if o["ref"]!=ref and o["layer"]==p["layer"]
                  and o["polygons"] and channel.intersection(align(polygon(o["polygons"]))).area>1]
        result[ref]=dict(status="BLOCKED" if blockers else "NO_PLANAR_BLOCKER",
                         basis=basis,blockers=blockers,direction_deg_from_down=turn%360,
                         inward_span_mm=round((channel.bounds[3]-front)/1e6,3) if not channel.is_empty else 0,
                         limits="2D footprint envelope only, no enclosure/tool verification")
    return result


def match(row,request):
    from .review_native_intent import meaningful
    legs=request["legs"]
    limit=request["limit_mm"]
    if (not meaningful(request["basis"]) or len(legs)!=2 or type(limit) not in (float,int)
            or not math.isfinite(limit) or limit<0):raise ValueError("Need two paths, design basis and tolerance")
    nets=[]
    lengths=[]
    for x,y in legs:
        u,v=[row["pin_contacts"][p] for p in (x,y)]
        if len(u)!=1 or len(v)!=1:raise ValueError("Ambiguous physical pads")
        net=u[0]["net"]
        if not net or x==y or v[0]["net"]!=net or net in nets or net in row["open_nets"]:
            raise ValueError("Missing or open differential leg")
        if net not in row["simple_nets"]:raise ValueError("Trace not a single-layer two-terminal path")
        nets.append(net)
        lengths.append(row["tracks_by_net"][net]["mm"])
    delta=abs(lengths[1]-lengths[0])
    return dict(status="ABOVE" if delta>limit else "WITHIN",nets=nets,leg_mm=lengths,
                skew_mm=round(delta,5),limit_mm=limit,basis=request["basis"],scope="trace lengths, not delay")


def tuning(folder,shared,row,pair,options):
    from . import review_tuning as rt
    from .project import bridge,execute,CLI
    if row["hard_native"] or row.get("locks") or pair.get("status")!="ABOVE":
        raise ValueError("Tuning requires a clean parent and excess skew")
    src=folder/project.PCB
    before=bridge("read",file=str(src))
    shorter=pair["nets"][pair["leg_mm"].index(min(pair["leg_mm"]))]
    segment=options["segment"]
    if type(segment)!=int or segment<0:raise ValueError("Invalid trace index")
    trace=before["tracks"][segment]
    if trace[0]!=shorter:raise ValueError("Selected segment is not on the shorter leg")
    rt.window(trace,options)
    dest=folder/"tuning"
    dest.mkdir()
    scratch,steps=rt.native(src,dest,trace,options,before)
    target=dest/project.PCB
    shutil.copyfile(scratch,target)
    if (folder/"input.kicad_pro").is_file():shutil.copyfile(folder/"input.kicad_pro",dest/"input.kicad_pro")
    execute([CLI,"pcb","drc","--save-board","--refill-zones","--format","json","-o",str(dest/"drc.json"),str(target)])
    native=project.read(dest/"drc.json")
    delta=rt.scope(before,bridge("read",file=str(target)),trace,options)
    if (native["unconnected_items"] or any(v["severity"]=="error" for v in native["violations"])
        or not rt.GEN.search(target.read_text()) or not 0<delta["add_mm"]<2*pair["skew_mm"]):
        raise ValueError("No verified local improvement")
    name=row["version"]+"-tuning.kicad_pcb"
    shutil.copyfile(target,shared/name)
    return dict(status="REVIEW_REQUIRED",candidate=name,sha256=sha(target),steps=steps,change=delta)


def checkpoint(w,row,intent,evidence,phase,can_offer):
    """One pass per selected milestone. No side effects in the model's work directory."""
    version=row["version"]
    folder=w.out/"versions"/version
    config=params(intent["plan"])
    rec=dict(phase=phase,parent=row["hash"],version=version,intent=intent.get("hash"),access=row.get("access",{}),
             application=attempt(path_checks,intent,evidence),diagnostic_only=bool(
                 row["hard_native"] or not row.get("parity_checked") or row.get("locks")))
    if phase!="place":
        if can_offer and "joint" in config:
            from .review_native_joint import prepare
            rec["joint"]=attempt(prepare,w,row,intent,evidence,config)
        # Never silently replace a joint contract by a less restrictive repair.
        if can_offer and "joint" not in config:
            rec["repair"]=attempt(repair,folder,w.shared,row,config.get("repair",{}),w.deadline)
        if w.services.get("allow_simulation") and (config.get("port") or config.get("regen")):
            rec["simulation"]=attempt(simulation,w.circuit,row,config,folder)
        rec["external"]=attempt(external,folder,config.get("profile","general"))
        tests=config.get("match",[])
        rec["match"]=[attempt(match,row,r) for r in tests[:12]] if isinstance(tests,list) else [dict(status="UNVERIFIED")]
        if can_offer and config.get("tune") and "joint" in config:
            rec["tune"]=dict(status="DEFERRED_UNTIL_ROUTE_CHOICE")
        elif can_offer and config.get("tune"):
            rec["tune"]=dict(status="EDITOR_DISABLED")
            if w.services.get("allow_editor") and len(rec["match"])==1:
                rec["tune"]=attempt(tuning,folder,w.shared,row,rec["match"][0],config["tune"])
    name="checks-%03d.json"%(len(w.info.setdefault("checks",[]))+1)
    save(w.out/name,rec)
    save(w.shared/name,rec)
    summary={k:v for k,v in rec.items() if k not in ("access","application")}
    summary["report"]=name
    summary["recheck"]={k:[c["state"] for c in p.get("checks",[]) if c["state"] in ("ABOVE","UNVERIFIED","NO_MEASUREMENT")]
                        for k,p in rec["application"].items() if isinstance(p,dict)}
    summary["access"]={r:v["status"] for r,v in rec["access"].items() if isinstance(v,dict) and "status" in v}
    w.info["checks"].append(dict(version=version,phase=phase,report=name,digest=digest(rec)))
    return summary
