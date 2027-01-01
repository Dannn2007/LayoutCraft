"""Run with python3 -m layoutcraft."""
import argparse, json, sys, time
from pathlib import Path
from .agent import Agent
from .project import sha, digest
from .verify import verify

def audit(run):
    if (run/"adaptive.json").is_file():
        from .adaptive import audit as check
        return check(run,audit)
    if (run/'portfolio.json').is_file():
        from .portfolio import audit as replay
        return replay(run,audit)
    def read(p):
        return json.loads((run/p).read_text())
    m=read("manifest.json")
    if m["status"]!="DELIVERED": raise ValueError("No verified delivery")
    pcb=run/m["pcb"]
    if sha(pcb)!=m["verification"]["board_sha256"]: raise ValueError("T05-I board hash mismatch")
    snap=read("delivery/snapshot.json")
    d=read("design.json")
    if m["verification"].get("level")=="V3":
        from .rulebook import attach,signature
        if (digest(d["c"])!=m["contract_hash"] or signature(d)!=m["rules_signature"]
                or sha(run/"design.json")!=m["design_sha256"] or sha(pcb.parent/"snapshot.json")!=m["snapshot_sha256"]):
            raise ValueError("Design, contract or snapshot changed")
        if sha(pcb.parent/"rules"/"report.json")!=m["report_sha256"]:
            raise ValueError("Rule report changed")
        if m.get("kernel_version") in ("planner-0.4","planner-0.5","planner-0.6","planner-0.7","planner-0.8","planner-0.9","planner-0.10","planner-0.11","planner-0.12","planner-0.13","planner-0.14") and sha(run/"engineering.json")!=m["engineering_sha256"]:
            raise ValueError("Engineering ledger changed")
        if m.get("kernel_version") in ("planner-0.6","planner-0.7","planner-0.8","planner-0.9","planner-0.10","planner-0.11","planner-0.12","planner-0.13","planner-0.14"):
            from .vendor_docs import confirm
            records=read("manuals.json")
            if (digest(records)!=m["manuals_hash"] or d["intent"]["manuals_hash"]!=m["manuals_hash"]
                or read("engineering.json")["analysis"]["manuals"]!=records):raise ValueError("Manual evidence changed")
            for mpn,record in records["documents"].items():
                if record["status"]=="REVIEWED":confirm(record["document"],mpn)
            for part in records["parts"]:
                if "land_check" not in part:continue
                from .vendor import validate_part
                doc=records["documents"][part["mpn"]]["document"]
                proof={}
                if (validate_part(d["items"][part["ref"]],doc,d["libroot"],proof)
                    or proof.get("land_check")!=part["land_check"]):raise ValueError("Land pattern changed")
        if m.get("kernel_version") in ("planner-0.5","planner-0.6","planner-0.7","planner-0.8","planner-0.9","planner-0.10","planner-0.11","planner-0.12","planner-0.13","planner-0.14"):
            if digest(read("circuit-policy.json"))!=m["circuit_hash"] or digest(d["circuit_policy"])!=m["circuit_hash"]:
                raise ValueError("Circuit policy changed")
        if m.get("kernel_version") in ("planner-0.4","planner-0.5","planner-0.6","planner-0.7","planner-0.8","planner-0.9","planner-0.10","planner-0.11","planner-0.12","planner-0.13","planner-0.14"):
            for i,row in enumerate(m["repairs"],1):
                if read("repair-%d.json"%i)!=row:raise ValueError("Repair ledger changed")
            if digest(m["repairs"])!=m["repairs_hash"]:raise ValueError("Repair hash changed")
        if m.get("kernel_version")=="planner-0.7":
            from .feedback import audit_feedback
            audit_feedback(run,m,d)
        routing=snap["copper"]["routing"]
        if routing!=m["routing"] or m["router"]!=d["router"]:raise ValueError("Router ledger changed")
        if routing["algorithm"]=="freerouting":
            if Path(routing["source"]).name!=routing["source"]:raise ValueError("Invalid session folder")
            work=run/routing["source"]
            for suffix in ("dsn","ses"):
                if sha(work/("route."+suffix))!=routing[suffix+"_sha256"]:
                    raise ValueError("Freerouting "+suffix+" changed")
        if d.get("fabrication_version"):
            from .fabrication import audit as audit_fabrication
            audit_fabrication(run,d,m)
        original=signature(d)
        attach(d,read("extra-rules.json"))
        if original!=signature(d):raise ValueError("Rule inputs changed")
    actions=[e["action"] for e in map(json.loads,(run/"events.jsonl").read_text().splitlines()) if e["event"]=="action"]
    result=verify(pcb.with_suffix(".kicad_sch"),pcb,d,snap["candidate"],snap["copper"],run/("audit-"+str(time.time_ns())),run/"evidence")
    if m.get("kernel_version") in ("planner-0.5","planner-0.6","planner-0.7","planner-0.8","planner-0.9","planner-0.10","planner-0.11","planner-0.12","planner-0.13","planner-0.14") and result.get("circuits")!=m["verification"].get("circuits"):
        raise ValueError("Circuit measurements changed")
    if d.get("joint"):
        from .objectives import audit_joint
        audit_joint(run,m,d,result)
    if digest([actions,m["candidates"],result["readback_hash"]])!=m["deterministic_replay_hash"]:
        raise ValueError("Replay ledger mismatch")
    if result["status"]!="PASS": raise ValueError(result["failures"])
    return result

def parser():
    cli=argparse.ArgumentParser(prog="layoutcraft")
    sub=cli.add_subparsers(dest="cmd",required=True)
    inc=sub.add_parser("repair-incremental",help="Add copper to a partially routed two-layer KiCad project")
    inc.add_argument("pcb")
    inc.add_argument("--out",required=True)
    inc.add_argument("--policy",help="JSON protection policy. Default locks all zone fills.")
    inc.add_argument("--net",action="append",default=[],help="Restrict to these signals. Default discovers all open signals.")
    inc.add_argument("--seconds",type=int,default=300)
    inc.add_argument("--strategy",choices=["joint","certified","negotiated","pool","legacy"],default="joint",
                     help="Joint with face protection, certified search only, negotiation, pooled paths, or legacy")
    patch=sub.add_parser("repair-signal",help="Route one empty net on a frozen two-layer KiCad board")
    patch.add_argument("pcb")
    patch.add_argument("--out",required=True)
    patch.add_argument("--net",required=True)
    patch.add_argument("--protect",action="append",default=[],help="Preserve this connected pour exactly")
    patch.add_argument("--engine",choices=["native","freerouting"],default="native")
    patch.add_argument("--planner",choices=["local","deepseek-flash"],default="local")
    patch.add_argument("--seconds",type=int,default=300)
    design=sub.add_parser("design",help="Plan, place, route and verify a KiCad schematic")
    design.add_argument("schematic")
    design.add_argument("--library-map",help="Opt-in pinned footprint catalog for engineering prototypes")
    research=sub.add_parser("research",help="Check TI datasheet, package, layout pages and reference labels")
    research.add_argument("mpn")
    research.add_argument("--datasheets",choices=("auto","online","offline"),default="auto")
    design.add_argument("--datasheets",choices=("auto","online","offline","off"),default="auto",
                        help="Reviewed cache then TI, fresh TI lookup, cache only or no lookup")
    design.add_argument("--contract")
    design.add_argument("--router",choices=("native","freerouting"),default="native")
    design.add_argument("--freerouting-seed",type=int,default=552,help="Stable ordering seed for dense DSN variants")
    design.add_argument("--freerouting-net",action="append",default=[],help="Network to delegate. Repeat as needed.")
    design.add_argument("--rules-profile",help="Extra LayoutCraft rule bindings in JSON")
    design.add_argument("--out",default="runs/"+time.strftime("%Y%m%d-%H%M%S"))
    design.add_argument("--driver",choices=("api","stdio","rules"),default="api")
    design.add_argument("--fab-profile",help="Optional stricter process JSON for --local-search")
    design.add_argument("--no-b",action="store_true",help="Explicit single-planner control")
    design.add_argument("--paired-review",action="store_true",help="Two independent B calls per review in --engineer. Keep matching evidence only. Both count against --reviews.")
    design.add_argument("--quality-limits",help="Adaptive JSON limits for measured geometry and manufacturing")
    design.add_argument("--experience",help="Optional aggregate experience.json from other schematics")
    design.add_argument("--adaptive",action="store_true",help="Single-A chief with measured forecasts and budgeted scheme replanning")
    design.add_argument("--chief",action="store_true",help="Single A leads planning, tool use, placement and measured repairs")
    design.add_argument("--tool-budget",type=int,default=12,metavar="N")
    design.add_argument("--engineering-input",help="Optional dielectric data and DC load cases for chief instruments")
    design.add_argument("--allow-freerouting",action="store_true",help="Allow A to select a configured Freerouting installation")
    design.add_argument("--local-search",action="store_true",help="Independent fixed-budget baseline and local replanning with optional pre-route B risk forecasts")
    design.add_argument("--retain-kernel",action="store_true",help="Shared kernel, A challenge, independent B repairs. Enables engineer mode. Budgets are per branch.")
    design.add_argument("--calls",type=int,default=16)
    design.add_argument("--reviews",type=int,default=6)
    design.add_argument("--seconds",type=float,default=360)
    design.add_argument("--engineer",action="store_true",help="Topology search with measured post-route experiments from planner A")
    design.add_argument("--topology",action="store_true",help="Joint placement, crossing graph, layer planning, via removal and electrical guards")
    design.add_argument("--power",action="store_true",help="Joint search with local power copper, bypass paths and via selection")
    design.add_argument("--joint",action="store_true",help="Joint electrical, outline and via optimization with PCB readback")
    design.add_argument("--optimize-rounds",type=int,choices=range(13),metavar="0..12",
                        help="Post-route placement trials. Default 4 on boards with 20+ parts, 0 otherwise.")
    design.add_argument("--writes",type=int)
    group=design.add_mutually_exclusive_group()
    design.add_argument("--no-circuit-policy",action="store_true",help="Log circuit hypotheses without applying their soft preferences")
    design.add_argument("--scheme",choices=("S1","S2","S3"),help="Use this feasible engineering scheme")
    group.add_argument("--propose-only",action="store_true",help="Stop after comparing engineering schemes")
    group.add_argument("--copilot",action="store_true")
    group.add_argument("--approve",metavar="approval.json")
    design.add_argument("--ticket",help="Reviewed approval digest")
    sub.add_parser("verify",help="Fresh independent readback and KiCad checks").add_argument("run")
    return cli

def main():
    opt=parser().parse_args()
    if opt.cmd=="repair-incremental":
        policy=json.loads(Path(opt.policy).read_text()) if opt.policy else {}
        result=Agent.repair_incremental(opt.pcb,opt.out,policy,opt.net,opt.seconds,opt.strategy)
        print(json.dumps(result,ensure_ascii=False))
        return 0 if result["status"] in ("TARGETS_CONNECTED","NO_TARGETS") else 2
    if opt.cmd=="repair-signal":
        result=Agent.repair_signal(opt.pcb,opt.out,opt.net,opt.protect,opt.seconds,opt.engine,opt.planner)
        print(json.dumps(result,ensure_ascii=False))
        return 0 if result["status"]=="SIGNAL_CONNECTED" else 2
    if opt.cmd=="research":
        from .vendor_docs import research
        try: result=research(opt.mpn.upper(),opt.datasheets)
        except ValueError as exc:raise SystemExit(str(exc))
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result["status"]=="REVIEWED" else 2
    if opt.cmd=="verify":
        try: result=audit(Path(opt.run).resolve())
        except Exception as exc:
            print("UNVERIFIED",exc,file=sys.stderr)
            return 1
        print(json.dumps(result,ensure_ascii=False))
        return 0
    if opt.adaptive:opt.chief=True
    if (opt.quality_limits or opt.experience) and (not opt.adaptive or opt.propose_only):
        raise SystemExit("Quality options require full adaptive design")
    if opt.chief:
        if ((opt.driver=="rules" and not opt.adaptive) or opt.local_search or opt.retain_kernel or opt.approve or opt.copilot or opt.paired_review
                or opt.scheme or opt.no_circuit_policy or opt.router!="native" or opt.freerouting_net):
            raise SystemExit("--chief requires an A driver and standalone design. Use --allow-freerouting for optional routing.")
        if opt.optimize_rounds is None:opt.optimize_rounds=2
        if opt.calls<(2 if opt.propose_only else 3) or not 0<=opt.tool_budget<=48 or opt.optimize_rounds>4:
            raise SystemExit("Check chief budgets: at least 3 decisions (2 for proposals), tools 0..48, rounds 0..4")
        opt.local_search=opt.no_b=True
        opt.reviews=0
    elif opt.allow_freerouting or opt.engineering_input:
        raise SystemExit("--engineering-input and --allow-freerouting require --chief")
    if opt.writes is None:opt.writes=3*(1+opt.optimize_rounds) if opt.chief else 4
    if opt.paired_review and (not opt.engineer or opt.no_b or opt.driver=="rules" or opt.reviews<2):
        raise SystemExit("--paired-review requires --engineer, B enabled, and at least two reviews")
    if opt.fab_profile and not opt.local_search:raise SystemExit("--fab-profile requires --local-search")
    if opt.local_search:
        if any([opt.approve,opt.copilot,opt.propose_only and not opt.chief,opt.paired_review,opt.scheme,opt.retain_kernel]) or opt.router!="native":
            raise SystemExit("Use native standalone automatic runs for --local-search")
        if opt.optimize_rounds is None:opt.optimize_rounds=2
        if opt.optimize_rounds>(4 if opt.chief else 2) or opt.writes<3*(1+opt.optimize_rounds):
            raise SystemExit("Allow three writes per layout and at most two local replans (four in chief mode)")
        opt.engineer=True
    if opt.retain_kernel:opt.engineer=True
    if opt.engineer:opt.topology=True
    if opt.topology:opt.power=True
    if opt.power:opt.joint=True
    if opt.approve and opt.scheme:raise SystemExit("Approval fixes the scheme")
    if bool(opt.approve)!=bool(opt.ticket): raise SystemExit("Both --approve and --ticket are required")
    if opt.retain_kernel:
        if any([opt.approve,opt.copilot,opt.propose_only,opt.paired_review,opt.scheme]) or opt.router!="native":
            raise SystemExit("Use native autopilot for retained comparisons")
        from .portfolio import run
        b=run(opt)
        print(json.dumps(dict(status=b['status'],outputs=b['outputs'],pcb=b.get('pcb'))))
        return 0 if b['status']=='DELIVERED' else 1
    if opt.adaptive:
        from .adaptive import run
        try:m=run(opt)
        except FileExistsError:raise SystemExit("Choose a new --out directory.")
        print(json.dumps({k:v for k,v in m.items() if k!="verification"},ensure_ascii=False))
        return 0 if m["status"] in ("DELIVERED","PROPOSED") else 1
    try: agent=Agent(opt)
    except FileExistsError: raise SystemExit("Choose a new --out directory. Prior runs are read-only.")
    m=agent.run()
    from .report import render
    render(agent)
    print(json.dumps({"status":m["status"],"reason":m["reason"],"output":str(agent.path),
            "report":str(agent.path/"report.html"),"verification":m.get("verification"),
            "ticket":m.get("ticket"),"scheme":m.get("scheme"),"repairs":len(m.get("repairs",[]))},ensure_ascii=False))
    return 0 if m["status"] in ("DELIVERED","AWAITING_APPROVAL","PROPOSED") else 1

if __name__=="__main__":
    sys.exit(main())
