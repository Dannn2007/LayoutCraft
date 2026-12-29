"""Single-A retries from fresh schematic import. No phase may reset the shared budget."""
from copy import copy
from pathlib import Path
from html import escape
from collections import Counter
import json,time
from .project import sha,digest,save,MM

def read(p):return json.loads(p.read_text())
def check(test,label):
    if not test:raise ValueError("Adaptive: "+label)

def signature(size,layers,planes):
    return [list(size),layers,list(planes)]

def changed(p,d,history):
    actual=signature(p["size"],d["c"]["layers"],d["c"]["planes"])
    return all(actual!=key for e in history for key in e["tried"])

def repeated(rows):
    return (len(rows)>=2 and all(r["status"] in ("NO_ROUTE","BLOCKED","FAIL","REJECTED")
             for r in rows) and not any(r.get("guard") for r in rows))

def retry_allowed(a,rows):
    if not getattr(a.opts,"adaptive",False) or not repeated(rows):return False
    if len(rows)>=a.opts.optimize_rounds+1 or a.opts.calls-a.models.count["A"]<3:return False
    if a.opts.writes<=a.writes or a.deadline-time.monotonic()<60:return False
    c=a.d["c"]
    stacks=a.engineering["analysis"]["stacks"]
    return not c["size"] or len({(s["layers"],tuple(s["planes"])) for s in stacks.values()})>1

def cause(rows,design):
    attempts=[]
    for r in rows:
        info=r.get("search_log",{})
        attempts.append(dict(id=r["id"],status=r["status"],net=r.get("net"),reason=str(r["reason"])[:300],
             size_mm=[t/MM for t in r["size"]],attempted_order=r.get("priority",[]),
             routed=info.get("completed"),last_repairs=len(info.get("local_repairs") or [])))
    counts=Counter(r["net"] for r in attempts if r["net"])
    common=[n for n,v in counts.items() if v>=2]
    extra={}
    if design.get("joint_search_version")==27:
        from .bottlenecks import diagnose
        extra["root_causes"],extra["failures"]=diagnose(design,rows)
        common=[x["net"] for x in extra["root_causes"]["ranked"] if x["attempts"]>=2]
    return dict(attempts=attempts,repeated_nets=common,**extra,
        interpretation="Check terminal escape and power access before adding layers" if common else
                       "Check channel capacity, crossing and stack constraints; no proof of impossibility",
        previous=design["intent"]["option"],layers=design["c"]["layers"],
        tried=[signature(r["size"],design["c"]["layers"],design["c"]["planes"]) for r in rows])

def context(root):
    m=read(root/"manifest.json")
    joint=read(root/"joint.json") if (root/"joint.json").exists() else {"rows":[]}
    rows=joint["rows"]
    c=read(root/"chief.json") if (root/"chief.json").exists() else {}
    return dict(folder=root.name,status=m["status"],manifest=sha(root/"manifest.json"),
          joint=digest(joint),chief=digest(c),calls=m.get("calls",{}).get("A",0),
          writes=m["writes"],layouts=len(rows),tools=c.get("tools_used",0),scheme=m.get("scheme"),
          verdicts=[r["status"] for r in rows],reason=m["reason"],
          feedback=cause(rows,read(root/"design.json")) if repeated(rows) else None)

def budgets(o):
    return dict(calls=o.calls,tools=o.tool_budget,writes=o.writes,layouts=o.optimize_rounds+1)

def remaining(caps,episodes):
    return {k:v-sum(e[k] for e in episodes) for k,v in caps.items()}

def inputs(o):
    from .dependencies import sheets
    page_hash={}
    if getattr(o,"schematic",None) and Path(o.schematic).is_file():
        try:page_hash=sheets(Path(o.schematic))
        except ValueError:page_hash={"invalid":True}
    return {**({"sheets":digest(page_hash)} if page_hash else {}),**{k:sha(Path(getattr(o,k))) for k in ("schematic","contract","fab_profile","engineering_input","rules_profile","quality_limits","experience","library_map")
            if getattr(o,k,None)}}

def run(opt):
    if not opt.propose_only:
        from .challenge import run as compete
        return compete(opt)
    from .agent import Agent
    from .report import render
    path=Path(opt.out).resolve()
    path.mkdir(parents=True,exist_ok=False)
    start=time.monotonic()
    deadline=start+opt.seconds
    caps=budgets(opt)
    identity=inputs(opt)
    episodes=[]
    history=[]
    per=opt.seconds*.6/caps["layouts"]
    while True:
        left=remaining(caps,episodes)
        check(inputs(opt)==identity,"source or constraints changed")
        sub=copy(opt)
        sub.out=str(path/("phase-"+str(len(episodes)+1)))
        sub.calls,sub.tool_budget,sub.writes=left["calls"],left["tools"],left["writes"]
        sub.optimize_rounds=left["layouts"]-1
        sub.seconds=deadline-time.monotonic()
        sub.router_cap=per
        sub.prior_failures=list(history)
        agent=Agent(sub)
        agent.deadline=deadline
        m=agent.run()
        render(agent)
        part=context(agent.path)
        part.update(before=left,start_s=round(agent.start-start,5),end_s=round(time.monotonic()-start,5))
        episodes.append(part)
        left=remaining(caps,episodes)
        check(min(left.values())>=0,"budget exceeded")
        if (m["status"]!="REPLAN" or not part["feedback"] or left["calls"]<3 or left["layouts"]<1
                or left["writes"]<1 or time.monotonic()+55>=deadline):break
        history.append(part["feedback"])
        save(path/"transition.json",dict(episodes=episodes,history=history,budget=caps,remaining=left))
    check(inputs(opt)==identity,"input drift")
    tag=episodes[-1]["folder"]
    status=m["status"] if m["status"]!="REPLAN" else "STOPPED"
    rec=dict(version=22,status=status,episodes=episodes,selected=tag if status=="DELIVERED" else None,
             budget=caps,remaining=left,seconds=opt.seconds,per_route_s=per,inputs=identity,
             elapsed=round(time.monotonic()-start,4),physical="UNVERIFIED")
    save(path/"adaptive.json",rec)
    receipt=dict(status=status,reason=m["reason"],adaptive_hash=digest(rec),input_hash=identity["schematic"],
         calls={"A":caps["calls"]-left["calls"],"B":0},writes=caps["writes"]-left["writes"],
         tools=caps["tools"]-left["tools"],layouts=caps["layouts"]-left["layouts"],
         phases=len(episodes),elapsed_s=rec["elapsed"],selected_phase=rec["selected"])
    if "pcb" in m and status=="DELIVERED":receipt.update(pcb=tag+"/"+m["pcb"],verification=m["verification"])
    save(path/"manifest.json",receipt)
    out=['<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         '<title>LayoutCraft · 方案与预算</title><style>body{margin:5% auto;max-width:900px;padding:18px;font:16px/1.7 system-ui;color:#123538}a{color:#006859}section{padding:10px 22px;background:#eff6f5;margin:20px 0}p{overflow-wrap:anywhere}</style>',
         '<h1>机电方案记录 · '+escape(status)+'</h1><p>所有阶段共用一次预算。实物可靠性待验证。</p>']
    for i,e in enumerate(episodes,1):
        out.append(f'<section><h2><a href="{e["folder"]}/report.html">阶段 {i} · {escape(e["status"])}</a></h2>')
        out.append('<p>'+escape((e.get("scheme") or {}).get("reason",e["reason"]))+'</p>')
        if e["feedback"]:
            for t in e["feedback"]["attempts"]:out.append('<p>'+escape(str(t["size_mm"])+" mm　"+t["reason"])+'</p>')
        out.append(f'<p>模型 {e["calls"]} 次　工具 {e["tools"]} 次　实布 {e["layouts"]} 次　写入 {e["writes"]} 次</p></section>')
    out.append('<a href="adaptive.json">预算、阶段与失败证据</a>')
    (path/"report.html").write_text("".join(out),encoding="utf8")
    return receipt

def audit(path,verify):
    rec=read(path/"adaptive.json")
    m=read(path/"manifest.json")
    if rec.get("version") in (28,29,30,31,32):
        from .challenge import audit as adjudicate
        return adjudicate(path,verify,rec,m)
    check(rec["status"]==m["status"]=="DELIVERED" and digest(rec)==m["adaptive_hash"] and
          rec["version"]==22 and rec["inputs"]["schematic"]==m["input_hash"],"delivery")
    history=[]
    episodes=rec["episodes"]
    cap=rec["budget"]
    check(rec["per_route_s"]==rec["seconds"]*.6/cap["layouts"],"per-route budget")
    last=0
    for i,e in enumerate(episodes):
        check(e["folder"]=="phase-"+str(i+1),"episode sequence")
        root=path/e["folder"]
        check(root.resolve().parent==path.resolve(),"unexpected phase folder")
        expected=context(root)
        check(all(e[k]==v for k,v in expected.items()),"episode changed")
        left=remaining(cap,episodes[:i])
        sub=read(root/"manifest.json")
        d=read(root/"design.json")
        fb=read(root/"fabrication.json")
        c=read(root/"chief.json")
        book=read(root/"joint.json")
        check(d["source_hash"]==m["input_hash"] and fb["verdict"]=="PASS" and
              sub["calls"]["B"]==0 and sub["adaptive_inputs"]==rec["inputs"] and
              sub["router_cap"]==rec["per_route_s"] and sub["regional"]["trials"]==left["layouts"]
              and sub["budget"]["calls"]==left["calls"] and sub["budget"]["writes"]==left["writes"]
              and c["max_tools"]==left["tools"] and left==e["before"] and min(left.values())>=0,"phase budget")
        check(last<=e["start_s"]<=e["end_s"] and abs(e["start_s"]+sub["budget"]["seconds"]-rec["seconds"])<.5,
              "time reset")
        last=e["end_s"]
        check(c["steps"][0]["frame"]["prior_failures"]==history,"missing feedback")
        for r in book["rows"]:
            check(changed(r,d,history),"reused failed geometry")
        if i+1<len(episodes):
            from .fabrication import audit as verify_fab
            from .topology import audit as verify_topology
            check(sha(root/"design.json")==sub["design_sha256"] and sha(root/"engineering.json")==sub["engineering_sha256"],"transition sources")
            verify_fab(root,d,sub)
            verify_topology(root,sub,d,book)
            from .regional import audit as verify_decisions
            check(sub["status"]=="REPLAN" and e["feedback"] and not book["selected"] and not (root/"delivery").exists(),
                  "unjustified switch")
            verify_decisions(root,sub,d,book)
            history.append(e["feedback"])
    check(rec["selected"]==e["folder"]==m["selected_phase"] and m["pcb"]==e["folder"]+"/"+sub["pcb"] and
        sub["status"]=="DELIVERED" and sub["verification"]==m["verification"],"wrong final phase")
    left=remaining(cap,episodes)
    check(left==rec["remaining"] and min(left.values())>=0 and
          m["calls"]=={"A":cap["calls"]-left["calls"],"B":0} and
          all(m[k]==cap[k]-left[k] for k in ("writes","layouts","tools")),"total budget")
    return verify(root)

