"""Planner loop with isolated review, immutable proposals and verified publication."""
from pathlib import Path
import time, json, shutil, os
from .project import save,sha,canonical,digest,import_design,bridge,execute,CLI
from .models import Models,StopRun,PLAN,ACT,validate_action,validate_plan
from .placement import compare,understand,VARIANTS
from .kernel import Kernel,ascii_diff
from .geometry import check_before_route,errors,transform,overlap
from .views import facts,review_bundle,spatial
from .router import route,NoRoute
from .rulebook import attach,signature,public_constraints
from . import engineering as eng, recovery, circuits
from . import freerouting, vendor, causal, pdn

def issue_ticket(d,plan,candidate):
    return digest({"source":d["source_hash"],**({"topology":True} if d.get("topology") else {}),"contract":d["c"],"library":d["items"],
                   "circuits":d.get("circuit_policy"),"intent":d.get("intent"),"priority":d.get("route_first"),"context":d["context"],"rules":signature(d),"router":d["router"],"plan":plan,"candidate":candidate})

class Agent:
    @staticmethod
    def route_two_layer(pcb, out, electrical, seed=20261231, seconds=45, topology="joint"):
        """Native joint topology search on the uniform, zone-free two-layer profile."""
        from .unified.twolayer import route_board
        return route_board(pcb, out, electrical, seed, seconds, topology)

    @staticmethod
    def repair_incremental(pcb, out, policy=None, nets=(), seconds=300, strategy="joint"):
        """Repair disconnected signal components without removing existing copper."""
        from .incremental_route import Incremental
        return Incremental(pcb, out, {} if policy is None else policy, nets, seconds, strategy).run()

    @staticmethod
    def repair_signal(pcb, out, net, protect=(), seconds=300, engine="native", planner="local"):
        """Route a signal without placement or changing any other net's fixed copper."""
        from .guarded_route import Session
        from .models import http_call
        if planner not in ("local", "deepseek-flash") or (engine != "native" and planner != "local"):
            raise ValueError("Unsupported planner/engine combination")
        root = Path(out).resolve()

        def advise(state, timeout):
            # No file access, history from other tasks, drawing primitives or rule overrides.
            prompt = ("You are the routing planner for a single unconnected signal on a frozen "
                      "two-sided board. Select one maze routing action for this round. Preserve "
                      "all previous connections and protected pours. Choose a terminal as tree "
                      "root (zero-based index), a via penalty in mm, first width by zero-based "
                      "index, and extra margin around learned copper paths in mm. The kernel "
                      "tries remaining legal widths when unreachable. Avoid repeating failed "
                      "strategies. Output just JSON with root, via (2, 3, 5 or 8), width, "
                      "margin (0, 0.05, 0.1 or 0.15) and reason (one short sentence).")
            config = dict(base_url="https://api.deepseek.com",model="deepseek-flash",
                          key=os.environ["DEEPSEEK_API_KEY"])
            action, tokens = http_call(config, prompt, state, timeout)
            if (not isinstance(action, dict) or type(action.get("root")) is not int
                    or not 0 <= action["root"] < state["pins"]
                    or type(action.get("width")) is not int
                    or not 0 <= action["width"] < len(state["widths"])
                    or action.get("via") not in (2,3,5,8)
                    or type(action.get("margin")) not in (int,float)
                    or action["margin"] not in (0,.05,.1,.15)):
                raise ValueError("Invalid model action")
            return dict(root=action["root"], via=action["via"], width=action["width"],
                        margin=action["margin"], reason=str(action.get("reason",""))[:300],
                        tokens=tokens)

        return Session(pcb,root,net,protect,seconds).run(
            engine, advise if planner=="deepseek-flash" else None)

    def __init__(self,opts):
        self.opts=opts
        self.chief=None
        if opts.writes is None:opts.writes=3*(1+opts.optimize_rounds) if getattr(opts,'chief',False) else 4
        self.local_mode=getattr(opts,"local_search",False)
        self.path=Path(opts.out).resolve()
        self.path.mkdir(parents=True,exist_ok=False)
        self.start=time.monotonic()
        self.deadline=self.start+opts.seconds
        self.version=0
        self.pool={}
        self.history=[]
        self.reviews=[]
        self.failed={}
        self.repairs=[]
        self.engineering={}
        self.preferred=None
        self.last_wire=None
        self.selected=None
        self.last={}
        self.physical=None
        self.rule_issues=[]
        self.evidence=self.path/"evidence"
        self.manifest={"driver":opts.driver,"source":str(Path(opts.schematic).resolve()),
                       "live_api":opts.driver=="api","status":"STARTED","mode":"planner",
                       "approval":"ticket" if opts.approve else "copilot" if opts.copilot else "autopilot",
                       "budget":{"calls":opts.calls,"reviews":opts.reviews,"seconds":opts.seconds,"writes":opts.writes}}
        self.writes=0
        self.replay=[]
        self.staged_hashes={}
        save(self.path/"manifest.json",self.manifest)

    def log(self,stream,**event):
        with (self.path/(stream+".jsonl")).open("a",encoding="utf8") as f:
            f.write(canonical({"state_version":self.version,**event})+"\n")
            f.flush()
            os.fsync(f.fileno())

    def check(self):
        if time.monotonic()>self.deadline: raise StopRun("BUDGET_EXCEEDED","Task time")

    def init(self):
        o=self.opts
        self.chief=None
        if getattr(o,"adaptive",False):
            from .adaptive import inputs
            self.manifest.update(adaptive_inputs=inputs(o),router_cap=o.router_cap)
        self.models=Models(o,self.log,self.deadline)
        self.sch=Path(o.schematic).resolve()
        raw=json.loads(Path(o.contract).read_text()) if o.contract else {}
        if not isinstance(raw,dict): raise ValueError("Contract must be an object")
        d=import_design(self.sch,raw,self.path,getattr(o,"library_map",None))
        if d.get("sheets") or d.get("library_exceptions"):
            self.manifest.update(sheets=d.get("sheets",{}),library_exceptions=d.get("library_exceptions",{}),release=False)
        if getattr(o,"adaptive",False):
            d["access_version"]=self.manifest["access_version"]=23
            d["integrity_version"]=self.manifest["integrity_version"]=24
            d["placement_version"]=self.manifest["placement_version"]=25
            d["joint_search_version"]=self.manifest["joint_search_version"]=27
            d["exploration_version"]=self.manifest["exploration_version"]=26
        d["context"]={ext:sha(self.sch.with_suffix(ext)) for ext in (".kicad_pro",".kicad_dru")
                      if self.sch.with_suffix(ext).is_file()}
        extra=json.loads(Path(o.rules_profile).read_text()) if o.rules_profile else {}
        if "layers" in extra and "layers" not in raw:
            if extra["layers"] not in (2,4):raise ValueError("Unsupported rule stack")
            d["c"]["layers"]=extra["layers"]
        if getattr(o,"engineer",False):d.update(pdn_version=1,protected_version=1)
        if self.local_mode:
            from .electrical import enabled
            if enabled(o) or getattr(o,"adaptive",False):d.update(electrical_version=19,joint_version=19)
        if getattr(o,"joint",False):
            from .objectives import identify
            d["joint"]=identify(d)
            if getattr(o,"power",False):
                from .power import identify as power_intent
                d["return_pin_policy"]="ground-function-v1"
                d["power"]=power_intent(d)
                if getattr(o,"topology",False):
                    from .topology import POLICY
                    d.update(topology=True,decision_policy=POLICY)
        if hasattr(o,"challenge"):
            from .quality import retrieve,features
            d.update(module_version=30,incremental_version=31,decision_version=32,challenge=o.challenge,quality_limits=o.eligibility,workpiece=o.workpiece,
                     lessons=retrieve(o.experience_bank,d["source_hash"],features(d)))
        if getattr(o,"engineer",False):d["causal"]=True
        if getattr(o,"paired_review",False):self.manifest["paired_review"]=True
        freerouting.infer_fanout(d,o,raw,extra)
        attach(d,extra)
        if o.rules_profile:
            from .rulebook import copy_evidence
            copy_evidence(extra,Path(o.rules_profile).resolve().parent,self.evidence)
        save(self.path/"extra-rules.json",extra)
        self.d=d
        self.manifest.update(kernel_version="planner-0.14" if d.get("protected_version") else "planner-0.13" if d.get("pdn_version") else "planner-0.12" if d.get("causal") else "planner-0.11" if d.get("decision_policy") else "planner-0.10" if d.get("topology") else "planner-0.9" if d.get("power") else "planner-0.8" if d.get("joint") else "planner-0.7",source_hash=d["source_hash"],kicad=execute([CLI,"version"]))
        c=d["c"]
        boxes={}
        for r,pose in c["fixed"].items():
            b=transform(d["items"][r]["bbox"],pose)
            if any(overlap(b,k) for k in c['keepouts']) or any(overlap(b,k,c["gap"]) for k in boxes.values()):
                raise StopRun("REFUSED","Fixed part conflicts with keepout or another fixed part: "+r)
            w,h=c["size"] or c["max_size"]
            if min(b[0],b[1],w-b[2],h-b[3])<c["edge"]:
                raise StopRun("REFUSED","Fixed footprint outside allowed boundary: "+r)
            boxes[r]=b
        if self.local_mode:
            self.manifest["regional"]=dict(version=17,trials=1+o.optimize_rounds)
            d["regional"]=True
            d["wave_version"]=16
            d["fabrication_version"]=17
            from .fabrication import inspect
            profile=json.loads(Path(o.fab_profile).read_text()) if getattr(o,"fab_profile",None) else {}
            inspection=inspect(d,self.sch,profile)
            save(self.path/"fabrication.json",inspection)
            d["fabrication_hash"]=self.manifest["fabrication_hash"]=digest(inspection)
            self.manifest["regional"].update(review_policy="disabled" if getattr(o,"chief",False) else "on-demand")
            self.log("events",event="fabrication",verdict=inspection["verdict"],count=len(inspection["issues"]))
            if inspection["issues"]:
                raise StopRun("FAB_BLOCKED","制造预检发现 %d 处冲突，未启动布局布线。"%len(inspection["issues"]))
            if getattr(o,"chief",False):
                from .chief import Director
                self.chief=Director(self,d)
                self.design_schemes(d,raw,extra)
            else:
                from copy import copy
                self.opts=copy(o)
                self.opts.driver="rules"
                try:self.design_schemes(d,raw,extra)
                finally:self.opts=o
        else:self.design_schemes(d,raw,extra)
        self.log("events",event="proposals",candidates=compare(self.pool.values()))
        if o.propose_only:raise StopRun("PROPOSED","已完成机电方案比较，尚未布线。")
        self.review("proposal",self.pool[self.best()])

    def design_schemes(self,base,raw,extra):
        o=self.opts
        a=eng.analyze(base,raw,extra)
        if base.get("fabrication_version"):
            from .fabrication import filter_stacks
            filter_stacks(a,json.loads((self.path/"fabrication.json").read_text()))
        if base.get("pdn_version"):a["paths"]=pdn.paths(base,a["circuits"])
        if base.get("causal"):
            a["causal"]=dict(observations=causal.concerns(base),test="pad_span_mm vs whole_net_mm, vias, terminal_count")
            a["open_items"].extend(q["observation"]+q["action"] for q in a["causal"]["observations"])
        if base.get("joint"):a["joint"]=base["joint"]
        if base.get("power"):a["power"]=base["power"]
        manuals=vendor.resolve(base,a,getattr(o,"datasheets","auto"),self.deadline)
        if self.chief:a["paths"]=pdn.paths(base,a["circuits"])
        self.manuals=a["manuals"]=manuals
        save(self.path/"manuals.json",manuals)
        self.manifest["manuals_hash"]=base["manuals_hash"]=digest(manuals)
        self.log("events",event="datasheets",mode=manuals["mode"],parts=manuals["parts"])
        if manuals["blocked"]:raise StopRun("CLARIFY","资料冲突，需核实器件。"+" / ".join(manuals["blocked"]))
        inferred=understand(base)
        if not o.no_circuit_policy:inferred=circuits.grouping(base,inferred,a["circuits"])
        baseline=validate_plan(base,dict(strategy="按连接关系分组，先保留项目叠层，再比较板面积、线长和通道负载。",
                              blocks=inferred["blocks"],roles={r:v["role"] for r,v in inferred["roles"].items()}))
        def receive(msg):
            if not isinstance(msg,dict):raise ValueError("Expected a plan")
            exclude={"options","circuit_order","manual_focus"}
            if base.get("causal"):exclude.add("hypotheses")
            if base.get("pdn_version"):exclude.add("tests")
            plan=validate_plan(base,{k:v for k,v in msg.items() if k not in exclude})
            if base.get("causal"):plan["hypotheses"]=causal.bind(base,msg.get("hypotheses",[]))
            if base.get("pdn_version"):plan["tests"]=pdn.tests(a["paths"],msg.get("tests",[]))
            plan["circuit_order"]=circuits.validate_order(a["circuits"],msg.get("circuit_order",[]))
            plan["manual_focus"]=circuits.validate_focus(a["circuits"],msg.get("manual_focus",{}))
            options=msg.get("options",eng.default_options(base,a,plan))
            return dict(plan=plan,options=eng.validate_options(options,base,a),
                        origin=o.driver if "options" in msg else "rules")
        frozen=None
        if o.approve:
            frozen=json.loads(Path(o.approve).read_text())
            try:
                source=frozen["source_plan"]
                self.source_plan=receive(dict(source["plan"],options=source["options"]))
                self.source_plan["origin"]=source["origin"]
            except (KeyError,ValueError,TypeError):
                raise StopRun("STOPPED","E_STALE_APPROVAL")
        elif self.chief:
            self.source_plan=self.chief.plan(base,a,baseline,receive)
        elif o.driver=="rules":
            self.source_plan=receive(baseline)
        else:
            self.source_plan=self.models.ask("A","plan",PLAN+(causal.PLAN if base.get("causal") else "")+(pdn.PROMPT if base.get("pdn_version") else ""),dict(**facts(base),heuristics=inferred,engineering=a,
                                     example_options=eng.default_options(base,a,baseline)),receive)
        source=self.source_plan
        path=self.path/"schemes"
        path.mkdir()
        book,states=eng.trials(base,source["plan"],a,source["options"],extra,o,path,self.check)
        self.engineering=book
        book["origin"]=source["origin"]
        book["circuit_order"]=source["plan"]["circuit_order"]
        book["circuit_enabled"]=not o.no_circuit_policy
        save(self.path/"source-plan.json",source)
        save(self.path/"engineering.json",book)
        first=book["recommended"]
        if not states:
            if frozen:raise StopRun("STOPPED","E_STALE_APPROVAL")
            raise StopRun("STOPPED","没有方案通过限次试排和布前体检，请查看 engineering.json。")
        self.d,_,_,preview=states[first]
        if not frozen:self.review("engineering",preview)
        if frozen:
            pick=frozen["scheme"]
            if pick["id"] not in states:raise StopRun("STOPPED","E_STALE_APPROVAL")
        elif self.chief:
            pick=self.chief.choose(book,states)
        elif o.scheme:
            if o.scheme not in states:raise StopRun("REFUSED","指定方案未通过试排或与其他方案重复。")
            pick=dict(id=o.scheme,reason="按显式选择采用可行方案。")
        elif o.driver=="rules":
            pick=dict(id=first,reason=book["comparison"]["ranking"])
        else:
            pick=self.models.ask("A","choose_scheme",eng.CHOICE,dict(**book,feasible_ids=list(states),
                advisory=self.reviews[-1]["findings"] if self.reviews else []),lambda msg:eng.choice(msg,states))
        self.d,self.plan,spec,p=states[pick["id"]]
        d=self.d
        book["selected"]=pick
        self.manifest["scheme"]=pick
        self.manifest["circuit_hash"]=digest(d["circuit_policy"])
        save(self.path/"circuit-policy.json",d["circuit_policy"])
        self.log("events",event="scheme",**pick)
        d["intent"]["choice"]=pick
        self.kernel=Kernel(d,self.plan)
        if frozen:
            p=frozen["candidate"]
            if frozen.get("plan")!=self.plan:raise StopRun("STOPPED","E_STALE_APPROVAL")
            ticket=issue_ticket(d,self.plan,p)
            if ticket!=frozen["ticket"] or o.ticket!=ticket or errors(d,p):
                raise StopRun("STOPPED","E_STALE_APPROVAL")
            self.manifest["approved_ticket"]=ticket
        save(self.path/"engineering.json",book)
        save(self.path/"rule-constraints.json",dict(spec,integration="layoutcraft-"+self.manifest["kernel_version"]))
        save(self.path/"design.json",d)
        save(self.path/"plan.json",self.plan)
        self.manifest.update(router=d["router"],rules_signature=signature(d),contract_hash=digest(d["c"]),
            design_sha256=sha(self.path/"design.json"),engineering_sha256=sha(self.path/"engineering.json"),
            strategy=self.plan["strategy"])
        self.add([p])
        self.preferred=p["id"]
        if not frozen and not o.propose_only:
            if d.get("joint"):
                if d.get("topology"):
                    from .topology import pool
                    plans=pool(d,self.plan,p,self.check)
                    if d.get("electrical_version"):
                        from .electrical import shortlist
                        first,record,active=shortlist(d,self.plan,plans[0],self.check,deadline=self.deadline)
                        save(self.path/"electrical.json",record)
                        self.electrical=record
                        self.manifest["electrical_hash"]=digest(record)
                        self.add([plans[0],*active])
                        self.preferred=first["id"]
                        if self.chief:self.preferred=self.chief.decide([],None,{})["id"]
                        return
                    self.add(plans[:27] if getattr(o,"engineer",False) else plans)
                    self.preferred=plans[0]["id"]
                    return
                from .compact import pool
                self.add(pool(d,self.plan,self.check,limit=22 if d.get("power") else 13))
                return
            variants=[v for v in VARIANTS if v!=p["variant"]]
            self.add(self.kernel.candidates(variants=variants,base=p))

    def add(self,generated):
        new=[]
        for p in generated:
            self.check()
            if errors(self.d,p): raise RuntimeError("Unsafe candidate")
            if p["id"] not in self.pool:
                if len(self.pool)>=32: break
                # AI regional replans come from the general layout kernel. Add
                # the same evidence as packed candidates before observation.
                if self.d.get("joint") and "estimate" not in p:
                    from .objectives import estimate
                    p["estimate"]=estimate(self.d,p)
                    p.setdefault("search",{}).update(style=0,turn=0,shift=[0,0],
                        decouple=False,method="regional")
                    if self.d.get("power"):
                        from .power import loop_estimate
                        p["estimate"]["loop"]=loop_estimate(self.d,p)
                    if self.d.get("topology"):
                        from .topology import plan_layers
                        p["topology"]=plan_layers(self.d,p)
                self.pool[p["id"]]=p
                new.append(p["id"])
                save(self.path/(p["id"]+".json"),p)
        return new

    def best(self):
        if self.preferred in self.pool and self.preferred not in self.failed:return self.preferred
        good=[p for k,p in self.pool.items() if k not in self.failed]
        if not good: return None
        return compare(good)[0]["id"]

    def review(self,stage,p,wire=None,quality=None):
        if self.local_mode or not self.models.use_b: return
        if (self.manifest.get("paired_review") and stage in ("proposal","pre_route")
            and self.opts.reviews-self.models.count["B"]<6):
            self.reviews.append(dict(stage=stage,id=p["id"],findings=[]))
            self.log("events",event="reserved_for_copper",stage=stage)
            return
        packet=review_bundle(self.d,p,stage,wire)
        packet["constraints"]["rules"]=public_constraints(self.d)
        if self.manuals["parts"]:
            packet["evidence"]["manuals"]=self.manuals
            packet["evidence"]["figure_sides"]=circuits.placed(self.d,p).get("sides",[])
        if self.d["circuit_policy"]["links"]:
            packet["evidence"]["circuit_pads"]=circuits.placed(self.d,p)["links"]
            packet["evidence"]["circuit_pads"]=sorted(({k:v[k] for k in ("net","pads","mm")} for v in packet["evidence"]["circuit_pads"]),key=lambda v:v["pads"])
        if stage=="engineering":
            packet["evidence"]["scheme_trials"]=[dict({k:r[k] for k in ("id","common_metrics","pre_route","blocking") if k in r},
                  design={k:v for k,v in r["design"].items() if k not in ("circuit_measurements","route_first")})
                  for r in self.engineering["options"] if "design" in r]
        if stage=="conflict":packet["evidence"]["failure"]=self.failed[p["id"]]
        if stage in ("conflict","delivery"):
            packet["evidence"]["rule_findings"]=self.rule_issues
        if wire is not None:
            if self.d.get("decision_policy"):
                from .topology import actual,excess
                packet["evidence"]["measured_vias"]=actual(self.d,wire)
                packet["evidence"]["signal_detours_mm"]=excess(p,wire)
                packet["evidence"]["power_review"]=self.d["joint"]["review"]
            packet["evidence"]["back"]=spatial(self.d,p,zoom=1,layer=1,copper=wire)
        if self.d.get("causal"):
            packet["evidence"]["menu"]=causal.evidence(self.d,p,wire,quality)
            # Do not disclose A's favored pad pairs, ordering or options to B.
            for field in ("circuit_pads","scheme_trials","figure_sides","manuals"):
                packet["evidence"].pop(field,None)
        def query(data):
            seq=self.models.count["B"]+1
            save(self.path/f"review-input-{seq}.json",data)
            return self.models.review(stage,data)
        if self.manifest.get("paired_review"):
            from .review_stability import mirrored,consensus
            if self.models.count["B"]+2>self.opts.reviews:
                self.log("events",event="review_budget",stage=stage)
                findings=[]
            else:
                other=mirrored(packet)
                first=query(packet)
                second=query(other)
                findings=consensus(packet,first,other,second)
                self.log("events",event="review_overlap",stage=stage,first=len(first),second=len(second),kept=len(findings))
        else:findings=query(packet)
        item={"stage":stage,"id":p["id"],"findings":findings}
        self.reviews.append(item)
        self.log("events",event="advisory",**item)

    def payload(self):
        p=self.pool[self.selected or self.best() or next(iter(self.pool))]
        spans={}
        policy=self.d["circuit_policy"]
        if policy["links"]:
            # Give A the same pad evidence for alternatives, including fresh repairs.
            for key,q in self.pool.items():
                if key in self.failed:continue
                spans[key]=[t["mm"] for t in circuits.placed(self.d,q)["links"]]
        route_info={}
        if self.d.get("topology"):
            route_info["routing_plans"]={k:dict(crossings=v["topology"]["crossings"],
               predicted_same_face=v["topology"]["residual"],back_candidates=v["topology"]["back"],
               orientation=v["search"],access=v.get("mechanical")) for k,v in self.pool.items()}
        return {**route_info,"strategy":self.plan,"design":facts(self.d),"selected":self.selected,
                "pad_comparison":{"columns":[t["pads"] for t in policy["links"]],"mm_by_layout":spans},
                "manuals":self.manuals,"manual_focus":policy.get("manual_focus",{}),"circuits":self.engineering["analysis"]["circuits"],"scheme":self.engineering["selected"],"intent":self.d["intent"]["option"],"preferred_id":self.best(),
                "electrical_and_mechanical":eng.detail(self.d,p,self.engineering["analysis"]),
                **self.kernel.observe(p,list(self.pool.values())),
                "overview_id":p["id"],"last_result":self.last,"history":self.history[-6:],
                "advisory":[dict(f,id=r["id"]) for r in self.reviews[-1:] for f in r["findings"][:2]],
                "failures":self.failed,"calls_left":self.opts.calls-self.models.count["A"]}

    def decide(self):
        if self.local_mode or self.opts.driver=="rules" or self.opts.approve:
            best=self.best()
            if not best: raise StopRun("STOPPED","Search exhausted")
            return dict(op="route" if self.selected==best else "select",id=best,args={},
                        reason="已授权方案" if self.opts.approve else "按已选机电方案或故障重排建议执行")
        return self.models.ask("A","decide",ACT,self.payload(),
            lambda msg:validate_action(msg,self.d,self.plan,self.pool,self.selected))

    def observe(self,p,op,a):
        d=self.d
        refs=self.plan["blocks"].get(a.get("block"),a.get("refs",[]))
        if op=="view_board": return spatial(d,p,zoom=a.get("zoom",1))
        if op=="view_component": return spatial(d,p,[a["ref"]],zoom=3,pin=a.get("pin"))
        if op=="view_block": return spatial(d,p,refs,zoom=2)
        if op=="view_net": return spatial(d,p,net=a["net"],zoom=1)
        if op=="view_mobility": return spatial(d,p,[a["ref"]],zoom=1,mobile=a["ref"])
        if op=="compare_layouts": return dict(weights=d["c"]["weights"],ranking=compare(self.pool.values()))
        if op=="diagnose_conflict":
            return dict(route_failure=self.failed.get(p["id"]),report=check_before_route(d,p,self.version))
        vs=[a["variant"]] if "variant" in a else [v for v in VARIANTS if v!=p["variant"]]
        # New candidates are siblings of the named snapshot, never in-place edits.
        new=self.add(self.kernel.arrange(a["block"],op,p,vs) if op=="arrange_block" else
                     self.kernel.candidates("optimization_driven",refs,op,base=p,variants=vs,region=op=="replan_region"))
        return dict(parent=p["id"],added=new,ranking=compare(self.pool.values()))

    def solve(self):
        self.init()
        repeats={}
        while True:
            self.check()
            action=self.decide()
            self.check()
            op=action["op"]
            self.history.append(action)
            self.log("events",event="action",action=action)
            if op in ("stop","clarify"): raise StopRun("CLARIFY" if op=="clarify" else "STOPPED",action["reason"])
            key=digest([op,action["id"],action["args"],len(self.pool)])
            repeats[key]=repeats.get(key,0)+1
            if repeats[key]>2: raise StopRun("STOPPED","Repeated command without progress")
            p=self.pool[action["id"]]
            if op=="select":
                if p["id"] in self.failed:
                    self.last={"error":"Failed already. Select another candidate or replan."}
                    continue
                old=self.pool.get(self.selected)
                self.selected=p["id"]
                if self.repairs and len(self.repairs)==self.version:
                    rec=self.repairs[-1]
                    old=self.pool[rec["parent"]]
                    rec.update(selected=self.selected,moved_mm_deg=recovery.changes(old,p))
                    save(self.path/f"repair-{self.version}.json",rec)
                if old:
                    self.log("events",event="ascii_diff",delta=ascii_diff(spatial(self.d,old),spatial(self.d,p)))
                self.review("pre_route",p)
                self.last={"view":spatial(self.d,p,zoom=1),"net_lengths":p["nets"],"hotspots":p["hotspots"]}
            elif op=="route":
                if self.opts.copilot:
                    ticket=issue_ticket(self.d,self.plan,p)
                    save(self.path/"approval.json",dict(ticket=ticket,candidate=p,plan=self.plan,source_plan=self.source_plan,scheme=self.engineering["selected"]))
                    self.manifest["ticket"]=ticket
                    raise StopRun("AWAITING_APPROVAL","Review candidate before writing PCB")
                if self.d.get("joint"):
                    self.joint_search(p)
                    return
                if self.try_route(p): return
                self.selected=None
                self.review("conflict",p,self.last_wire)
                if self.opts.approve:raise StopRun("STOPPED","Approved candidate failed. New selection required")
                if len(self.failed)>=4:raise StopRun("STOPPED","Four failed placement rounds")
                if len(self.pool)>=32:raise StopRun("STOPPED","Candidate budget exhausted")
                generated,record=recovery.repairs(self.kernel,p,self.failed[p["id"]],self.pool,
                                              self.version,self.check,min(4,32-len(self.pool)))
                added=self.add(generated)
                self.preferred=record["recommended"]
                if not added:
                    viable=[q for k,q in self.pool.items() if k not in self.failed and
                        not recovery.separated(self.d,q,record["failure"]["nets"])]
                    if viable:self.preferred=compare(viable)[0]["id"]
                    record["fallback"]=self.preferred
                self.last=record
                self.repairs.append(record)
                save(self.path/f"repair-{self.version}.json",record)
                self.log("events",event="retry",parent=p["id"],target=record["level"],added=added,
                         recommended=self.preferred,failed_nets=record["failure"]["nets"])
                if not self.preferred and (self.opts.driver=="rules" or len(self.d["c"]["fixed"])==len(self.d["items"])):
                    raise StopRun("STOPPED","限次搜索未找到合法重排，保留原约束。")
            else:
                self.last=self.observe(p,op,action["args"])
                save(self.path/f"observation-{len(self.history)}.json",self.last)

    def power_trial(self,p,raw,row,end):
        from . import objectives,power
        # Compare the same placement and the same signal router result.
        modified=power.optimize(self.d,p,raw,end)
        row["intervention"]=modified["routing"]["power"]
        trials=row["copper_trials"]=[]
        staged={}
        def stage_variant(label,wire):
            self.log("events",event="routing",variant=label,**wire["routing"])
            item=staged[label]=self.stage(p,wire)
            result=item[2]
            trial=dict(id=label,dir=item[3].name,board_sha256=result["board_sha256"],
                       snapshot_sha256=self.staged_hashes[item[4]],status=result["status"],reason=result["failures"])
            if result["status"]=="PASS":trial["metrics"]=result["rules"]["joint"]
            trials.append(trial)
        for label,wire in pdn.variants(self.d,p,raw,modified):
            if trials and (self.writes>=self.opts.writes or end-time.monotonic()<35):break
            requires=raw["routing"].get("wave",{}).get("requires_fill")
            if label=="traces" and requires and "mesh" not in staged:break
            if (label=="traces" and self.d.get("wave_version") and "shield" in staged and
                    ((staged["shield"][2]["unconnected"] and staged["mesh"][2]["status"]=="PASS")
                     or (requires and staged["mesh"][2]["unconnected"]))):
                from .stitch import propose
                from .rulebook import collect
                _,old,fail,folder,_=staged["mesh" if requires and staged["mesh"][2]["unconnected"] else "shield"]
                metal=collect(folder/self.sch.with_suffix(".kicad_pcb").name)
                if metal['original']!=fail['board_sha256']:raise ValueError("Ground trial changed")
                repaired=propose(self.d,p,old,metal,min(end,time.monotonic()+5))
                if repaired:
                    label,wire="stitched",repaired
                    row["stitches"]=wire["routing"]["power"]["stitches"]
            if label=="traces" and requires:break
            stage_variant(label,wire)
        best=objectives.rank_copper(trials)
        if (best and self.d.get("integrity_version")==24 and self.writes<self.opts.writes
                and end-time.monotonic()>40 and self.d["router"]["name"]=="native"):
            from . import steer
            from .rulebook import collect
            _,base,measured,folder,_=staged[best["id"]]
            physical=collect(folder/self.sch.with_suffix(".kicad_pcb").name)
            if physical["original"]!=measured["board_sha256"]:raise ValueError("Copper control changed")
            row["integrity_control"]=best["id"]
            def geometry(item):
                return digest([sorted(item['tracks']),sorted(item['vias']),item.get('local_zones',[])])
            seen={geometry(item[1]) for item in staged.values()}
            cutoff=min(end-32,time.monotonic()+135)
            for label,wire in steer.alternatives(self.d,p,base,physical,best["metrics"],cutoff):
                if self.writes>=self.opts.writes or end-time.monotonic()<35:break
                signature=geometry(wire)
                if signature in seen:continue
                seen.add(signature)
                stage_variant(label,wire)
            best=objectives.rank_copper(trials)
        if self.d.get("pdn_version"):row["controlled"]=pdn.compare(trials,self.d)
        selected=row["chosen"]=best["id"] if best else trials[0]["id"]
        for label,item in staged.items():
            if label!=selected and item[2]["status"]=="PASS":
                self.log("wal",call_id=item[4],status="superseded",hash=item[2]["board_sha256"])
        return staged[selected]

    def joint_search(self,first):
        from . import objectives
        rounds=self.opts.optimize_rounds
        limit=1+(4 if rounds is None else rounds)
        keep={}
        rows=[]
        ledger=dict(weights=objectives.POWER_WEIGHTS if self.d.get("power") else objectives.WEIGHTS,rows=rows,selected=None,first=first["id"])
        if self.d.get("decision_policy"):ledger["policy"]=self.d["decision_policy"]
        interactive=bool(not self.local_mode and getattr(self.opts,"engineer",False) and self.models.driver!="rules" and not self.opts.approve)
        if interactive:self.manifest["experiment_mode"]=True
        if not self.local_mode:limit=min(limit,len(self.pool))
        p=first
        for _ in range(limit):
            if self.writes>=self.opts.writes or (keep and self.deadline-time.monotonic()<55):
                if interactive and rows and rows[-1].get("experiment",{}).get("action",{}).get("op")=="try":
                    rows[-1]["cancelled"]="time_budget"
                    rows[-1].pop("next_id",None)
                break
            self.check()
            self.version+=1
            name=p["id"]
            report=self.kernel.pre_route(p,version=self.version)
            save(self.path/("pre-route-%d.json"%self.version),report)
            attempt=p["search"]["style"]
            row=dict(id=name,attempt=attempt,size=p["size"],estimate=p["estimate"],
                     pre_route_hash=report["report_hash"],status="BLOCKED",reason=report["violations"] or report["hard_errors"])
            if self.d.get("topology"):
                from . import topology
                row.update(turn=p["search"]["turn"],plan_hash=digest(p["topology"]),
                    projected={k:v for k,v in p["topology"].items() if k!="nets"})
            if self.local_mode:row["regional"]=True
            rows.append(row)
            if report["verdict"]=="pass":
                try:
                    end=self.deadline-(40 if keep else 5)
                    if self.local_mode:
                        # Each fresh attempt has its own maximum search time. Reserve time for validation and selection.
                        end=min(end,time.monotonic()+getattr(self.opts,"router_cap",self.opts.seconds/limit*.60))
                    backend=self.d["router"]["name"]
                    if self.chief:
                        if self.chief.trials[-1]["action"]["op"]=="retry_native":backend="native"
                        row["backend"]=backend
                    retained=getattr(self.chief,"reused",{}).get(name)
                    patch=None
                    if not retained and backend=="native" and self.d.get("incremental_version")==31:
                        from .incremental import attempt_local
                        if self.chief:row["priority"]=self.chief.trials[-1]["action"]["priority"]
                        patch=attempt_local(self,p,report,row,end)
                    if patch:
                        wire=patch[1]
                    elif retained:
                        row["reuse"]=p["search"]["coordination"]
                        from . import compose
                        if row["reuse"]["kind"]=="compose":
                            if not compose.reuse(self.d,p):raise ValueError("Stale reference")
                        elif (ledger["selected"]!=row["reuse"]["parent"] or
                            digest(keep[ledger["selected"]][1])!=row["reuse"]["copper"]):
                            raise ValueError("Stale incumbent copper")
                        from .decisions import refine
                        row["priority"]=self.chief.trials[-1]["action"]["priority"]
                        wire=refine(self.d,p,retained,row["priority"])
                    elif backend=="freerouting":
                        wire=freerouting.run(self.d,p,report,self.version,attempt,end,self.path/f"router-{self.version}-{attempt}")
                    else:
                        if self.chief:row["priority"]=self.chief.trials[-1]["action"]["priority"]
                        routing=self.d
                        if self.d.get("joint_search_version")==27:
                            from .bottlenecks import diagnose
                            row["root_causes"],_=diagnose(self.d,rows[:-1],getattr(self.chief,"history",[]))
                            routing=dict(self.d,conflict_nets=row["root_causes"]["promote"])
                        wire=route(routing,p,report,self.version,attempt,end,step=100000,priority=row.get("priority",()))
                    if self.d.get("topology"):
                        row["routes"]=wire["routing"].get("alternatives",[])
                    if "wave" in wire["routing"]:
                        row["search_log"]={k:wire["routing"].get(k) for k in ("wave","deferred","local_repairs","order","restarts","grid_nm")}
                        if self.d.get("access_version")==23:
                            for key in ("launch_mode","access_order","bank","spine"):
                                if key in wire["routing"]:row["search_log"][key]=wire["routing"][key]
                    if not retained and not patch:objectives.widen(self.d,p,wire)
                    if patch:
                        staged=patch
                    elif retained:
                        self.log("events",event="routing",**wire["routing"])
                        staged=self.stage(p,wire)
                    elif self.d.get("power"):
                        staged=self.power_trial(p,wire,row,self.deadline-15 if self.local_mode else end)
                    else:
                        self.log("events",event="routing",**wire["routing"])
                        staged=self.stage(p,wire)
                    result=staged[2]
                    row.update(status=result["status"],reason=result["failures"],board_sha256=result["board_sha256"],
                               dir=staged[3].name,snapshot_sha256=self.staged_hashes[staged[4]])
                    if result["status"]=="PASS":
                        row["metrics"]=result["rules"]["joint"]
                        if self.d.get("topology"):
                            row["actual"]=topology.actual(self.d,staged[1])
                            row["detours"]=topology.excess(p,staged[1])
                        if self.d.get("causal"):
                            row["effects"]=causal.effects(self.d,p,staged[1])
                            if ledger["selected"]:
                                prev=next(t for t in rows if t["id"]==ledger["selected"] and t["status"]=="PASS")
                                row["versus"]=dict(id=prev["id"],tests=causal.compare(prev["effects"],row["effects"]))
                        keep[name]=staged
                except (NoRoute,TimeoutError) as exc:
                    row.update(status="NO_ROUTE",net=getattr(exc,"net",None),reason=str(exc))
                    if hasattr(exc,"progress"):row["search_log"]=exc.progress
            if self.local_mode and not self.chief and len(rows)>1:
                from .regional import result as effects, lengths
                record=rows[-2]["proposal"]
                traces=lengths(keep[name][1]) if name in keep else {}
                row["outcome"]=effects(record,traces) if record["alternatives"] else []
            winner=topology.select(rows) if self.d.get("topology") else objectives.rank(rows)
            ledger["selected"]=winner and winner["id"]
            if self.chief:
                self.chief.observe(row,winner,p)
                save(self.path/"joint.json",ledger)
            rest=[q for k,q in self.pool.items() if k not in {r["id"] for r in rows}]
            can_try=bool((rest or self.local_mode) and len(rows)<limit and not self.opts.approve and self.writes<self.opts.writes
                         and (not keep or self.deadline-time.monotonic()>=55))
            p=None
            if winner and "challenge" in self.d:can_try=False
            if can_try and self.chief:
                from .adaptive import retry_allowed
                if retry_allowed(self,rows):
                    self.log("events",event="joint_trial",id=name,status=row["status"],selected=None)
                    self.log("events",event="replan",failures=len(rows),remaining=limit-len(rows))
                    save(self.path/"joint.json",ledger)
                    raise StopRun("REPLAN","连续两次实布失败，返回机电方案选择。")
            if can_try:
                if self.chief:
                    p=self.chief.decide(rows,winner,keep)
                    focus={"source":"chief"}
                elif self.local_mode:
                    from .regional import propose
                    fallback,focus=topology.next_layout(rest,winner,row,rows) if rest else (None,{})
                    if self.d.get("electrical_version") and not winner:
                        from .electrical import retry
                        p=retry(self,rows,limit)
                    else:p=propose(self,rows,winner,keep,fallback)
                elif self.d.get("topology"):p,focus=topology.next_layout(rest,winner,row,rows)
                else:p,focus=objectives.next_layout(rest,winner,row)
                row["focus"]=focus
            if interactive:
                from .experiments import decide
                p=decide(self,rows,winner,rest,p,ledger,keep)
            if p:row["next_id"]=p["id"]
            self.log("events",event="joint_trial",id=name,status=row["status"],selected=ledger["selected"])
            save(self.path/"joint.json",ledger)
            if p is None:break
        if not keep:raise StopRun("STOPPED","No joint candidate passed. Inspect joint.json")
        name=ledger["selected"]
        for other,item in keep.items():
            if other!=name:self.log("wal",call_id=item[4],status="superseded",hash=item[2]["board_sha256"])
        winner["dir"]="delivery"
        for alt in winner.get("copper_trials",[]):
            if alt["id"]==winner["chosen"]:alt["dir"]="delivery"
        save(self.path/"joint.json",ledger)
        self.manifest["joint_sha256"]=sha(self.path/"joint.json")
        if self.d.get("decision_policy"):
            if self.d.get("causal"):
                self.manifest["circuit_concerns"]=causal.concerns(self.d)
                self.manifest["review_required"]=True
            concerns=[x["observation"] for x in self.manifest.get("circuit_concerns",[])]
            issues=self.d["joint"]["review"]+concerns
            self.manifest["engineering_release"]={"status":"HOLD" if issues else "UNVERIFIED",
                      "issues":issues,"limits":self.d["joint"]["limits"]}
        self.manifest["final_design"]=eng.detail(self.d,self.pool[name],self.engineering["analysis"])
        self.publish(keep[name])

    def try_route(self,p):
        self.version+=1
        report=self.kernel.pre_route(p,version=self.version)
        save(self.path/("pre-route-%d.json"%self.version),report)
        self.last_wire=None
        self.rule_issues=[]
        if report["verdict"]!="pass":
            self.failed[p["id"]]=recovery.diagnose(self.d,p,"pre_route",report["violations"] or report["hard_errors"],
                                        level=report["retry_target"],issues=report["violations"])
            return False
        failure=None
        priority=[]
        for attempt in range(3):
            self.check()
            try:
                if self.d["router"]["name"]=="freerouting":
                    wire=freerouting.run(self.d,p,report,self.version,attempt,self.deadline,
                                         self.path/f"router-{self.version}-{attempt}")
                else:
                    wire=route(self.d,p,report,self.version,attempt,self.deadline,priority=priority)
                self.log("events",event="routing",**wire["routing"])
            except NoRoute as exc:
                priority=getattr(exc,"nets",[exc.net] if exc.net else [])
                failure=recovery.diagnose(self.d,p,"routing",str(exc),priority,getattr(exc,"obstacles",{}))
                self.last_wire=None
                self.rule_issues=[]
                self.log("events",event="route_failed",attempt=attempt,**failure)
                if ((self.d["router"]["name"]=="freerouting" and not self.d["router"].get("fanout"))
                        or recovery.separated(self.d,p,priority)):break
                continue
            self.check()
            if self.apply_patch(p,wire):
                self.manifest["final_design"]=eng.detail(self.d,self.pool[self.selected],self.engineering["analysis"])
                return True
            self.last_wire=wire
            faults=self.manifest["last_verification"]["failures"]
            if any(k in faults for k in ("source_changed","electrical_delta","reference_set","track_delta","via_delta",
                                         "outline_changed","unexpected_layers_or_zones","project_rules_changed","schematic_parity")
                   ) or any(k.endswith((".pose",".part",".lock_or_side",".pad_net_geometry")) for k in faults):
                raise StopRun("UNVERIFIED","Independent readback mismatch. "+str(faults))
            issues=[v for v in self.rule_issues if v["blocking"]]
            drc=json.loads((self.path/f"attempt-{self.writes}"/"drc.json").read_text())
            descriptions=[item.get("description","") for key in ("unconnected_items","violations")
                          for row in drc[key] if row.get("severity")!="warning" or row.get("type")=="track_dangling"
                          for item in row.get("items",[])]
            failed_nets={n for n in self.d["nets"] if any("["+n+"]" in s for s in descriptions)
                         or any(t.endswith(":"+n) for t in faults)}
            failure=recovery.diagnose(self.d,p,"verification",faults,failed_nets,issues=issues)
            failure["rejected_attempt"]=self.writes
            failure["violations"]=[dict(rule=v["id"],evidence=v["evidence"][:6]) for v in issues]
            priority=failure["nets"]
            if ((self.d["router"]["name"]=="freerouting" and not self.d["router"].get("fanout"))
                    or "rule:GEO-021" in faults):break
        self.failed[p["id"]]=failure
        return False

    def stage(self,p,wire):
        if self.writes>=self.opts.writes: raise StopRun("BUDGET_EXCEEDED","Write limit")
        if p["id"] not in self.pool or errors(self.d,p): raise RuntimeError("Invalid write")
        if self.opts.approve and self.opts.ticket!=issue_ticket(self.d,self.plan,p):
            raise StopRun("STOPPED","E_STALE_APPROVAL")
        self.writes+=1
        tx=self.path/f"attempt-{self.writes}"
        tx.mkdir()
        sch=tx/self.sch.name
        pcb=sch.with_suffix(".kicad_pcb")
        snapshot=dict(candidate=p,copper=wire)
        call=digest([self.version,self.writes,snapshot])
        save(tx/"snapshot.json",snapshot)
        self.staged_hashes[call]=sha(tx/"snapshot.json")
        self.log("wal",call_id=call,status="pending",snapshot=tx.name,snapshot_sha256=self.staged_hashes[call])
        try:
            for ext,expected in {".kicad_sch":self.d["source_hash"],**self.d["context"]}.items():
                shutil.copyfile(self.sch.with_suffix(ext),sch.with_suffix(ext))
                if sha(sch.with_suffix(ext))!=expected: raise ValueError("Source changed")
            from .dependencies import stage,sheets
            stage(self.sch,sch,self.d)
            bridge("create",items=self.d["items"],file=str(pcb),nets=self.d["nets"],
                   net_aliases=self.d["net_aliases"],via_nm=self.d["c"].get("via_nm",[700000,350000]),
                   fixed=self.d["c"]["fixed"],libroot=self.d["libroot"],size=p["size"],poses=p["poses"],
                   **{k:self.d["c"][k] for k in ("layers","planes","edge","clearance","keepouts")},**wire)
            if self.d["c"]["planes"] or (self.d.get("pdn_version") and wire.get("local_zones")):
                execute([CLI,"pcb","drc","--refill-zones","--save-board","--format","json","-o",str(tx/"fill.json"),str(pcb)])
            result=self.kernel.verify(sch,pcb,self.d,p,wire,tx,self.evidence)
            if sha(self.sch)!=self.d["source_hash"]: raise ValueError("Source changed during write")
            self.log("events",event="verify",result=result)
            if result["status"]!="PASS":
                self.log("wal",call_id=call,status="rejected")
                if result["rules"]["verdict"]=="PENDING":
                    raise StopRun("UNVERIFIED","Pending mandatory rules: "+str(result["rules"]["blocking"]))
                return p,wire,result,tx,call
            save(tx/"front.json",spatial(self.d,p,copper=wire))
            save(tx/"back.json",spatial(self.d,p,copper=wire,layer=1))
            if self.d["c"]["planes"]: save(tx/"plane.json",self.kernel.ascii_map(p,layer="plane"))
            self.log("wal",call_id=call,status="verified",hash=result["board_sha256"])
            return p,wire,result,tx,call
        except StopRun:
            self.log("wal",call_id=call,status="quarantined")
            raise
        except Exception as exc:
            self.log("wal",call_id=call,status="unknown",reason=type(exc).__name__)
            raise StopRun("UNVERIFIED","Write isolated. "+str(exc)[:400]) from exc

    def optimize(self,base):
        from . import feedback
        rounds=getattr(self.opts,"optimize_rounds",None)
        if rounds is None:rounds=4 if len(self.d["items"])>=20 else 0
        if self.opts.approve or self.opts.copilot or not rounds:return base
        p,wire,result,tx,call=base
        stats=feedback.measure(self.d,p,wire)
        ranking=feedback.targets(self.d,p,stats)
        if not ranking:return base
        target=ranking[0]
        focus=target["nets"]
        guard=sorted((set(self.d["route_first"])|set(self.d["c"]["critical"]))-set(focus))
        best=base
        best_stats=stats
        best_m=dict(feedback.metrics(stats,focus,guard),warnings=result["warnings"])
        def record(item,metrics):
            q,tracks,v,folder,_=item
            return dict(id=q["id"],attempt=folder.name,metrics=metrics,
                        board_sha256=v["board_sha256"],snapshot_sha256=sha(folder/"snapshot.json"),
                        status=v["status"],failures=v["failures"])
        ledger=dict(baseline=record(base,best_m),ranked=ranking,measured=stats,
                    guard=guard,rounds=rounds,trials=[],stop="search_complete")
        def reserve():
            if self.writes>=self.opts.writes:raise TimeoutError("write_budget")
            if time.monotonic()+30>=self.deadline:raise TimeoutError("time_reserve")
            if len(self.pool)>=32:raise TimeoutError("candidate_limit")
        external=self.d["router"]["name"]=="freerouting"
        self.log("events",event="feedback",target=target,metrics=best_m)
        try:
            for idx,q in enumerate(feedback.candidates(self.kernel,p,target,wire,rounds,reserve)):
                reserve()
                if q["id"] in self.pool:continue
                self.add([q])
                self.version+=1
                pre=self.kernel.pre_route(q,version=self.version)
                save(self.path/f"pre-route-{self.version}.json",pre)
                row=dict(id=q["id"],moved_mm_deg=recovery.changes(p,q),pre_route=pre["verdict"],
                         search=q["search"],version=self.version)
                ledger["trials"].append(row)
                if pre["verdict"]!="pass":
                    row["decision"]="pre_route_failed"
                    continue
                deadline=self.deadline-25
                try:
                    if external:
                        row["scope"]="full"
                        fresh=freerouting.run(self.d,q,pre,self.version,idx%3,deadline,
                                self.path/f"router-{self.version}-opt")
                    else:
                        row["scope"]="full"
                        fresh=route(self.d,q,pre,self.version,idx%3,deadline,priority=focus)
                except (NoRoute,TimeoutError) as exc:
                    row.update(decision="route_failed",reason=str(exc)[:300])
                    self.log("events",event="trial_rejected",**row)
                    continue
                reserve()
                trial=self.stage(q,fresh)
                outcome=trial[2]
                actual=feedback.measure(self.d,q,fresh)
                trial_m=dict(feedback.metrics(actual,focus,guard),warnings=outcome["warnings"])
                decision=feedback.decide(best_m,trial_m,outcome,guard,actual,best_stats)
                row.update(record(trial,trial_m),decision=decision)
                self.log("events",event="trial_verified",**row)
                if decision=="improved":
                    best,best_m,best_stats=trial,trial_m,actual
        except TimeoutError as exc:
            ledger["stop"]=str(exc)
            if ledger["trials"]:ledger["trials"][-1].setdefault("decision","budget")
        ledger["selected"]=record(best,best_m)
        ledger["improved"]=best is not base
        ledger["selected_measured"]=best_stats
        save(self.path/"optimization.json",ledger)
        self.manifest["optimization_sha256"]=sha(self.path/"optimization.json")
        self.manifest["optimization"]={k:ledger[k] for k in ("baseline","selected","improved","stop")}
        self.log("events",event="optimization_result",**self.manifest["optimization"])
        return best

    def apply_patch(self,p,wire):
        if self.selected!=p["id"]:raise RuntimeError("Unexpected selected placement")
        staged=self.stage(p,wire)
        self.manifest["last_verification"]=staged[2]
        self.rule_issues=staged[2]["rules"]["issues"]
        if staged[2]["status"]!="PASS":return False
        return self.publish(self.optimize(staged))

    def publish(self,staged):
        p,wire,result,tx,call=staged
        self.selected=p["id"]
        self.rule_issues=result["rules"]["issues"]
        self.manifest["last_verification"]=result
        sch=tx/self.sch.name
        pcb=sch.with_suffix(".kicad_pcb")
        from .dependencies import sheets
        try:
            self.review("delivery",p,wire,result["rules"].get("joint"))
            self.check()
            if (sha(pcb)!=result["board_sha256"] or sha(sch)!=self.d["source_hash"]
                    or any(sha(self.sch.with_suffix(k))!=v or sha(sch.with_suffix(k))!=v
                           for k,v in {".kicad_sch":self.d["source_hash"],**self.d["context"]}.items())
                    or sheets(self.sch)!=self.d.get("sheets",{}) or sheets(sch)!=self.d.get("sheets",{})
                    or sha(tx/"snapshot.json")!=self.staged_hashes[call]
                    or digest(json.loads((tx/"snapshot.json").read_text()))!=digest(dict(candidate=p,copper=wire))):
                raise ValueError("Input or result changed during review")
            self.manifest.update(snapshot_sha256=sha(tx/"snapshot.json"),routing=wire["routing"],
                                 report_sha256=sha(tx/"rules"/"report.json"))
            tx.rename(self.path/"delivery")
            self.log("wal",call_id=call,status="done",hash=result["board_sha256"])
            self.physical=wire
            self.manifest.update(pcb="delivery/"+pcb.name,verification=result,candidate_id=p["id"])
            return True
        except StopRun:
            self.log("wal",call_id=call,status="quarantined")
            raise
        except Exception as exc:
            self.log("wal",call_id=call,status="unknown",reason=type(exc).__name__)
            raise StopRun("UNVERIFIED","Publication isolated. "+str(exc)[:400]) from exc

    def run(self):
        try:
            self.solve()
            status,why="DELIVERED","Independent project checks passed"
        except StopRun as s:
            status,why=s.status,str(s)
        except (TypeError,ValueError,KeyError,FileNotFoundError) as exc:
            status,why="CLARIFY",str(exc)[:450]
        except TimeoutError:
            status,why="BUDGET_EXCEEDED","Time budget"
        except Exception as exc:
            status,why="FAILED",str(exc)[-450:]
        if hasattr(self,"models"):
            self.manifest.update(calls=self.models.count,tokens=self.models.tokens,
              usage_missing=self.models.unknown,review_enabled=self.models.use_b)
        self.manifest.update(status=status,reason=why,writes=self.writes,selected=self.selected,
            repairs=self.repairs,repairs_hash=digest(self.repairs),failures=self.failed,elapsed_s=round(time.monotonic()-self.start,3),candidates=compare(self.pool.values()))
        self.log("events",event="end",status=status,reason=why)
        self.manifest["deterministic_replay_hash"]=digest([self.history,self.manifest["candidates"],
                  self.manifest.get("verification",{}).get("readback_hash")])
        save(self.path/"manifest.json",self.manifest)
        return self.manifest
