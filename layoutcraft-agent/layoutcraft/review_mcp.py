"""Read/write only a single isolated run. No user-specified filesystem paths."""
import sys
import time
import traceback
from functools import wraps
from .review_session import Workspace, index_source, load, save, canonical
from . import review_branch


def build(w, *, rework=None, notebook=None):
    from mcp.server.fastmcp import FastMCP
    m=FastMCP("LayoutCraft",log_level="ERROR")

    from . import review_tuning, review_intent as intent, review_research as docs, review_spice as spice
    from . import review_circuit, review_blind, review_preflight, review_guidance, review_decision
    guided=review_guidance.enabled(w)
    if guided and "module_guides" in w.manifest:
        from .project import digest
        launch=load(w.root/"evidence"/"launch.json")
        if launch.get("module_guides_hash")!=digest(w.manifest["module_guides"]):
            raise ValueError("Module guide snapshot differs from launch")
        if ("module_skill_hash" in launch or "module_skill" in w.manifest) and (
                launch.get("module_skill_hash")!=digest(w.manifest.get("module_skill"))):
            raise ValueError("Module skill snapshot differs from launch")
    automatic=guided and bool(w.manifest.get("module_skill"))
    phase6=bool(w is not None and w.manifest.get("phase6"))
    modern=phase6 and review_circuit.current.enabled(w)
    explore=review_circuit.explore
    active=phase6 and explore.enabled(w)
    prospective=phase6 and review_preflight.enabled(w)
    from . import review_choices
    trade=phase6 and review_circuit.trade.enabled(w)
    phase5=bool(w is not None and w.manifest.get("engineering"))
    minimal=bool(w is not None and w.manifest.get("minimal"))
    from . import review_minimal
    if minimal and (phase5 or phase6):
        raise ValueError("Conflicting review modes")
    basic=bool(w is not None and w.manifest.get("basic_tools"))
    if basic and (minimal or phase5 or phase6):
        raise ValueError("Conflicting review modes")
    tuning=bool(w is not None and w.manifest.get("tuning"))
    def tool(fn):
        if minimal or basic:
            if fn.__name__ not in (review_minimal.TOOLS if minimal else review_minimal.BASE):return fn
            if fn.__name__=="simulate":
                fn.__doc__=fn.__doc__.replace("Omit probes to replay the brief.",
                    "Omit probes to replay your last successful port test." if minimal else "Specify probes.")
            if fn.__name__=="simulators":
                fn.__doc__=fn.__doc__.split(" Use before")[0]
            if minimal and fn.__name__=="compare":
                fn.__doc__+=" Replays the last successful user-specified port probes across two strict PASS boards."
        if not phase6 and fn.__name__ in review_circuit.TOOLS:return fn
        if not (phase5 or minimal or basic) and fn.__name__ in intent.EXTRA:return fn
        if tuning and fn.__name__ not in review_tuning.TOOLS:return fn
        if not tuning and fn.__name__ in ("tuning_view","tune_native"):return fn
        if fn.__name__=="route" and w is not None and w.manifest.get("repair_anchor"):
            return fn
        if modern and fn.__name__=="place":
            fn.__doc__=fn.__doc__.replace("requires intent (your mechanical and electrical plan),","inherits intent from design_brief and requires")
        if modern and fn.__name__=="assess":
            fn.__doc__="Review your goals, true copper and changes. READY placements include an automatic precheck. Call on a routed board before blind_review. full=True for raw evidence."
        if modern and fn.__name__=="design_brief":
            fn.__doc__+=" Optional per relation: current_ma (positive assumed branch mA) and sense:[ref.pin,ref.pin] on one link net to measure transfer. Do not inject through control straps. Use few meaningful goals."
        if prospective and fn.__name__=="design_brief":
            fn.__doc__=fn.__doc__.replace("1..16","1..32").replace("Use few meaningful goals.",
                "Choose scope by function. This creates a draft for one independent target review. Then call confirm_design before place.")
        if active and fn.__name__=="rearrange":
            fn.__doc__="""Try 1..6 alternative placements from one real copper job (0=saved). Each {expectation:string, relation?:declared_id, groups?:[{module:id OR refs:[...],pivot:member,to_mm:[x,y] OR dx_mm/ dy_mm,turn:0|90|180|270,tweaks?:{ref:[dx,dy,extra_CCW]}}], centers?:{ref:[x,y,CCW]}, adjust_mm?:0..10, proposal?:{size_mm,widths,priority,...}}. Each experiment disjoint members, individual absolute centers or grouped edits. to_mm places the pivot, or the group centre if pivot is omitted. Every branch starts from the same source. Realized relative change and precheck returned. Use route(layout=...) to test a READY alternative."""
        if trade and fn.__name__=="design_brief":
            fn.__doc__+=" Optional per relation impact={kind:sensitive|switching|fast_edge|power|static|unknown,condition:string}. Explain actual operating conditions. Self-set limits are not acceptance evidence."
            fn.__doc__+=" Optional per-relation dc_budget={why:string,series?:true,drop_mv?:positive limit,sense_uv?:positive limit}. Requires current_ma. Sum only a declared single-current closed component cycle with distinct nets. sense_uv requires sense different from the drive."
        if trade and fn.__name__=="assess":
            fn.__doc__+=" See impact for causal risks and missing paths and alternatives.strengths for locally better layouts to combine. Full includes all groups."
            fn.__doc__+=" Routed comparisons include DC limits, pulse deltas and eligible jobs. other selects any distinct eligible route including later jobs."
        if trade and fn.__name__=="compare":
            fn.__doc__+=" Two distinct strict original PASS jobs: show grouped electrical changes, declared budgets and replay identical predeclared local simulation ports when available."
        if trade and fn.__name__=="rearrange":
            fn.__doc__+=" A group may specify relations:[id,...] instead of module or refs. Moves union of endpoints and sense parts across modules, including @ ids shown in impact. Optional from_job:strict_PASS_ID inherits relative poses around a named pivot anchored to the current board unless to_mm supplied. turn adds to donor orientation. Never copies copper. Use separate disjoint groups for different donors. Review inheritance after real routing."
        if guided and fn.__name__=="research":
            fn.__doc__+=" vendor=guide shows local examples and reference ids, family=method from schematic.electrical or @new for unfamiliar circuits. vendor=auto reads a candidate part PDF. vendor=reference reads family=id from the guide. Verify applicability."
        if automatic and fn.__name__=="confirm_design":
            fn.__doc__+=" For module_skill.targets supply module_notes={module_id:{relation:id, place:placement decision, route:routing decision, priority?:[net]}}. Link a target pin. Optional related nets feed initial priority unless overridden. Use {covered:method,why:text} for a false match or {unknown:reason} for unresolved cases. add_citations uses design_brief format for new reads."
        if guided and fn.__name__=="assess":
            fn.__doc__+=" Review electrical for causal hypotheses, incompatible evidence, effects and misses. Before changing a job you can submit forecast={goal,side_effect,rollback,electrical:{base:strict_PASS_id,effects:[{relation:id,metric:drop_mv|sense_uv|droop_mv|overshoot_mv|pulse_ir_mv,direction:up|down|flat}]}}. assess defaults to this base."
        if guided and fn.__name__ in ("place","move_group","route","resume","rearrange"):
            fn.__doc__+=" Optional forecast.electrical as described in assess (per experiment for rearrange)."
        if fn.__name__=="place":
            fn.__doc__+=" Optional proposal.protect={top_only:[net],path_limits:[{net,source:'U1.1',sink:'X1.2',max_mm:6.5,reason:'...'}]}. Strict, inherited. Length requires a top-pad centreline witness for every physical pair. Missing witnesses cannot pass."
        if fn.__name__=="evidence":
            fn.__doc__+=" Topic 'joint' gives candidate conflicts, coverage bounds and chosen geometry signatures."
        if fn.__name__ in ("route","resume"):
            fn.__doc__+=" Optional copper={edit:{net:[{replace?:bool,remove_tracks?:[i],remove_vias?:[j],tracks?:[[layer,width_mm,[x,y],[x,y],...]],vias?:[[x,y]]},...]},auto:[net,...]}. Points in mm, layers 0 front / 1 back. Supply whole net or patch inspect_layout(net) zero-based tracks_nm/vias_nm on resume. No release needed. 1..4 ordered alternatives per net. auto adds native alternatives. Jointly solve up to 8 nets. See joint.loss in choices order, then check actual readback. On failure branch again from the parent."
        if review_decision.focused(w) and fn.__name__=="assess":
            fn.__doc__="Focused comparison, matched probes, changes, missing goals. full=True for all paths, electrical risks, deltas and predictions. Optional other selects a different strict PASS."
            if review_decision.challenges(w):
                fn.__doc__+=" Optional challenge={risk:string, test:string, alternative:string, probes?:as simulate port}. Describe a use failure, discriminating observation and rival design. On a strict PASS set once or revise. Next assessments replay the latest probes on both boards. Does not change original acceptance."
        if review_decision.focused(w) and fn.__name__=="blind_review":
            fn.__doc__="Independent review of your chosen PASS. Includes focused assessment if none recorded. Answer every required key in review.responses before deliver."
        @wraps(fn)
        def call(*args,**kwargs):
            w.event(fn.__name__,dict(args=list(args),kwargs=kwargs))
            try:
                if phase5:intent.before(w,fn.__name__,kwargs)
                result=fn(*args,**kwargs)
                if minimal and fn.__name__ in ("route","resume") and result.get("status")=="PASS" and result.get("job"):
                    result=dict(result,memory=review_minimal.changes(w,result))
                if phase6:
                    review_circuit.feedback(w,result,fn.__name__)
                reply=canonical(result)
                if phase6 and review_decision.focused(w):
                    try:
                        short=review_decision.view(w,fn.__name__,result,kwargs.get("full",False))
                        if short is not result:
                            reply=canonical(short)
                            w.event(fn.__name__+"_view",short)
                    except (ValueError,KeyError,TypeError,AttributeError,IndexError,ArithmeticError,OSError) as err:
                        w.event("view_fallback",dict(action=fn.__name__,error=type(err).__name__))
            except Exception as exc:
                with (w.root/"evidence"/"local-errors.txt").open("a") as stream:
                    traceback.print_exc(file=stream)
                result=dict(error=type(exc).__name__,detail=review_tuning.safe_detail(exc) if phase5 else str(exc).replace(str(w.root),"<workspace>")[:600])
                reply=canonical(result)
            w.event(fn.__name__+"_result",result)
            return reply
        return m.tool(structured_output=False)(call)

    @tool
    def tuning_view(job:int) -> str:
        """Show local segment IDs, actual copper geometry and signed-leg path lengths for both orientations. Use IDs from this job only."""
        return review_tuning.view(w,job)

    @tool
    def tune_native(job:int,segment:int,add_mm:float,side:str,min_amp_mm:float,max_amp_mm:float,
                    spacing_mm:float,expectation:str,start:float=0.,end:float=1.,single_sided:bool=True) -> str:
        """Run native KiCad tuning patterns on one leg of an authorized differential pair. Source must be PASS. segment from tuning_view. add_mm requested extra length. side left/right is native initial side. min_amp_mm/max_amp_mm, spacing_mm and start/end fractions along the segment are up to you. Uses chamfered (straight) pattern with full readback, actual lengths may differ. Each attempt independent and reversible. Inspect paths before selecting."""
        return review_tuning.tune(w,job,segment,add_mm,side,min_amp_mm,max_amp_mm,spacing_mm,expectation,start,end,single_sided)

    @tool
    def research(ref:str,vendor:str="symbol",family:str="",terms:list[str]|None=None,page:int=0,offset:int=0) -> str:
        """Read an official datasheet yourself. Choose symbol (embedded URL, no family), or ti/st/adi/on/nxp/microchip and family=vendor PDF filename stem without extension, default component value. For page=0 find up to 8 English terms, returns hits, snippets & read_id. For page>=1 read that PDF page (offset in characters). No project search. Cite only returned excerpts, verify device applicability."""
        return docs.research(w,ref,vendor,family,terms,page,offset)

    @tool
    def score(job:int=0,other:int=0) -> str:
        """job=0 reads frozen evaluation goals. On a strict PASS, see six dimensions, unresolved requirements, supported points and any critical regressions vs other. HOLD is a candidate only. Do not substitute a covered subset for full score."""
        from . import review_score
        return review_score.score(w,job,other)

    @tool
    def external_review(job:int=0) -> str:
        """Read-only KiCad + KiCad-Happy second opinion. job=0 for schematic ERC and topology, completed board for DRC, layout, thermal coverage, cross-checks. Static findings require verification."""
        return spice.review_external.tool(w,job)

    @tool
    def simulators() -> str:
        """Discover available external simulators, supported scopes, units, bounds and gaps. Use before committing a complex design brief."""
        return spice.catalog(w)

    @tool
    def simulate(job:int=0,other:int=0,probes:list[dict]|None=None,bench:str="port") -> str:
        """Use local ngspice. port probes: 1..4 {supply:'ref.pin',return_pin:'ref.pin',capacitor:'ref',voltage_v,step_ma,rise_ns}, optional sense_pair:['ref.pin','ref.pin'] on return for ground IR, copper_um, source_mohm, source_nh, esr_mohm, esl_nh. Choose own assumptions. Omit probes to replay the brief. job=0 ideal-link baseline, PASS job adds copper, other compares identical stimuli. regen: job=0, one probe {positive_net,negative_net,voltage_v,current_a,pulse_us,cap_fraction} for net charge into a DC bus. Reference fixture only if listed by simulators. Not hardware verification."""
        return spice.consult(w,job,other,probes,bench)

    @tool
    def design_brief(function:str,mechanical:str,electrical:str,assumptions:str,citations:list[dict],checks:list[dict],simulation:dict|None=None,
                     modules:list[dict]|None=None,relations:list[dict]|None=None) -> str:
        """Submit once before placement. Explain circuit, module relations, proposed mechanical/electrical design and uncertainties. citations: one or more {ref,read_id,page:int,finding,implication} from research. checks: 1..16 self-chosen measurable predictions {id:string,metric,op:"<=" or ">=",limit:number,why:string} plus targets. pad_mm: a,b ref.pin centres. path_mm: a,b ref.pin same-net routed XY length. vias or width_mm: net (count or min width). edge_mm: ref (nearest bbox edge). Keep unverified assumptions explicit. simulation={risk:"simple"|"complex",reason:string,probes?:as simulate,gap?:string}. Simple may skip. Complex must first consult simulators and choose probes or document unsupported risks. Checks are review targets, not hard rules.
        Phase 6 also requires modules:[{id,function,refs:[ref,...]}] covering ALL parts, overlaps OK; and
        relations:[{id,priority:"P0"|"P1"|"P2"|"unknown",role,failure,verify,basis:"schematic"|"assumption"|read_id,
        links:[[ref.pin,ref.pin],...]}]. At least one P0. Each pair must share a net. Include supply AND return as two pairs.
        Explain causal failure and falsifiable check. Cross-module links allowed. Use function "unknown" if uncertain."""
        return intent.brief(w,function,mechanical,electrical,assumptions,citations,checks,simulation,modules,relations)

    if prospective:
        @tool
        def confirm_design(reason:str,tighten:dict|None=None,add_checks:list[dict]|None=None,
                           add_relations:list[dict]|None=None,unverified:bool=False,
                           module_notes:dict|None=None,add_citations:list[dict]|None=None) -> str:
            """After design_brief, before place: decide once on the review. Give your reasoning incl. what to reject or leave unknown. Optional tighten={existing_check_id:new_numeric_limit}, add_checks or add_relations as in design_brief with new ids (32 checks total). No loosening. unverified=True if unresolved, candidate only."""
            return review_preflight.confirm(w,reason,tighten,add_checks,add_relations,unverified,
                                            module_notes=module_notes,add_citations=add_citations)

    @tool
    def blind_review(job:int) -> str:
        """One isolated same-model review of an assessed PASS with no history or design rationale.
        Cached per job and input. Revisit dispositions when the assessment changes. Return required IDs for review.responses. A failed review cannot approve."""
        if review_decision.focused(w) and not any(e["action"]=="assessed" and e["record"]["job"]==job for e in intent.events(w)):
            if w.checked(job)[1]["status"]!="PASS":
                raise ValueError("Choose a strict PASS job for independent review")
            measured=measure(job,0,True)
            return dict(review_blind.blind(w,job),measured=review_decision.focus_assessment(w,measured))
        return review_blind.blind(w,job)

    def measure(job,other,full,challenge=None):
        measured=intent.assess(w,job,other)
        from . import review_decision
        if review_decision.enabled(w):
            measured=dict(measured,decision=review_decision.feedback(
                measured["circuit"].get("impact",[]),intent.frozen(w)["checks"],
                measured.get("simulation"),measured.get("alternatives")))
        if review_decision.challenges(w):
            measured=dict(measured,product_test=review_decision.product_test(w,measured,challenge))
        if guided and not full:
            from . import review_causal
            measured=dict(measured,electrical=review_causal.concise(measured["electrical"]))
        return review_circuit.current.concise(measured) if modern and not full else measured

    if review_decision.challenges(w):
        @tool
        def assess(job:int,other:int=0,full:bool=False,challenge:dict|None=None) -> str:
            """Review a design and optionally test a counterexample."""
            return measure(job,other,full,challenge)
    else:
        @tool
        def assess(job:int,other:int=0,full:bool=False) -> str:
            """Measure your predeclared goals and all rule flags. Call on each layout before actual route or changed-layout resume. Call again on resulting board before review and delivery. Optional other for comparison. Null is unknown."""
            return measure(job,other,full)

    @tool
    def schematic() -> str:
        """Read only this schematic. Text netlist and package geometry in mm, top left origin, +y down."""
        result=index_source(w.source)
        if phase6:
            from .review_terminals import topology
            result["pin_contacts_and_inferred_roles"]=topology(w.source)
        if phase5 or minimal or basic:result["symbol_metadata"]=docs.public_fields(w.source["items"])
        if guided:result["electrical"]=review_guidance.summary(w)
        if automatic:
            from . import review_module
            refs=review_module.candidates(w)
            if refs:result["module_skill"]=review_module.activate(w,refs)
        return result

    @tool
    def place(proposal:dict,base:int=0,adjust_mm:float=0,forecast:dict|None=None) -> str:
        """First proposal requires intent (your mechanical and electrical plan), size_mm:[w,h], layers:2 or 4, planes:[] or two inner net names, centers:{ref:[bbox_center_x_mm,y,CCW_degrees]} for ALL parts. Optional priority:[net],width_mm:0.20,clearance_mm:0.20,widths:{net:mm},via_mm:0.60,edge_side:{ref:left|right|top|bottom}. Min width/gap 0.20, via OD 0.50..1.20 drill 0.30, all parts top, rectangular outline, signal F/B, body envelope gap 0.35, edge 0.50, lateral ports including profiled terminals face edge gap 0.50..1.50. Rotate schematic mouth vector with the part. Keep the full width clear to that edge. See access for blockers. Unknown terminal profiles allow candidate only. 0/90/180/270. For a branch give base=ANY previous layout or route job and only changed fields, centers merges, other fields replace. adjust_mm (0..10) authorizes minimal collision corrections only for submitted centers, preserving angles. Read returned shifts. READY is geometry only. Inspect blocked_entries for pads with no legal start even on a bare layout."""
        if modern and not base:
            plan=intent.frozen(w)
            if not str(proposal.get("intent","")).strip():
                proposal=dict(proposal,intent=plan["mechanical"]+" "+plan["electrical"])
            if automatic and "priority" not in proposal:
                nets=[net for v in plan.get("module_notes",{}).values() for net in v.get("priority",[])]
                if nets:proposal=dict(proposal,priority=list(dict.fromkeys(nets)))
        if not base and not str(proposal.get("intent","")).strip():
            raise ValueError("First submit your own mechanical/electrical intent")
        return w.place(proposal,base,adjust_mm,forecast=forecast)

    @tool
    def route(layout:int,expectation:str,promote:list[str]|None=None,seconds:int=90,
              launch:int=-1,order:int=0,share:bool=True,attempt:int=0,trial:dict|None=None,forecast:dict|None=None,copper:dict|None=None) -> str:
        """Real search from READY layout. promote is a priority set. seconds 5..200. launch -1 adaptive or single 0..10; order 0..3, share plane access, attempt 0..2. Strict default. ONLY with explicit run authorization, optional trial={reason:string,body_inset_mm:number,clock_vias_per_net:integer}. Inset shrinks the via exclusion rectangle inward on all sides (zero size removes it). Positive clock limit allows signal on both outer layers. Unspecified limits stay strict. Per-call only, independent strict readback always recorded."""
        return w.route(layout,expectation,promote,seconds,launch,order,share,attempt,trial,forecast=forecast,copper=copper)

    @tool
    def move_group(base:int,refs:list[str],pivot:str,expectation:str,dx_mm:float=0,dy_mm:float=0,
                   turn:int=0,tweaks:dict|None=None,forecast:dict|None=None) -> str:
        """Branch from any job. Rotate refs about pivot member bbox center by CCW turn (0/90/180/270), translate (+Y down), then apply member tweaks {ref:[dx_mm,dy_mm,extra_CCW]} in board axes. Other parts fixed. Returns a layout for resume or route."""
        return w.move_group(base,refs,pivot,expectation,dx_mm,dy_mm,turn,tweaks,forecast=forecast)

    @tool
    def path_lengths(job:int,links:list[list[str]]) -> str:
        """Read physical routes. Each link is [from_ref.pin, to_ref.pin] on a single net. Check each row. INVALID and UNVERIFIED have no length. Add sections across components yourself. No stub, barrel or package delay. 1..32 links."""
        from .review_paths import measure
        return measure(w,job,links)

    @tool
    def retrospective(job:int) -> str:
        """Inspect a partial job, repeated open nets, traded failures, measured obstacle incidence, affected pins and positions across branches. Counts are observations, not prescriptions."""
        return review_branch.retrospective(w,job)

    @tool
    def rearrange(job:int,experiments:list[dict]) -> str:
        """Test 1..6 independent placement alternatives from the SAME copper job. Each is {expectation:string,groups:[{refs:[ref,...],pivot:member,dx_mm:0,dy_mm:0,turn:0,tweaks:{ref:[dx,dy,extra_CCW]}}]}. Disjoint groups move simultaneously; optional offsets in mm, +Y down, CCW 0/90/180/270, tweaks after rotation. Returns layout IDs, geometric errors, copper impact and nearest supply capacitor pad distances by marked value. Distances are not electrical signoff. YOU choose which to actually test with resume(job,layout=...). No automatic routing."""
        if active:return explore.batch(w,job,experiments)
        return review_branch.batch(w,job,experiments)

    if active:
        @tool
        def anchor(action:str="list",job:int=0,reason:str="") -> str:
            """First strict PASS auto-saved. list returns saved layout and copper ID. keep(job,reason) promotes your preferred strict PASS. restore(reason) goes back to the saved route or restore(job,reason) to another verified PASS. Sets rearrange(job=0) source. Immutable history. Still explicitly assess, blind_review, review and deliver your chosen job."""
            return explore.anchor(w,action,job,reason)

    @tool
    def plane_access(job:int,net:str) -> str:
        """Test direct escape independently on each non-plated pad of an open inner-plane net. Compare current vs bare placement for failed pads. Does not add copper. Timeout is unknown; shared access and mutual competition are not modeled."""
        return review_branch.plane_access(w,job,net)

    @tool
    def resume(job:int,expectation:str,release:list[str]|None=None,layout:int=0,promote:list[str]|None=None,
               seconds:int=90,attempt:int=0,trial:dict|None=None,preview:bool=False,negotiate:bool=False,reuse_planes:list[str]|None=None,forecast:dict|None=None,copper:dict|None=None) -> str:
        """Continue partial_map or verified copper. release lists completed nets to rip up. layout is an optional READY layout for changed poses only. preview=true shows affected nets without routing. Moved pads, clearance hits, differential channels and local pour nets can widen release. Other traces/vias frozen. promote=[nets in desired priority order within search set], coupled pairs still atomic first. negotiate=true allows bounded exchanges only among unfrozen nets on dense boards, reverting failed trials, and bounded same-net paths to existing plane contacts. seconds 5..200, attempt 0..2. reuse_planes optionally lists plane nets in the search set for reusing intact pad-to-via branches from the nearest sealed direct ancestor with the same contract (starting with job). No plane net counts as complete until all pads succeed. If no usable branches, normal plane search applies. Repeat any authorized trial explicitly. Compare gains and losses."""
        return w.resume(job,expectation,release,layout,promote,seconds,attempt,trial,preview,negotiate,reuse_planes,forecast=forecast,copper=copper)

    @tool
    def inspect_layout(job:int,net:str="",refs:list[str]|None=None,pad:str="",zoom:int=1,layer:int=0) -> str:
        """ASCII geometry for your job, zoom 0 board..4 single pad. Focus refs or pad REF.PIN or net. 0 top, 1 bottom, 2 planned plane. Net includes exact copper coordinates. 1 mm=1e6 nm."""
        return w.observe(job,net,refs,pad,zoom,layer)

    @tool
    def evidence(job:int,topic:str,page:int=0) -> str:
        """Inspect 'failure' (blockers, chains), 'repair' (retained nets and release causes), 'pad_entry' (bare vs current copper, grid start faces and straight exit directions for the failed net), 'result', 'requests', 'layout', 'preflight', 'topology' (estimates), 'drc', 'metrics' (list available measurements), or any listed metric. JSON pages start at 0."""
        raw=canonical(w.evidence(job,topic))
        if len(raw)<9500:
            return w.evidence(job,topic)
        return dict(page=page,pages=(len(raw)+9499)//9500,fragment=raw[page*9500:(page+1)*9500])

    @tool
    def compare(first:int,second:int) -> str:
        """Compare two of your jobs. Actual placement, constraints, failures, and when available measured net changes."""
        if minimal:return review_minimal.compare(w,first,second)
        result=w.compare(first,second)
        if trade:result["tradeoffs"]=review_choices.pair(w,first,second)
        return result

    @tool
    def review(job:int,observation:str,decision:str,other:int=0,responses:dict|None=None) -> str:
        """Record a concise finding citing physical evidence, prediction or outcome and your keep/revise/restore decision. other optional comparison job. To restore, use the old job as base or deliver its PASS route.
        Phase 6 PASS requires blind_review first, then responses={issue_id:{action:accept|unverified|revise|restore,reason:string}} for every issue ({} if none)."""
        w.checked(job)
        proof = {}
        if phase6 and (responses is not None or w.checked(job)[1]["status"]=="PASS"):
            proof["disposition"]=review_blind.disposition(w,job,responses)
        if phase5 and w.manifest.get("simulation_policy"):
            record = intent.assessed(w,job)
            proof["simulation_reviewed"] = record["simulation"].get("evidence")
            proof["score_reviewed"] = record.get("scorecard",{}).get("evidence")
        return dict(recorded=job,other=other,**proof,changes=w.compare(other,job) if other else None,seconds_left=w.remaining())

    @tool
    def history() -> str:
        """Only your jobs. IDs are permanent. Branch from any job and choose any reviewed PASS route."""
        rows=[]
        for path in sorted(w.jobs.glob("*/result.json")):
            r=load(path)
            rows.append([r["job"],load(path.parent/"request.json")["parent"],r["layout"],r["status"],r.get("diagnostic",{}).get("net")])
        return dict(columns="job,parent,layout,status,failed_net",rows=rows,seconds_left=w.remaining(),
                    **({"saved":(explore.incumbent(w) or {}).get("job")} if active else {}),
                    **({"candidates":review_choices.inventory(w)} if trade or minimal else {}))

    @tool
    def deliver(job:int,review:str) -> str:
        """Seal your chosen PASS or authorized CONDITIONAL route after actual copper inspection and review. State deviations, why it was kept and remaining uncertainties. This is final."""
        return w.deliver(job,review)

    if rework is not None:
        if rework.w is not w or tuning:
            raise ValueError("wrong rework workspace")

        @tool
        def repair_incremental(policy:dict,nets:list[str]|None=None,seconds:int=180) -> str:
            """Append routes to the sealed head. Empty nets discovers open signals. Pass the
            approved policy including protected net names, exact_pours, top_only, no_via_bodies
            (ref and size_mm), mask_windows and min_width in mm. Defaults lock zone fills and
            use project width. PARTIAL advances to verified progress, check pending and excluded.
            path_limits specify net, source, sink and max_mm. REVIEW_REQUIRED stores a separate
            candidate without advancing head. NO_PROGRESS does not prove infeasibility."""
            return rework.repair_incremental(policy,nets or [],seconds)

        @tool
        def repair_signal(net:str,protect:list[str],seconds:int=90) -> str:
            """Route one empty signal from the current sealed two-layer checkpoint.
            Preserve all physical terminal connections plus exact filled polygons for
            the named connected pours. Advance head only on accepted, verified repair."""
            return rework.repair_signal(net,protect,seconds)

        @tool
        def checkpoint(action:str="list",i:int=-1,base:int=-1,name:str="",reason:str="",net:str="") -> str:
            """list versions. inspect i (optional net) reads real terminal groups. compare i to base (default 0=start).
            select i changes the next comparison parent only. restore i copies the sealed board and project with
            verified hashes to out/NAME.kicad_pcb and selects it. Give a new name without extension. Both actions need
            reason. ID -1 = head. A restore is a new branch, use the returned path for your next edit."""
            return rework.use(action,i,base,name,reason,net)

        if notebook is not None:
            @m.tool(structured_output=False)
            def eda(program:str,engine:str="kicad",timeout:int=90,base:int=-1) -> str:
                """Offline Python (pcbnew on kicad; numpy/scipy/shapely on scientific). Each call starts fresh at cad/.
                Read start.kicad_pcb, start.kicad_pro, sch/, netlist.json, feedback/. Write only out/. Env KICAD_CLI,
                JAVA, JAR, KPY. Timeout <=300. Each changed board saved at end of call gets automatic refill and diff.
                Set base to the checkpoint you edited (-1=head). For siblings select the next parent via checkpoint.
                fixed/broken=whole nets. merged/split=sample pad pairs on partial nets. Width units um. No signoff."""
                return canonical(rework.execute(notebook,program,engine,timeout,base))
    return m


if __name__=="__main__":
    w=Workspace(sys.argv[1])
    if not (w.root/"start.json").exists():
        save(w.root/"start.json",{"time":time.time()})
    if sys.argv[2:]==["--rework"]:
        from .review_rework import Rework
        if not (w.root/"cad"/"out").is_dir() or not (w.root/"cad"/"start.kicad_pcb").is_file():
            raise ValueError("Rework needs an existing sealed CAD workspace")
        build(w,rework=Rework(w)).run(transport="stdio")
    else:
        build(w).run(transport="stdio")
