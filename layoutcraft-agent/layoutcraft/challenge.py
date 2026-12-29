"""One budget across a native control, subsequent scheme changes and challengers."""
from pathlib import Path
from html import escape
from copy import copy
import time
from .adaptive import read,check,remaining,budgets,inputs,context
from .project import save,digest,sha
from . import quality,compose

def allocation(left,first,driver):
    # A failed control may use one local repair. Always reserve a model slot if possible.
    count=left["layouts"]
    n=2 if first and count>=3 else 1
    reserve=2*(count-1)
    return dict(driver="rules" if first else driver,layouts=n,
                writes=max(1,left["writes"]-reserve),tools=left["tools"],calls=left["calls"])

def baseline(trials):
    return next((t for t in reversed(trials) if t["promoted"]),None)

def frame(trials):
    if not trials:return {}
    last=trials[-1]
    good=baseline(trials)
    ref=good or last
    latest=last["eligibility"]
    reason=("routing_failure" if last["observed"]["failure"] else
            "electrical_replan" if latest["blocks"] else
            "veto" if last["veto"] else "improve")
    return dict(trigger=reason,baseline=ref["observed"],reference=ref["id"],reference_layers=ref["layers"],
                reference_size=ref["size"],protected=bool(good),last=last["id"],
                measurements=latest,previous_veto=last["veto"][:12],previous_tests=last["tests"],
                attempted=[[t["id"],t["layers"],t["planes"]] for t in trials],
                instruction="Preserve the measured control. Reconsider outline and stack after inadequate coverage or unresolved loops. Test one change, predict side effects.")

def allowed(d,k):
    return [k,d["c"]["layers"],d["c"]["planes"]] not in d.get("challenge",{}).get("attempted",[])

def choose_scheme(book,modes,ctx):
    if ctx.get("trigger")!="electrical_replan":return None
    rows=[q for q in book if q["id"] in modes]
    if not rows:return None
    def key(r):
        old=ctx["attempted"][-1]
        v=r["design"]
        return ((v["layers"],v["planes"])==(old[1],old[2]),r["estimated_load"],r["common_cost"],r["id"])
    return min(rows,key=key)["id"]

def assessment(root,m,rows,events,previous,policy):
    if not rows:return None
    r=next((t for t in rows if t["id"]==m.get("candidate_id")),rows[-1])
    d=read(root/"design.json")
    observed=r["chief_outcome"]["observed"]
    if m["status"]=="DELIVERED":
        check(r["status"]=="PASS" and sha(root/m["pcb"])==m["verification"]["board_sha256"]==r["board_sha256"],
              "trial PCB")
        metrics=m["verification"]["rules"]["joint"]
        check(metrics==r["metrics"],"trial measurement")
        report=quality.review(metrics,policy)
        check(metrics["eligibility"]==report,"copper eligibility")
    else:
        report=dict(eligible=False,blocks=["no_verified_delivery"],physical="UNVERIFIED")
        metrics={}
    prior=baseline(previous)
    ref=prior or (previous[-1] if previous else None)
    change=("control" if not previous else "recovery" if ref["observed"]["failure"] else
            "stack" if ref["layers"]!=d["c"]["layers"] or ref["planes"]!=d["c"]["planes"] else
            "outline" if ref["size"]!=r["size"] else "placement")
    trial=dict(id=r["id"],layers=d["c"]["layers"],planes=d["c"]["planes"],size=r["size"],
               intervention=change,observed=observed,metrics=metrics,eligibility=report,
               tests=r["chief_outcome"]["tests"],hypothesis=events["trials"][-1]["action"].get("diagnosis"),
               folder=root.name)
    trial["promoted"],trial["veto"]=quality.screen(prior,trial)
    return trial

def phase(root,trials,policy):
    m=read(root/"manifest.json")
    events=read(root/"chief.json") if (root/"chief.json").is_file() else {}
    rows=read(root/"joint.json")["rows"] if (root/"joint.json").is_file() else []
    ctrl=frame(trials)
    result=context(root)
    result.update(context=ctrl,trial=assessment(root,m,rows,events,trials,policy))
    if result["trial"]:
        d=read(root/"design.json")
        result["features"]=quality.features(d)
        check(d["challenge"]==ctrl and d["quality_limits"]==policy,"changed challenge")
    return result

def verdict(events):
    candidates=[e["trial"] for e in events if e["trial"]]
    best=baseline(candidates)
    if best:return "DELIVERED",best["folder"]
    if any(e["status"]=="DELIVERED" for e in events):return "QUALITY_BLOCKED",None
    return events[-1]["status"],None

def public(path,record):
    cap=record["budget"]
    rest=record["remaining"]
    episodes=record["episodes"]
    status,tag=verdict(episodes)
    selected=read(path/tag/"manifest.json") if tag else None
    why=("Independent checks and electrical eligibility passed. Physical validation pending."
         if tag else "No electrically eligible candidate." if status=="QUALITY_BLOCKED" else episodes[-1]["reason"])
    result=dict(status=status,reason=why,adaptive_hash=digest(record),input_hash=record["inputs"]["schematic"],
          calls={"A":cap["calls"]-rest["calls"],"B":0},writes=cap["writes"]-rest["writes"],
          tools=cap["tools"]-rest["tools"],layouts=cap["layouts"]-rest["layouts"],
          phases=len(episodes),elapsed_s=record["elapsed"],selected_phase=tag,physical="UNVERIFIED",release=False)
    if tag and selected.get("library_exceptions"):
        result.update(library_exceptions=selected["library_exceptions"],sheets=selected.get("sheets",{}),
                      land_review="REQUIRED_BEFORE_MANUFACTURE")
    if tag:result.update(pcb=tag+"/"+selected["pcb"],verification=selected["verification"])
    return result

def journal(path,rec):
    status,selected=verdict(rec["episodes"])
    out=['<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>LayoutCraft · 方案选择</title><style>body{margin:5% auto;max-width:850px;padding:18px;font:16px/1.7 system-ui;color:#123538;overflow-wrap:anywhere}a{color:#006859}section{padding:10px 22px;background:#eff6f5;margin:20px 0}</style>',
         '<h1>工程评审 · '+escape(status)+'</h1><p>各阶段共用总预算。阶段内的通过状态仅表示连通与规则检查通过。最终保留 '+escape(selected or "无")+'。实物性能待验证。</p>']
    for e in rec["episodes"]:
        t=e["trial"]
        out.append(f'<section><a href="{e["folder"]}/report.html">{e["folder"]} · {e["allocation"]["driver"]}</a>')
        out.append(f'<p>模型 {e["calls"]} 次，实布 {e["layouts"]} 次，写入 {e["writes"]} 次。</p>')
        if t:
            out.append('<p>'+escape(("保留候选" if t["promoted"] else "未获选")+"　"+", ".join(t["veto"][:8]))+'</p>')
            if t["hypothesis"]:out.append('<p>'+escape(t["hypothesis"]["cause"])+'</p>')
            for z in t["tests"]:
                out.append('<div>'+escape(f'{z["key"]}　预期 {z["predicted_delta"]}　实测 {z["actual_delta"]}　{z["direction_test"]}')+'</div>')
        else:out.append('<p>'+escape(e["reason"])+'</p>')
        out.append('</section>')
    (path/"report.html").write_text("".join(out)+'<a href="adaptive.json">阶段证据</a> · <a href="experience.json">经验记录</a></html>',encoding="utf8")

def run(opt):
    from .agent import Agent
    from .report import render
    start=time.monotonic()
    caps=budgets(opt)
    identity=inputs(opt)
    policy=quality.limits(read(Path(opt.quality_limits)) if opt.quality_limits else {})
    library=quality.index(read(Path(opt.experience)) if opt.experience else [])
    path=Path(opt.out).resolve()
    path.mkdir(parents=True,exist_ok=False)
    episodes=[]
    trials=[]
    lessons=[]
    history=[]
    deadline=start+opt.seconds
    per=opt.seconds*.6/caps["layouts"]
    while True:
        left=remaining(caps,episodes)
        check(inputs(opt)==identity,"input drift")
        sub=copy(opt)
        sub.out=str(path/("phase-"+str(len(episodes)+1)))
        alloc=allocation(left,not episodes,opt.driver)
        sub.driver=alloc["driver"]
        sub.calls,sub.tool_budget,sub.writes=alloc["calls"],alloc["tools"],alloc["writes"]
        sub.optimize_rounds=alloc["layouts"]-1
        sub.router_cap=per
        sub.prior_failures=list(history)
        sub.challenge=frame(trials)
        sub.workpiece=compose.capture(path,baseline(trials),32)
        sub.eligibility=policy
        sub.experience_bank=library
        sub.seconds=deadline-time.monotonic()
        agent=Agent(sub)
        agent.deadline=deadline
        m=agent.run()
        render(agent)
        e=phase(agent.path,trials,policy)
        e.update(allocation=alloc,before=left,start_s=round(agent.start-start,5),end_s=round(time.monotonic()-start,5))
        episodes.append(e)
        if e["trial"]:
            trials.append(e["trial"])
            lessons.append(quality.lesson(identity["schematic"],e["features"],e))
        if e["feedback"]:history.append(e["feedback"])
        left=remaining(caps,episodes)
        check(min(left.values())>=0,"budget exceeded")
        if (not e["trial"] or e["status"] not in ("DELIVERED","STOPPED","REPLAN") or
                (left["calls"]<3 and opt.driver!="rules") or left["layouts"]<1 or left["writes"]<1
                or time.monotonic()+65>=deadline):break
        save(path/"transition.json",dict(episodes=episodes,budget=caps,remaining=left))
    check(inputs(opt)==identity,"changed inputs")
    status,tag=verdict(episodes)
    rec=dict(version=32,driver=opt.driver,status=status,episodes=episodes,selected=tag,limits=policy,
             budget=caps,remaining=left,seconds=opt.seconds,per_route_s=per,inputs=identity,
             elapsed=round(time.monotonic()-start,5),physical="UNVERIFIED",release=False,
             experience_hash=digest(lessons),library=library)
    save(path/"experience.json",quality.index(lessons))
    save(path/"adaptive.json",rec)
    receipt=public(path,rec)
    save(path/"manifest.json",receipt)
    journal(path,rec)
    return receipt

def audit(path,verify,rec,m):
    """Reconstruct the control, measurement context and vetoes. Re-read every delivered phase."""
    check(rec["status"]==m["status"]=="DELIVERED" and m["adaptive_hash"]==digest(rec),"challenge digest")
    cap=rec["budget"]
    ep=rec["episodes"]
    check(rec["per_route_s"]==rec["seconds"]*.6/cap["layouts"] and 1<=len(ep)<=cap["layouts"],"challenge budget")
    check(rec["driver"] in ("rules","api","stdio") and rec["physical"]=="UNVERIFIED" and rec["release"] is False,"scope")
    policy=quality.limits(rec["limits"])
    history=[]
    trials=[]
    lessons=[]
    start=0
    verified={}
    for i,e in enumerate(ep):
        root=path/("phase-"+str(i+1))
        check(root.resolve().parent==path.resolve() and e["folder"]==root.name,"phase folder")
        sub=read(root/"manifest.json")
        left=remaining(cap,ep[:i])
        alloc=allocation(left,i==0,rec["driver"])
        check(e["allocation"]==alloc and e["before"]==left and min(left.values())>=0,"reserved slots")
        check(sub["driver"]==alloc["driver"] and sub["calls"]["B"]==0 and
              sub["adaptive_inputs"]==rec["inputs"] and sub["router_cap"]==rec["per_route_s"] and
              all(e[k]<=alloc[k] for k in ("calls","layouts","writes","tools")) and
              sub["budget"]["calls"]==alloc["calls"] and sub["budget"]["writes"]==alloc["writes"] and
              sub["regional"]["trials"]==alloc["layouts"],"local budget")
        check(start<=e["start_s"]<=e["end_s"]<=rec["elapsed"] and
              abs(e["start_s"]+sub["budget"]["seconds"]-rec["seconds"])<.5,"time reset")
        start=e["end_s"]
        expect=phase(root,trials,policy)
        check(all(e[k]==v for k,v in expect.items()),"changed feedback or decision")
        if e["trial"]:
            d=read(root/"design.json")
            chief=read(root/"chief.json")
            check(d["source_hash"]==rec["inputs"]["schematic"]==sub["source_hash"] and
                  sub["design_sha256"]==sha(root/"design.json") and sub["chief_hash"]==digest(chief) and
                  chief["max_tools"]==alloc["tools"],"input binding")
            check(chief["steps"][0]["frame"]["prior_failures"]==history,"missing history")
            if rec["version"]>=29:
                check((rec["version"]>=32)==(d.get("decision_version")==32),"decision contract")
                if rec["version"]>=31:
                    check(d.get("incremental_version")==31,"missing copper protection")
                if rec["version"]>=30:
                    check(d["module_version"]==30 and (digest(d["sheets"]) if d.get("sheets") else None)==rec["inputs"].get("sheets"),"module and sheet binding")
                check(d["workpiece"]==compose.capture(path,baseline(trials),rec["version"]),"changed verified layout")
            features=quality.features(d)
            check(d["lessons"]==quality.retrieve(rec["library"],d["source_hash"],features),"unbound experience")
            if e["status"]=="DELIVERED":
                proof=verify(root)
                if isinstance(proof,dict):
                    check(proof["rules"]["joint"]==e["trial"]["metrics"] and
                          proof["board_sha256"]==sub["verification"]["board_sha256"],"independent measurements")
                verified[root.name]=proof
            else:
                from . import topology,regional
                book=read(root/"joint.json")
                check(not book.get("selected") and not (root/"delivery").exists(),"unverified contender")
                topology.audit(root,sub,d,book)
                regional.audit(root,sub,d,book)
            trials.append(e["trial"])
            lessons.append(quality.lesson(d["source_hash"],features,e))
        if e["feedback"]:history.append(e["feedback"])
    check(verdict(ep)==(rec["status"],rec["selected"]) and public(path,rec)==m,"wrong winner")
    check(rec["remaining"]==remaining(cap,ep) and min(rec["remaining"].values())>=0,"overrun")
    check(read(path/"experience.json")==lessons and digest(lessons)==rec["experience_hash"],"changed lessons")
    return verified[rec["selected"]]

