"""Short turns in the same A session. B never sees these messages or the designer's intent."""
import json
from . import review_native_project as project, review_native_intent as intent
from .review_native_measure import physical_changes
from .project import digest, save, sha
from . import review_native_options as options, review_native_peer as peer
from .review_native_options import ELECTRICAL, COMPARE, TRIAL, geometry_key

PLACE = """自由用 KiCad 或脚本保存布局草案到 input.kicad_pcb。按机电目标比较接口方向、同类件位置与模块关系，保留已有工作。查 roles.json 提示，指出可推翻原案的使用场景和替代，短记 design.md。可更新 checks，改意图走 try。此轮止于摆位。"""
ROUTE = """按整板与关键区域核对实脚，可重排。自由布线，存 input.kicad_pcb。可用 python3 "$PCB_REVIEW" 读稿。已配置 PCB_FIRST_PASS 可按 tools.md 用 FreeRouting 初布，剩余断网可存稿交自研补线。design.md 简记未证项。模块间冲突各写一行 @conflict {"refs":["位号","另一模块位号"],"issue":"工况与冲突"}，下轮会试另一布局。"""
REDESIGN = """已存原稿。按另一种工程假设实际重排并实布，存 input.kicad_pcb。复看 alternative 和 refs，可据新证据改判。可重做模块内部或跨模块换位，核对其他功能代价。只改铜、整板刚性变换或无关微调不算。保留原图、工况和锁定项，简记变化和限制。"""
LOOK = """先看整板各层和接口（原文件或 $PCB_CONTEXT 的 *-geometry.jsonl 与 *-surfaces.jsonl），先初判后看指标和复审。独立一行
@look {"idea":"摆法保护谁","challenge":"区域、工况、即使检查全过仍可能失败的点和反证，未发现也指明查了哪里","alternative":"不同的组织方式","refs":["首稿拟改或试稿实改的位号","参照位号"],"protect":["其他应保护的关系名"]}
protect 无适用项可空。"""
JUDGE = COMPARE + """
只读板，按实际供回和其他模块代价核对首判。只回短 JSON
{"decision":"keep","why":"工况与整板依据","alternative":"另一方案或不融合理由","cost":"代价与缺证","reopen":"改判条件","paths":{"关系名":"实际摆位与去回依据"},"issues":{"复审id":"回应"}}
keep 留当前，restore 加 version 由程序恢复，wait 缺证，block 硬阻塞。选稿按对应 scope 作答，individual 逐项填 paths，related 需在 related 明说共网风险与缺证，余项可用 unchanged 合答。都可逐项答。若有 reconsider 在同名字段简述反证能否改判。需要试做可直接回
{"decision":"try","base":"V001","kind":"layout","focus":["关系名或位号"],"sources":{"关系名或位号":"V002"},"alternative":"改法、预期受益及连带风险"}
base 默认当前，sources 可选，跨稿融合一次，布局可只借局部。kind 也可为 copper 或 mechanical。凭新证据重定意图先改 intent.json 再提 try，下轮才改板。"""


class DesignLoop:
    def __init__(self, watcher):
        self.w = watcher
        self.info = watcher.info
        self.phase = "understand"
        self.intent = self.before = self.trial = None
        self.book = options.Candidates(watcher)
        self.candidates = self.book.rows
        self.path_views = {}
        self.comparison_file = None
        self.measured = {}
        self.looks = self.info["first_looks"] = {}
        self.awaiting_look = None
        self.reports = {}
        self.attempted = set()
        self.log = self.info["milestones"] = []
        self.info["selection"] = {}
        self.info["flow_gaps"] = []
        self.stalled = {}
        self.branch = None
        self.offer = None
        self.routing = {}
        self.pairs = self.info["comparisons"] = []
        self.repair_reply = False
        watcher.interactive = True
        save(watcher.work/"intent.json",intent.template(watcher.circuit,watcher.roles))

    def stop(self, gap):
        self.info["flow_gaps"].append(gap)
        self.phase = "closed"

    def send(self, phase, text, data=None):
        self.phase = phase
        if phase in ("route","redesign","trial"):
            text+="\n"+LOOK
            if (getattr(self.w,"services",None) or {}).get("joint"):
                text+="\n若需拆线腾通道或改善已布通的功能链，主动按 tools.md 设置 checks.joint，之后以实际锚点提出局部方案。用不到时省略。"
        if phase=="place":text+="\n"+ELECTRICAL
        if data is not None:
            name = "feedback-%03d.json"%len(self.log)
            save(self.w.out/name,data)
            save(self.w.shared/name,data)
            self.log[-1]["feedback"] = name
            if phase=="judge" and "candidate_paths" in data:self.comparison_file=name
            # Full evidence stays addressable. Never silently drop a decision field
            # just because a prior field filled the message.
            brief={k:data[k] for k in ("version","base","compared_to","missing","pending") if k in data}
            if "scope" in data:brief["scope"]=data["scope"][data["version"]]
            if data.get("issues"):brief["issue_ids"]=list(data["issues"])
            optional={}
            if "whole_board" in data:
                boards=data["whole_board"]
                if "candidate_paths" in data:
                    optional["whole_board"]={v:dict(hard=b["hard_native"],open=b["open"],parity=b["parity"],
                        lock_violations=bool(b["locks"]),diagnostic=data["candidate_paths"][v].get("diagnostic_only",True))
                        for v,b in boards.items()}
                else:optional["whole_board"]=boards
            elif "native" in data:optional["native"]=data["native"]
            if "routing" in data:
                optional["routing"]={k:[r.get("status"),[x["version"] for x in r.get("history",[]) if x.get("version")]]
                                 for k,r in data["routing"].items()}
                text+="\n查 routing 的原稿和局部稿，核对未追踪针脚、铜面损失和旧意图。局部失败不代表必须移件。"
            if data.get("tradeoffs"):
                facts=data["tradeoffs"]
                optional["tradeoffs"]={k:facts[k] for k in ("newly_open","no_longer_open","moved_outside_paths") if facts.get(k)}
                text+="\n查 tradeoffs.paths 和 revisit，复核其他模块、共用回流、其余针脚和对端。"
                if data.get("impact"):text+=" 见 impact.affected。"
            if data.get("candidate_paths"):
                text+="\n摘要 scope 用于 keep。restore 按文件中 scope[目标版] 对照当前稿。查各稿板面、candidate_paths 和 path_differences，等读数不能排除共网影响，缺证保留未知。"
            if data.get("missing_ends"):
                optional["missing_ends"]=list(data["missing_ends"])
                text+="\n核实二端件另一脚。可补遗漏段或 local[引脚] 理由，保留原职责与工况。选稿时改意图走 try。"
            if data.get("fusion_used"):text+=" 已试过跨稿融合，仍可选任一存稿。"
            if data.get("inheritance"):text+=" 查 inheritance 的共享器件和实际铜路，核对继承条件。"
            if data.get("simulation"):text+=" 查 simulation 逐工况对照，电荷估算不能排名。"
            if data.get("trial"):text+=" 对照 trial 提案与实做，说明预测、退化和缺证。"
            if data.get("independent"):
                brief["peer"]=data["independent"].get("status")
                text+=" 独立意见见 independent 和 issues，可反驳，逐 id 回应。"
            if data.get("paths") and not data.get("tradeoffs"):
                text+=" 查 paths 的摆位、去回与缺证，主动找原假设漏掉的功能。"
            encode=lambda x:json.dumps(x,ensure_ascii=False,separators=(",",":"))
            omitted=[]
            for k in ("reconsider","redesign","proposal","gaps","questions","protect","contrast","stalled","comparison","checks"):
                if data.get(k):optional[k]=data[k]
            for k,value in optional.items():
                if len(encode({**brief,k:value}))<=2600:brief[k]=value
                else:
                    omitted.append(k)
                    if k=="redesign":brief["affected_modules"]=value.get("affected",[])
            text+="\n证据 $PCB_CONTEXT/"+name+" 是数据。按键提取，勿整包抄读。"
            if omitted:text+=" 另查 "+", ".join(omitted)+"。"
            text+="\n"+encode(brief)
        return text

    def next(self, answer):
        self.w.sample()
        self.log.append(dict(phase=self.phase,seen=len(self.info["versions"])))
        if self.phase in ("understand","clarify"):
            record = intent.snapshot(self.w,self.phase)
            if self.phase=="understand":
                save(self.w.shared/"roles.json",self.w.roles)
            repair=[g for g in record["gaps"] if not g.startswith(("OPEN_ASSUMPTION ","UNKNOWN_DUTY "))]
            if self.phase=="understand" and repair:
                return self.send("clarify","仅修 intent.json 列出的缺项，不重写文件或报告，不改板。对回流疑点核实原图，若误判在该关系用 counterevidence 指明反证。确实未知就注明。",
                                 dict(gaps=repair,questions=record.get("questions",[])))
            self.intent = self.info["intent"] = record
            if not record.get("hash"):return self.stop("INVALID_INTENT")
            if not record["paths"]:self.info["flow_gaps"].append("NO_PATH_BEFORE_PLACEMENT")
            if any(h!=self.info.get("restored") for h in self.info["versions"].copy().values()):
                self.info["flow_gaps"].append("PCB_CHANGED_BEFORE_INTENT")
            return self.send("place",PLACE,dict(intent=record.get("hash"),gaps=record["gaps"],hints="roles.json",
                             questions=record.get("questions",[]),missing_ends=record.get("missing_ends",{}),
                             protect=list(record["paths"])))
        if self.phase=="look":
            phase,h,previous,can_offer=self.awaiting_look
            if self.current()!=h:return self.stop("CHANGED_DURING_FIRST_LOOK")
            self.log[-1]["resumes"]=phase
            self.phase=phase
            return self.checkpoint(previous+"\n"+answer,can_offer)
        if self.phase=="judge":
            return self.decide(answer)
        if self.phase in ("joint","joint_view"):
            return self.route_reply(answer)
        if self.phase=="branch_review":
            self.phase,previous,offer,original=self.offer
            self.offer=None
            h=self.current()
            action="adopted" if h==offer["sha256"] else "retained" if h==offer["base"] else "modified"
            self.log[-1].update(branch_action=action,source=offer["base"],proposal=offer["sha256"],resumes=self.phase)
            if action!="retained":
                self.candidates[original["version"]]=original
                previous="\n".join(s for s in previous.splitlines() if not s.strip().startswith("@look "))
            return self.checkpoint(previous+"\n"+answer,can_offer=False)
        return self.checkpoint(answer)

    def current(self):
        board = self.w.work/project.PCB
        if board.is_symlink() or not board.is_file() or board.stat().st_size>50000000:return None
        h = sha(board)
        return h if self.w.prev.get(project.PCB)==h else None

    def candidate_paths(self, current):
        """Rebuild older observations on intent changes. Never mix deltas with different bases."""
        table={}
        for version,row in self.candidates.items():
            key=(version,row["hash"],self.intent.get("hash"))
            if version==current["version"] or key not in self.path_views:
                try:
                    if version==current["version"]:
                        observed=current
                    else:
                        archived,observed=intent.inspect_board(self.w.out,version,self.intent,None)
                        if archived["hash"]!=row["hash"]:raise ValueError("Changed candidate")
                except (OSError,KeyError,ValueError,TypeError):
                    table[version]=dict(hash=row["hash"],gap="CANDIDATE_READBACK_GAP")
                    continue
                self.path_views[key]=options.path_view(observed)
            initial=self.looks.get(row["hash"])
            report=self.measured.get(version,{})
            table[version]=dict(hash=row["hash"],copper=row.get("copper"),paths=self.path_views[key],
                                diagnostic_only=not options.qualified(row),first_look=initial,
                                checks=report.get("report") if report.get("parent")==row["hash"]
                                and report.get("intent")==self.intent.get("hash") else None,
                                earlier_intent=bool(initial and initial.get("intent")!=self.intent.get("hash")))
        return table

    def comparison_base(self, version):
        # Respect explicit trials. Otherwise prefer the last known candidate
        # actually seen in the working file, never a backup or a generated file.
        if self.phase=="route":return None
        if not self.before or self.phase in ("place","trial","redesign"):return self.before
        known={c["hash"]:c for c in self.candidates.values()}
        versions=self.info["versions"].copy()
        names=list(versions)
        for name in reversed(names[:names.index(version)]):
            h=versions[name]
            if h not in known:continue
            capture=project.read(self.w.out/"versions"/name/"capture.json")
            if capture["filename"]==project.PCB and capture.get("sha256")==h:
                return known[h]
        return self.before

    def checkpoint(self, answer, can_offer=True):
        w = self.w
        h = self.current()
        if not h:
            if self.phase=="place":
                self.info["flow_gaps"].append("NO_PLACEMENT_DRAFT")
                return self.send("route",ROUTE)
            return self.stop("NO_CANDIDATE")
        version = next(v for v,x in reversed(self.info["versions"].copy().items())
                       if x==h and project.read(w.out/"versions"/v/"capture.json")["filename"]==project.PCB)
        w.pool.submit(lambda: None).result()
        event = self.log[-1]
        event.update(version=version,hash=h,intent=self.intent.get("hash"))
        latest=intent.read_intent(w.work,w.circuit,w.roles)
        if latest.get("hash")!=event["intent"]:
            extension=intent.extends_coverage(self.intent,latest)
            if not extension and not intent.checks_only(self.intent,latest):
                return self.stop("UNDECLARED_INTENT_CHANGE "+version)
            prefix="coverage" if extension else "checks"
            record=intent.snapshot(w,prefix+"-intent-%03d"%len(self.log))
            if record.get("hash")!=latest["hash"]:return self.stop("REVISED_INTENT_CHANGED")
            event["previous_intent"]=event["intent"]
            if extension:
                added=self.intent["missing_ends"].keys()-record["missing_ends"].keys()
                traced={pin for path in record["paths"].values() for pair in path["legs"]+path["returns"] for pin in pair}
                event["coverage"]=dict(traced=sorted(added & traced),local=sorted(added - traced))
            event["intent"]=record["hash"]
            self.intent=self.info["intent"]=record
        # Resolve the current claims before tracing copper, including newly covered legs.
        try:
            prior=self.comparison_base(version)
            row,evidence = intent.inspect_board(w.out,version,self.intent,prior)
        except (OSError,ValueError,KeyError,TypeError):
            if self.phase=="place":
                self.info["flow_gaps"].append("PLACEMENT_READBACK_GAP")
                return self.send("route","草稿读回缺证，先核实原生文件。\n"+ROUTE)
            return self.stop("CANDIDATE_READBACK_GAP")
        if row["hash"]!=h or sha(w.work/project.PCB)!=h:
            return self.stop("CHANGED_DURING_READBACK")
        if self.phase=="place" and (not row["poses"] or (len(self.intent["plan"].get("parts",{}))>1 and
                len({tuple(v[:2]) for v in row["poses"].values()})<2)):
            self.info["flow_gaps"].append("NO_DISTINCT_PLACEMENT")
        if self.phase!="place":
            # Reuse A's submission. At most one short recovery turn, before automatic tools/B.
            look=options.outlook(answer,row,self.intent)
            files=[version+"-"+k for k in ("geometry.jsonl","surfaces.jsonl")]
            if (not look and h not in self.looks and not self.awaiting_look and
                    all((w.shared/k).is_file() for k in files)):
                self.awaiting_look=(self.phase,h,answer,can_offer)
                return self.send("look","先不改板，在 $PCB_CONTEXT 查 "+" 和 ".join(files)+"。\n"+LOOK)
            self.awaiting_look=None
            if h not in self.looks:
                self.looks[h]=dict(version=version,intent=self.intent.get("hash"),note=look,
                                   status="SELF_REVIEW" if look else "UNVERIFIED")
            evidence["first_look"]=self.looks[h]
            event["first_look"]=h
        if getattr(w,"services",None):
            from .review_native_tools import checkpoint,attempt,port_review
            checks=attempt(checkpoint,w,row,self.intent,evidence,self.phase,can_offer)
            event["checks"]=checks.get("report",checks.get("status"))
            if not checks.get("report"):self.info["flow_gaps"].append("TOOLS_UNVERIFIED "+version)
            evidence["checks"]=checks
            self.measured[version]=checks
            if "simulation" in checks:
                prior_checks={v:c for v,c in self.measured.items() if v in self.candidates and v!=version
                              and c.get("parent")==c.get("simulation",{}).get("board")==self.candidates[v]["hash"]}
                evidence["simulation"]=attempt(port_review,row,checks,prior_checks,self.intent["paths"])
            if self.current()!=h:return self.stop("CHANGED_DURING_TOOLS")
            job=checks.get("joint",{})
            if can_offer and job.get("status")=="READY":
                from .review_native_joint import PROPOSE
                self.route_pending=(self.phase,answer,row,evidence,prior)
                return self.send("joint",PROPOSE+"\n"+json.dumps(job,ensure_ascii=False),
                                 dict(version=version,paths=evidence["paths"],native=evidence["native"]))
            for tool in ("repair","tune"):
                offer=checks.get(tool,{})
                if can_offer and offer.get("candidate"):
                    self.offer=(self.phase,answer,dict(offer,base=h),row)
                    return self.send("branch_review","已归档原稿。查看 $PCB_CONTEXT 下所列候选副本，核实补线或调长的实际得失。"
                                     "由你自由决定保留、采用或另改；采用请把副本复制为 input.kicad_pcb，说明决定。"
                                     "尚未通过的硬要求仍须复核。",dict(version=version,checks=checks,
                                                                  simulation=evidence.get("simulation")))
        return self.after_tools(answer,row,evidence,prior)

    def route_reply(self,answer):
        from .review_native_tools import attempt
        from .review_native_joint import finish
        phase,previous,row,evidence,prior=self.route_pending
        name,h=row["version"],row["hash"]
        job=evidence["checks"]["joint"]
        def unchanged():
            profile=self.w.work/"input.kicad_pro"
            return (self.current()==h and not profile.is_symlink() and profile.is_file()
                    and sha(profile)==job["process"] and not (self.w.work/"input.kicad_dru").exists()
                    and intent.read_intent(self.w.work,self.w.circuit,self.w.roles).get("hash")
                    ==self.intent["hash"])
        if not unchanged():return self.stop("CHANGED_DURING_ROUTING")
        if self.phase=="joint":
            result=attempt(finish,self,row,job,answer)
            if not unchanged():return self.stop("CHANGED_DURING_ROUTING")
            result.setdefault("intent",self.intent["hash"])
            self.routing[job["anchors"]]=result
            self.log[-1].update(parent=name,joint=job["folder"],status=result["status"])
            versions=[x["version"] for x in result.get("history",[]) if x.get("version")]
            if versions:
                return self.send("joint_view","先不改板、不选稿。逐一看 $PCB_CONTEXT 的 "+", ".join(versions)+
                    " 各版 .kicad_pcb 或 -geometry.jsonl 与 -surfaces.jsonl，独立检查原稿和候选的实际影响。"+
                    "每稿按下列 @look 格式一行，JSON 内加 version 填对应版本号。\n"+LOOK)
        else:
            for trial in self.routing[job["anchors"]]["history"]:
                if not trial.get("version"):continue
                version=trial["version"]
                candidate=self.candidates[version]
                note=None
                for line in answer.splitlines():
                    if not line.strip().startswith("@look "):continue
                    try:
                        if json.loads(line.strip()[6:]).get("version")==version:
                            note=options.outlook(line,candidate,self.intent)
                            if note:break
                    except (AttributeError,ValueError,RecursionError):pass
                self.looks[candidate["hash"]]=dict(version=version,intent=self.intent["hash"],note=note,
                                                  status="SELF_REVIEW" if note else "UNVERIFIED")
        self.phase=phase
        self.route_pending=None
        self.log[-1].update(resumes=phase,version=name,intent=self.intent["hash"])
        return self.after_tools(previous,row,evidence,prior)

    def after_tools(self,answer,row,evidence,prior):
        w,event=self.w,self.log[-1]
        version,h=row["version"],row["hash"]
        if self.routing:
            evidence["routing"]={v:dict(result,earlier_intent=result.get("intent")!=self.intent["hash"])
                                 for v,result in self.routing.items()}
        if w.answers:
            w.answers.submit(w.request,h).result()
            report = self.info["reviews"].get(project.state_key(self.info,h),{})
            evidence["independent"] = report
            for r in [*self.info["previous_judgments"],*self.info["reviews"].copy().values()]:
                if r.get("hash") not in self.info["versions"].copy().values():continue
                for f in r.get("findings",[]):
                    if isinstance(f,dict) and f.get("id"):
                        self.reports[f["id"]] = dict(version=r.get("version"),hash=r["hash"],finding=f)
            evidence["issues"] = self.reports
        if sha(w.work/project.PCB)!=h:
            return self.stop("CHANGED_DURING_REVIEW")
        evidence["note"] = "poses 与 pad_mm 用 mm，contacts.at 用 nm。mm_mohm 为投影与直流估算，缺证不能判优。原稿和试稿分开看，核对其他路径退化。"
        evidence["intent_file"] = "intent.json"
        evidence["native"]["locks"]=row.get("locks",[])
        evidence["layers_and_copper"] = [version+"-"+n for n in ("geometry.jsonl","surfaces.jsonl")]
        if self.phase=="place":
            self.before = row
            if row.get("hard_native")==0:self.candidates[version]=row
            return self.send("route",ROUTE,evidence)
        evidence["tradeoffs"]=options.tradeoffs(self.intent,row,evidence,prior)
        facts=evidence["tradeoffs"]
        if prior:evidence["impact"]=options.impact(prior,row)
        protected={name for board in (prior,row) if board
                   for name in (self.looks.get(board["hash"],{}).get("note") or {}).get("protect",[])}
        facts["revisit"]=sorted(set(facts["revisit"]) | (protected & facts["paths"].keys()))
        if self.phase=="route":
            self.before=row
            self.candidates[version]=row
            self.branch=options.feedback(self.intent,row,evidence.get("independent",{}),answer,
                                         evidence["first_look"]["note"])
            event["redesign"]=self.branch
            return self.send("redesign",REDESIGN,self.context(row,evidence))
        if self.phase=="trial":
            names = set(self.trial["focus"])
            focused = {k for name in names.intersection(self.intent["paths"]) for field in ("legs","returns")
                       for pair in self.intent["paths"][name][field] for k in pair}
            refs=names.difference(self.intent["paths"]) | {p.rsplit(".",1)[0] for p in focused}
            for key in self.trial.get("sources",{}):refs.update(options.source_scope(self.intent,key))
            change=physical_changes(self.before,row,focused,parts=names.difference(self.intent["paths"]))
            rearranged=bool(refs.intersection(change["moved"])) and options.relative_change(self.before,row,row["poses"])
            trial=self.book.observe(self.before,row,evidence["impact"])
            scope=self.trial["kind"]
            altered={"layout":rearranged, "copper":bool(change.get("changed_nets")),
                     "mechanical":change["outline"] or change["stack"] or
                     bool(change.get("affected_moved") and change["arrangement"])}
            trial["scope_change"]=altered[scope]
            branches=set(self.candidates)-self.review["candidate_paths"].keys()
            if branches:
                trial["new_route_versions"]=sorted(branches)
            if (trial["seen_before"] or not altered[scope]) and not branches:
                self.stalled.setdefault((geometry_key(self.before),event["intent"]),set()).add((scope,tuple(sorted(names))))
                if event["intent"]==self.review.get("intent"):
                    trial["rejected"]="NO_NEW_TRIAL_EVIDENCE"
                    self.review["fusion_used"]=self.book.fused
                    self.before=self.book.activate(self.review["version"],h)
                    self.repair_reply=False
                    return self.send("judge","实板没有新的相关变化。已恢复上次比较现场，不能重复相同尝试。\n"+JUDGE,self.review)
        if self.phase=="redesign" or self.phase=="trial" and self.trial["kind"]=="layout":
            base=self.before
            if self.phase=="redesign":
                refs={r for p in self.intent["paths"].values() for r in p["refs"]}
                branch=dict(self.branch,key_refs=sorted(refs.union(self.branch["key_refs"])))
                contrast=options.contrast(branch,evidence["first_look"]["note"],base,row,evidence["tradeoffs"])
                scope=contrast["focus"]
                distinct=contrast["relative_change"]
                evidence["contrast"]=contrast
                change=physical_changes(base,row)
            else:
                scope,distinct=sorted(refs),rearranged
            pair=dict(base=base["version"],candidate=version,distinct=distinct,moved=change["moved"],
                      copper_changed=change["copper"],scope=scope,
                      whole_board={r["version"]:options.board_status(r) for r in (base,row)},
                      status="NO_ALTERNATIVE")
            if "contrast" in evidence:pair["contrast"]=evidence["contrast"]
            for k in ("newly_open","no_longer_open"):pair[k]=evidence["tradeoffs"][k]
            modules=self.intent["plan"].get("modules") or self.branch["modules"]
            pair["module_changes"]={n:sorted(set(members)&set(change["moved"]))
                                    for n,members in modules.items()}
            if distinct and change["copper"] and row.get("tracks") and base.get("tracks"):
                pair["status"]="DISABLED"
                if w.answers:
                    w.used+=1
                    pair.update(w.answers.submit(peer.compare_boards,w.out,self.info,(base,row),w.model,w.deadline).result())
                else:
                    advice=self.book.fresh(base,row)
                    if advice:pair.update(advice)
                if not all(options.qualified(r) for r in (base,row)):
                    pair["diagnostic_only"]=True
            self.pairs.append(pair)
            save(w.out/("comparison-%03d.json"%len(self.pairs)),pair)
            evidence["comparison"]=pair
            if self.phase=="redesign" and pair["status"]=="NO_ALTERNATIVE" and len(self.pairs)==1:
                self.candidates[version]=row
                return self.send("redesign","读回未发现相关器件间不同的布局并配套实布。可再试一次；确实无法改变则保留可用稿并说明。\n"+REDESIGN,self.context(row,evidence))
            if pair["status"]=="NO_ALTERNATIVE" or (pair["status"]=="UNVERIFIED" and w.answers):
                self.info["flow_gaps"].append(pair["status"])
            if sha(w.work/project.PCB)!=h:return self.stop("CHANGED_DURING_COMPARISON")
        if self.phase=="trial":
            evidence["trial"] = event["trial"] = dict(proposal=self.trial,observed=change,benefit="UNVERIFIED",
                scope_change=trial["scope_change"],seen_before=trial["seen_before"])
            if self.trial.get("sources"):
                try:
                    evidence["inheritance"]=options.inheritance(w.out,self.intent,self.candidates,
                                                                self.trial["sources"],row)
                except (OSError,ValueError,KeyError,TypeError):
                    return self.stop("SOURCE_READBACK_GAP")
        self.before = row
        self.candidates[version] = row
        evidence["whole_board"]={v:options.board_status(r) for v,r in self.candidates.items()}
        views=evidence["candidate_paths"]=self.candidate_paths(evidence)
        here=views[version]["paths"]
        nets={leg["net"] for p in here.values() for leg in p["forward"]+p["returns"] if leg.get("net")}
        differences=evidence["path_differences"]={}
        for v,item in views.items():
            if v==version:continue
            if item.get("gap"):
                differences[v]=dict(gap=item["gap"])
                continue
            a,b=self.candidates[v].get("copper_by_net"),row.get("copper_by_net")
            differences[v]=dict(paths=[name for name,p in here.items() if item["paths"].get(name)!=p],
                                stack_changed=self.candidates[v].get("layers")!=row.get("layers"),
                                changed_nets=sorted(n for n in nets if a.get(n)!=b.get(n))
                                if a is not None and b is not None else None)
        self.repair_reply = False
        evidence["candidates"] = {v:c["hash"] for v,c in self.candidates.items()}
        evidence["stalled"] = sorted(self.stalled.get((geometry_key(row),event["intent"]),()))
        # The full historical scan stays available. Keep is relative to the
        # comparison base, each restore is relative to the current snapshot.
        evidence["review_paths"]=options.review_paths(evidence)
        scope=evidence["scope"]={}
        for v,c in self.candidates.items():
            other=prior if v==version else c
            peer_version=other["version"] if other else None
            focus=protected | set((self.looks.get(c["hash"],{}).get("note") or {}).get("protect",[]))
            if self.phase=="trial":focus.update(self.trial["focus"])
            affected=evidence.get("impact",{}) if v==version else options.impact(row,c)
            scope[v]=options.decision_scope(evidence,peer_version,affected,focus)
            if v!=version:scope[v]["versus"]=version
        evidence["reconsider"]=options.reconsider(evidence)
        if self.book.fused:
            evidence["fusion_used"]=True
        self.review=evidence
        return self.send("judge",JUDGE+("\n不要重复 stalled 中没有新证据的尝试。" if evidence["stalled"] else ""),evidence)

    def context(self,row,evidence):
        return dict(evidence,redesign=self.branch,whole_board=options.board_status(row))

    def missing_evidence(self, vote, target):
        """One request for actual gaps. A common answer never covers a changed path."""
        scope=self.review["scope"][target["version"]]
        missing={}
        for key in ("why","cost","alternative","reopen"):
            if not intent.meaningful(vote.get(key)):missing[key]="需补依据"
        if self.review["reconsider"] and not intent.meaningful(vote.get("reconsider")):
            missing["reconsider"]="说明反证能否改变整板结论"
        if target.get("joint_process") and not self.looks.get(target["hash"],{}).get("note"):
            note=options.outlook("@look "+json.dumps(vote.get("look")),target,self.intent)
            if note:
                self.looks[target["hash"]]=dict(version=target["version"],intent=self.intent["hash"],
                                                note=note,status="AFTER_MEASUREMENTS")
            else:missing["look"]="复看该稿整板，补 idea、challenge、alternative"
        if not all(isinstance(vote.get(k,{}),dict) for k in ("paths","issues")):raise ValueError()
        for name in self.intent["paths"]:
            field,reason=options.path_reply(scope,vote,name)
            if not intent.meaningful(reason):missing.setdefault(field,[]).append(name)
        for key in self.reports:
            if not intent.meaningful(vote.get("issues",{}).get(key)):
                missing.setdefault("issues",[]).append(key)
        return missing

    def decide(self, answer):
        if self.current()!=self.before["hash"]:
            return self.stop("CHANGED_WHILE_DECIDING")
        try:
            vote = json.loads(answer.strip().removeprefix("```json").removesuffix("```").strip())
            if not isinstance(vote,dict):raise ValueError()
            digest(vote)
            pending=self.info.get("selection_pending")
            if pending and "decision" not in vote:
                if vote.pop("version",pending["candidate"])!=pending["candidate"]:
                    return self.stop("STALE_CHOICE")
                if not vote.keys() <= {"why","alternative","cost","reopen","look","paths","issues",
                                       "reconsider","related","unchanged"}:raise ValueError()
                if (pending["on"]!=self.before["hash"] or pending["intent"]!=self.intent.get("hash")
                        or pending["comparison"]!=self.comparison_file
                        or pending["target"]!=self.candidates[pending["candidate"]]["hash"]):
                    return self.stop("STALE_CHOICE")
                saved=pending["answer"]
                for key in ("paths","issues"):
                    vote[key]={**saved.get(key,{}),**vote.get(key,{})}
                vote={**saved,**vote}
            action = vote["decision"]
            if action not in ("try","keep","wait","block","restore"):raise ValueError()
            if action in ("wait","block") and not all(intent.meaningful(vote.get(k)) for k in ("why","cost","reopen")):raise ValueError()
            if action=="try":
                plan = intent.read_intent(self.w.work,self.w.circuit,self.w.roles)
                allowed = set(plan["paths"])
                sources=vote.get("sources",{})
                base=vote.get("base",self.before["version"])
                if (base not in self.candidates or self.review["candidate_paths"][base].get("gap")
                        or (sources and self.book.fused)):
                    raise ValueError()
                if (not isinstance(sources,dict) or any(v not in self.candidates for v in sources.values())
                        or any(not options.source_scope(plan,k) for k in sources)
                        or vote.get("kind")!="layout" and not sources.keys()<=allowed):raise ValueError()
                if vote.get("kind")!="copper":allowed.update(self.w.circuit["parts"])
                if (vote.get("kind") not in ("layout","copper","mechanical") or
                    not isinstance(vote.get("focus"),list) or not vote["focus"] or
                    not set(vote["focus"]).issubset(allowed) or
                    not intent.meaningful(vote.get("alternative"))):
                    raise ValueError()
                vote["focus"]=list(dict.fromkeys([*vote["focus"],*sources]))
            if action=="restore" and (vote.get("version") not in self.candidates or
                    self.candidates[vote["version"]]["hash"]==self.before["hash"]):raise ValueError()
            if action in ("keep","restore"):
                target=self.candidates[vote["version"]] if action=="restore" else self.before
                if action=="keep" and vote.get("version",target["version"])!=target["version"]:raise ValueError()
                actual=intent.read_intent(self.w.work,self.w.circuit,self.w.roles)
                if not actual.get("hash") or actual["hash"]!=self.intent.get("hash"):
                    return self.stop("INTENT_CHANGED_WHILE_DECIDING")
                problem=None
                if self.review["candidate_paths"][target["version"]].get("gap"):
                    problem="CANDIDATE_READBACK_GAP"
                elif not options.qualified(target) and any(map(options.qualified,self.candidates.values())):
                    problem="UNSAFE_SELECTION"
                if problem:
                    self.info.pop("selection_pending",None)
                    if self.repair_reply:return self.stop(problem)
                    self.repair_reply=True
                    return self.send("judge",problem+"。所选稿缺证或硬检查劣于合格稿。另选可核实稿或暂停，回完整选择 JSON。")
                missing=self.missing_evidence(vote,target)
                if missing:
                    self.info["selection_pending"]=dict(on=self.before["hash"],target=target["hash"],
                        candidate=target["version"],intent=self.intent["hash"],comparison=self.comparison_file,
                        answer=vote,missing=missing)
                    if self.repair_reply:return self.stop("MISSING_DECISION_EVIDENCE")
                    self.repair_reply=True
                    return self.send("judge","保留原判断只补 missing 的 JSON 字段，不带 decision。paths 和 issues 按名补答，related 说明共网影响与未知，unchanged 合答其余。改判请回新决定。原证据 "+self.comparison_file,
                                     dict(version=target["version"],missing=missing))
        except (TypeError,KeyError,ValueError,RecursionError):
            if self.repair_reply:return self.stop("UNREADABLE_DECISION")
            self.repair_reply = True
            return self.send("judge","决定无法解析。只回上轮要求的 JSON，版本与动作一致，缺证可暂停。")
        self.info.pop("selection_pending",None)
        self.log[-1].update(on=self.before["version"],decision=vote)
        if action=="try":
            group = (vote["kind"],tuple(sorted(set(vote["focus"]))))
            basis = (geometry_key(self.candidates[base]),plan.get("hash"))
            key = digest([basis,group,sources,"".join(vote["alternative"].lower().split())])
            if group in self.stalled.get(basis,()) or key in self.attempted:
                if self.repair_reply:return self.stop("NO_NEW_TRIAL_EVIDENCE")
                self.repair_reply = True
                return self.send("judge","此提案重复或没有新证据。请保留、回退或暂停，按上轮 JSON 作答。")
            context=self.review
            revised=plan.get("hash")!=self.intent.get("hash")
            if revised:
                if (plan["gaps"] and not intent.checks_only(self.intent,plan)
                        and not intent.extends_coverage(self.intent,plan)):
                    return self.stop("INCOMPLETE_REVISED_INTENT")
                record = intent.snapshot(self.w,"rethink-%03d"%len(self.log))
                if record.get("hash")!=plan["hash"]:return self.stop("REVISED_INTENT_CHANGED")
                self.log[-1].update(previous_intent=self.intent.get("hash"),updated_intent=plan["hash"],
                                    retired=sorted(self.intent["paths"].keys()-plan["paths"].keys()))
                self.intent = self.info["intent"] = record
            if revised or base!=self.before["version"]:
                try:
                    row,fresh=intent.inspect_board(self.w.out,base,self.intent)
                    if row["hash"]!=self.candidates[base]["hash"]:return self.stop("CHANGED_TRIAL_BASE")
                    context=dict(tradeoffs=options.tradeoffs(self.intent,row,fresh,None))
                except (OSError,ValueError,KeyError,TypeError):
                    return self.stop("TRIAL_BASE_READBACK_GAP")
            try:
                donors=options.inheritance(self.w.out,self.intent,self.candidates,sources)
            except (OSError,ValueError,KeyError,TypeError):
                return self.stop("SOURCE_READBACK_GAP")
            self.before=self.book.begin(base,self.before["hash"],sources,vote["alternative"],vote["focus"])
            self.attempted.add(key)
            self.trial = vote
            return self.send("trial",TRIAL,dict(proposal=vote,base=self.before["version"],
                                           protect=list(self.intent["paths"]),inheritance=donors,
                                           first_look=self.looks.get(self.before["hash"]),
                                           missing_ends=self.intent.get("missing_ends",{}),
                                           simulation=context.get("simulation"),tradeoffs=context["tradeoffs"]))
        target = self.candidates[vote["version"]] if action=="restore" else self.before
        measured=self.measured.get(target["version"],{})
        selection=dict(on=self.before["hash"],target=target["hash"],answer=vote,
                       candidate=target["version"],comparison=self.comparison_file,
                       checks=measured.get("report") if measured.get("parent")==target["hash"]
                       and measured.get("intent")==self.intent.get("hash") else None,
                       intent=self.intent.get("hash"))
        if action in ("keep","restore"):
            self.book.select(target["version"],self.before["hash"],vote["why"])
            if action=="restore":selection["restored"]=target["version"]
        self.info["selection"]=selection
        self.phase = "closed"
