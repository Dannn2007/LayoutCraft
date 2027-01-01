"""Launch one isolated Claude Code session against the configured DeepSeek endpoint."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from .project import save, sha, digest
from .review_session import Workspace

TOOLS = ("schematic","place","route","move_group","resume","inspect_layout","evidence","compare","review","history","deliver","retrospective","rearrange","plane_access","path_lengths")
SYSTEM = """你是独立负责这次 PCB 的唯一设计工程师。仅使用提供的 LayoutCraft 工具，schematic 是本次唯一设计输入。工具提供原理图和标准封装、精确几何、真实布线、分层字符地图、检查与历史版本。所有设计判断和最终选择由你做。每个 job 是独立快照，旧版不会被覆盖。程序不会替你选板。route 从布局全布。resume 从 partial_map 或已通过的布线 job 续布，可先 preview，再自主决定 release 拆哪些网络。move_group 可整体变换和块内微调，给 resume 传旧布线 job 和新布局 layout 可保留无关铜线。留意 blocked_entries 和 entry_check。可用 evidence 的 pad_entry 比较移除走线前后的焊盘出线条件。出现 placement_review 或冲突反复转移时，主动用 retrospective 复盘，在下一次重复搜索前回到布局层。自行定义功能组，rearrange 可同时尝试成组移动和组内微调，预览后自主选分支实布。用 compare 核查供电焊盘距离、收益与退化，未验证的半成品不得交付。"""
TASK = """只凭这张已验收原理图，理解电路功能，主动提出并选择机械与电气方案，完成可编辑的整板布局布线。不改原理图。未知条件按明确假设继续。板框、位置、朝向、层叠和走线策略自行决定，接口可以靠近，兼顾紧凑与可操作性。
严格遵守项目要求。任何过孔的铜环都不得接触 MCU 本体投影。晶振与 MCU 同面，连接二者的振荡网络含支线只走该元件面，不得用过孔或通孔换层。没有放宽授权。
请自己评审、发现问题并调整布局布线。按实际用途关注连接、机械、供电回流与热、关键信号、装配接手和成本。首次提交包含完整机械和电气方案及每件位姿。用 inspect_layout 或 evidence 查看实际证据，用 review 记录简短可核实的发现、预期与决定。自己选择改动范围，用 base 从任一旧版派生，用 compare 复核前后变化，必要时回到原分支。失败时利用实际反馈继续。即使布通，也要主动审查真实铜线，检查副作用，再决定是否值得改进。保留有依据的决定即可，无需为改而改。
最后用 deliver 封存你亲自选定并核查的 PASS 布线任务。不能用部分连接或预检代替合格成品。注意工具返回的剩余时间，预留复核与提交时间。预算结束仍未通过就报告具体阻塞及未验证项。用中文报告你自己的决定、修复和风险。"""


def resume_own_work(w,previous,model,*,authorized=False,checkpoint=0,post_review=False):
    old=Workspace(previous)
    if old.manifest.get("phase6"):
        raise ValueError("Cannot resume a phase 6 board without its engineering review contract")
    evidence=old.root/"evidence"
    launch=json.loads((evidence/"launch.json").read_text())
    if (old.manifest["source_data"]!=w.manifest["source_data"] or launch["model"]!=model or
        not (evidence/"exit.json").is_file() or (old.root/"selection.json").exists()!=post_review
        or old.manifest.get("allow_project_trial") or old.manifest.get("offline_only")
        or (old.manifest.get("inherited_jobs") and not checkpoint) or launch["source"]!=w.manifest["source"]):
        raise ValueError("Need a finished, unselected strict session of this model and the same source")
    if post_review and not checkpoint:raise ValueError("Explicit sealed delivery required")
    if checkpoint:
        from .review_branch import pin, rooted
        if authorized or launch.get("authorized_continuation"):
            raise ValueError("Repair sessions remain strict")
        rooted(old,checkpoint)
        if post_review:
            from .review_branch import pin_delivery
            pin_delivery(w,old,checkpoint)
        else:
            pin(w,old,checkpoint)
    jobs=[]
    for path in sorted(old.jobs.glob("*/seal.json")):
        index=int(path.parent.name)
        folder,r=old.checked(index)
        if r["status"]=="PASS" and not post_review:
            raise ValueError("A strict PASS is available; review it first")
        jobs.append(index)
    if not any(old.checked(i)[1]["status"] in ("TIMEOUT","SEARCH_FAILED","FAIL") for i in jobs):
        raise ValueError("No strict search failure")
    for i in jobs:
        shutil.copytree(old.folder(i),w.folder(i))
    dst=w.root/"evidence"
    for name in ("launch.json","session.jsonl","events.jsonl","exit.json"):
        shutil.copyfile(evidence/name,dst/("prior-"+name))
    shutil.copyfile(evidence/"events.jsonl",dst/"events.jsonl")
    w.manifest.update(allow_project_trial=authorized,inherited_jobs=jobs,prior_events=sha(dst/"events.jsonl"),
                      prior_session=sha(dst/"prior-session.jsonl"),prior_launch=sha(dst/"prior-launch.json"))
    save(w.root/"run.json",w.manifest)


def provider(*,isolated_server=False):
    config=json.loads((Path.home()/".claude/settings.json").read_text())["env"]
    url=config["ANTHROPIC_BASE_URL"].rstrip("/")
    model=config["ANTHROPIC_MODEL"].split("[")[0]
    if url!="https://api.deepseek.com/anthropic" or not model.startswith("deepseek-"):
        raise ValueError("Expected the configured DeepSeek provider")
    key=config.get("ANTHROPIC_AUTH_TOKEN") or config.get("ANTHROPIC_API_KEY")
    if not key and isolated_server:
        # The MCP server intentionally strips the parent's environment.
        raise ValueError("The isolated reviewer needs the configured DeepSeek key in Claude settings")
    return url,model,key or os.environ["DEEPSEEK_API_KEY"]


def run(root,sch,seconds=None,*,objective=None,engineering=False,minimal=False,native=None,libs=(),
        resume=None,from_version=None,review=None,references=(),fresh_review=False,layout_only=False,**legacy):
    """Use the same native execution boundary as the CLI. Never fall back silently."""
    if root is None or sch is None or legacy:
        raise ValueError("Provide a schematic and a new output directory. Historical actions require legacy_run.")
    if sum((engineering,minimal,native is not None))>1:
        raise ValueError("Specify only one native mode")
    from . import review_native
    mode=native if native is not None else ("full" if engineering else "basic" if minimal else "project")
    if mode!="project":
        if mode not in review_native.HELP:raise ValueError("Unknown native mode")
        if seconds is None:seconds=900
    return review_native.run(sch,root,mode,seconds,objective,libs,
                             resume=resume,from_version=from_version,review=review,references=references,
                             fresh_review=fresh_review,layout_only=layout_only)


def legacy_run(root,sch,seconds,continuation=None,*,strict_continuation=None,checkpoint=0,objective="",review_retry=False,post_review=False,tune_spec=None,engineering=False,compact=False,scorecard=None,guidance=True,minimal=False):
    if minimal and (engineering or tune_spec or post_review or continuation or strict_continuation or checkpoint or review_retry):
        raise ValueError("Use --minimal only on an independent schematic design")
    if scorecard and not engineering:raise ValueError("Use --engineering with --scorecard")
    if compact and not engineering:raise ValueError("Use compact only in a fresh engineering run")
    if engineering and (tune_spec or post_review or continuation or strict_continuation or checkpoint or objective or review_retry):
        raise ValueError("Independent schematic-only session. No history, hints or overrides.")
    url,model,key=provider(isolated_server=True) if engineering else provider()
    exe=shutil.which("claude")
    w=Workspace.create(root,sch,seconds)
    task=TASK
    if checkpoint and not strict_continuation:
        raise ValueError("checkpoint requires strict continuation")
    if strict_continuation:
        if continuation:
            raise ValueError("Choose exactly one continuation mode")
        resume_own_work(w,strict_continuation,model,checkpoint=checkpoint,post_review=post_review)
        task="""继续你自己从这张原理图独立完成的同一次设计。原会话结束，history 中保留你此前的作业，evidence 可以查阅各版本的 layout、requests、result、failure、pad_entry。自行复盘已有现场，选择下一步。保留全部严格规则，没有放宽授权。工具只提供事实和执行操作，不代替判断。用已有方案时不必重复提交全部位姿。
"""+TASK
    if checkpoint:
        a=w.manifest["repair_anchor"]
        task=f"""从你上次的作业 {checkpoint} 继续完成同一块板，已搜索到 {len(a['retained'])} 条网络，余 {len(a['remaining'])} 条。你独立做所有设计决策。只使用这个作业及新分支的铜线，不从空板全布。原方案、板框、叠层、线宽、严格规则不变。禁止放宽，任何过孔铜环不得触及 MCU 本体，晶振和 MCU 同面，振荡网络及支线全程同面不换层。
先用 retrospective 复盘跨分支冲突，查看原理图和实际空间证据。设计已持续失败，请在本轮主动回到布局层，自己确定模块成员、相对位置与方向，提出可检验的假设和副作用。用 rearrange 或 move_group 做实际模块重排和块内微调，检验你选的方案是否能改善真实布线。不要为了改动而保留更差结果。关键是解决所有未连接且保护原有成果。
用 resume(job=原铜线作业,layout=新READY布局)实际试布。可从同一个历史起点或新分支继续。已完成网络需要主动拆线时才给 release，自动失效网络可查看预览。promote 顺序由你选。历史版本中的 blocked_pads 曾经列的是网络全部成员，不能据此判断哪些焊盘被堵。用 plane_access 对未连平面网做逐焊盘对照，分析真实阻塞原因。可选 resume(negotiate=true) 在你允许重布的范围内尝试局部交换，未获授权的铜线保持不变。比较 supply_pad_distance_changes（供电引脚到同网同标称值电容的最近焊盘直线距离），主动审查去耦和回流风险。使用 compare 评审收益和退化，必要时扩大、缩小重排范围或回退。新的冲突反复出现时重新评审布局，避免反复做相同尝试。如果仍有可检验的改进，利用剩余预算验证，不要只写下一步建议。最终检查真实铜线，review 记录证据和选择，只有严格 PASS 才可 deliver。未通过就注明继续工作所选的作业号和准确阻塞。预算 {seconds} 秒，中文报告。"""
    if continuation:
        resume_own_work(w,continuation,model,authorized=True)
        task="""继续你本轮从原理图独立设计的同一任务。由于原进程无法接收追加消息，使用新会话接续。schematic 读取唯一设计输入。history 列出你自己本次已提交的任务号，evidence(job, topic) 可查 layout、requests、result、failure 等。本轮自己的布局可直接作为 base 或用于布线。你仍是唯一设计工程师，自主决定方案、调整和最终选版。
用户最新授权原文为“还是那样，如果是步不好，你可以放宽一些，让AI自己判断，放宽一些条件，先以布好为准。”
此前要求 MCU 本体投影（含相切）下没有过孔铜环，晶振与 MCU 同面且振荡网络及支线全程同面不换层。严格尝试已有困难，现在由你自行判断是否适度放宽、放宽何项及范围。可按需用 route 的 trial 参数逐次声明。不要改原理图，不能放宽连接正确性、制造底线或其他硬检查。板框、位置、层叠、策略由你决定，接口可紧凑。首要目标是尽快布通并交付。
自主评审与调整，用 review 记录简要证据和决定，用 compare 核对改动。布通后也请自行查看实际铜线，决定取舍。用 deliver 封存你选定的 PASS 或 CONDITIONAL 布线任务，明确偏离、影响和未证项。不要把部分连接当作交付。最后用中文说明决定、修复与风险。"""
    if review_retry:
        if not checkpoint or not strict_continuation:raise ValueError("Require a strict anchor")
        task=f"""你是这次原理图设计的唯一设计者，从你上次自己选定的作业 {checkpoint} 接着完成。已完成模块重排验证。原理图、板框、叠层、线宽、严格规则与起点的冻结铜线不变，不放宽任何条件。必须由你自己决定设计和选择，使用 resume 真实试布。新工具会在完整续布结果写入前按同网络、同层、同宽分割共线重叠并去掉完全重复的线段，严格保持铜形，不改变冻结网络。evidence 的 requests、result 和 failure 可复核之前的作业。用 compare 和 review 自主复核与选择，只有严格 PASS 并评审可接受才可 deliver。验收不通过就记录实际风险。预算 {seconds} 秒，中文总结。"""
    if post_review:
        if not checkpoint or not strict_continuation or review_retry:raise ValueError("Invalid review mode")
        task=f"""你独立交付的作业 {checkpoint} 已通过严格布通检查，现做独立电气复审。原板封存不动。请先看验收实测数据，再自主决定如何改进并实布验证，不能放宽规则或牺牲已有电气性能。以 resume 在这个起点或自己的新分支续布，可自行释放指定网络或布局重排。使用 path_lengths 复核端到端铜路和不同插向，compare 对照，review 给出权衡和结论。当且仅当严格 PASS 且复审可接受时用 deliver 选择新版，否则保留你已经交付的版本并实际注明不足。预算 {seconds} 秒，中文报告。"""
    system=SYSTEM
    if tune_spec:
        if not post_review or not strict_continuation or not checkpoint:raise ValueError("Tune a verified selection only")
        from . import review_tuning
        scope=json.loads(Path(tune_spec).read_text())
        _,r,d,p=w.state(checkpoint)
        nets=scope["nets"]
        if (not nets or len(set(nets))!=len(nets) or set(nets)-set(d["nets"]) or set(nets)&set(d["c"]["planes"])
            or scope["board"]!=r["board_sha256"]):raise ValueError("Invalid tuning contract")
        w.manifest["tuning"]=scope
        save(w.root/"run.json",w.manifest)
        baseline=review_tuning.signed_paths(w,checkpoint)
        system="你是独立负责本次 PCB 电气复审及局部调长的唯一设计工程师。只有你做设计决策。工具只给事实，执行你提出的 KiCad 原生局部调长，独立检查、留痕和回退。"
        task=f"""只在你已封存的严格 PASS 作业 {checkpoint} 基础上优化差分等长。原板全通，禁止重布整板，禁止改动元件、其他网络、过孔、规则、叠层。兼顾两种插向、回流与耦合，不牺牲电气性能。两种插向按真实端点分段合计，单位 mm。原始读回 {baseline}，端点 {scope["paths"]}。
先用 tuning_view 查看允许区段和端点。你独立决定在哪些段调长、补多少、向哪边、间距与幅度。用 tune_native 实际调用 KiCad 调长器验证你的方案。每次可从原作业或你的新 PASS 继续，segment 编号只对当前作业有效。每次实际编辑和验收约 20–45 秒，有时间就比较不同方案。失败查原因并换方案。用 compare、tuning_view 和 review 核实实际铜线与副作用。用 deliver 封存你评审通过的最佳严格 PASS，若无改善就保留原板。预算 {seconds} 秒。中文说明选择、测量值和不足。"""
    if objective.strip():
        task+="\n本次用户目标与验收范围（严格规则继续生效）\n"+objective.strip()
    ev=w.root/"evidence"
    names=["mcp__lc__"+t for t in TOOLS if not (checkpoint and t=="route")]
    if tune_spec:names=["mcp__lc__"+t for t in review_tuning.TOOLS]
    if minimal:
        from . import review_minimal,review_intent
        review_minimal.enable(w)
        system=review_intent.SYSTEM
        names=["mcp__lc__"+t for t in review_minimal.TOOLS]
        task=(TASK.splitlines()[0]+"\n"+TASK.splitlines()[1]+"\n"+review_minimal.PROMPT+
              f" 自主评审返工，预算 {seconds} 秒。用 deliver 封存自己选定的严格 PASS，说明证据和未验证风险。")
        if objective.strip():task+="\n"+objective.strip()
    if engineering:
        from . import review_intent as intent
        from . import review_decision
        system=intent.SYSTEM
        task=intent.TASK.split("\n")[0]+("\n"+intent.COMPACT if compact else "")+f" 预算 {seconds} 秒。\n"+review_decision.ENGINEERING_PROMPT
        if objective.strip():
            task+="\n本次用户目标与验收范围（严格规则继续生效）\n"+objective.strip()
        from . import review_score
        spec=review_score.validate(json.loads(Path(scorecard).read_text())) if scorecard else review_score.template()
        w.manifest.update(simulation_policy=1,scorecard=spec,scorecard_hash=digest(spec))
        if compact:w.manifest["compact"]=True
        from . import review_circuit
        w.manifest["phase6"]=dict(version=9,model=model,host="claude")
        names+=["mcp__lc__"+n for n in intent.EXTRA+review_circuit.TOOLS+("anchor","confirm_design")]
        w.manifest["engineering"]=True
        if guidance:
            from .review_knowledge import snapshot
            from .review_module import skill
            w.manifest["electrical_guidance"]=1
            w.manifest["module_guides"]=snapshot()
            w.manifest["module_skill"]=skill()
        save(w.root/"run.json",w.manifest)
    project=Path(__file__).resolve().parent.parent
    tool_env={"PATH":os.environ["PATH"],"HOME":str(Path.home()),"LANG":"en_US.UTF-8",
              "PYTHONDONTWRITEBYTECODE":"1","PYTHONUNBUFFERED":"1","PYTHONHASHSEED":"0"}
    server={"command":"/usr/bin/env","args":["-i",*[k+"="+v for k,v in tool_env.items()],
             sys.executable,"-B","-m","layoutcraft.review_mcp",str(w.root)],"cwd":str(project)}
    # Stdio clients can ignore cwd. Use an explicit, fixed module path as well.
    server["args"].insert(1,"PYTHONPATH="+str(project))
    launch=dict(version=subprocess.check_output([exe,"--version"],text=True).strip(),model=model,provider=url,
                tools=names,system=system,task=task,source=sha(sch),seconds=seconds,started=time.time(),
                authorized_continuation=bool(continuation),strict_continuation=bool(strict_continuation),checkpoint=checkpoint,
                hashes={f.name:sha(f) for f in sorted((project/"layoutcraft").glob("*.py"))},
                isolation="bare, new empty working directory and HOME, no builtin tools, strict MCP, no history")
    if "module_guides" in w.manifest:launch["module_guides_hash"]=digest(w.manifest["module_guides"])
    if "module_skill" in w.manifest:launch["module_skill_hash"]=digest(w.manifest["module_skill"])
    save(ev/"launch.json",launch)
    with tempfile.TemporaryDirectory(prefix="lc-review-") as tmp:
        work=Path(tmp)/"work"
        work.mkdir()
        env=dict(PATH=os.environ["PATH"],HOME=tmp,LANG="en_US.UTF-8",ANTHROPIC_BASE_URL=url,
                 ANTHROPIC_API_KEY=key,ANTHROPIC_MODEL=model,CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                 CLAUDE_CODE_MAX_OUTPUT_TOKENS="56000",MAX_THINKING_TOKENS="0",MCP_TOOL_TIMEOUT="350000",
                 MAX_MCP_OUTPUT_TOKENS="20000",API_TIMEOUT_MS="240000")
        args=[exe,"--bare","--no-session-persistence","--disable-slash-commands","--setting-sources","",
              "--strict-mcp-config","--mcp-config",json.dumps(dict(mcpServers={"lc":server})),
              "--tools","","--allowedTools",",".join(names),"--permission-mode","dontAsk",
              "--model",model,"--system-prompt",system,"--verbose","--output-format","stream-json","-p",task]
        with subprocess.Popen(args,cwd=work,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,text=True) as proc, (ev/"session.jsonl").open("x") as log:
            for line in proc.stdout:
                safe=line.replace(key,"[redacted]")
                try:
                    event=json.loads(safe)
                except json.JSONDecodeError:
                    continue
                kind=event.get("type")
                if kind=="system" and event.get("subtype")=="init":
                    row={k:event.get(k) for k in ("type","model","tools","mcp_servers","claude_code_version","session_id")}
                    print(row,flush=True)
                elif kind=="assistant":
                    msg=event["message"]
                    row=dict(type=kind,model=msg.get("model"),usage=msg.get("usage"),
                             content=[x for x in msg["content"] if x.get("type") in ("text","tool_use")])
                    print(time.strftime("%H:%M:%S"),row["model"],[x.get("name",x["type"]) for x in row["content"]],flush=True)
                elif kind=="result":
                    row={k:event.get(k) for k in ("type","subtype","is_error","result","duration_ms","num_turns","modelUsage","errors")}
                    save(ev/"final.json",row)
                    print(str(row)[:530],flush=True)
                else:
                    continue
                log.write(json.dumps(dict(row,when=time.time()),ensure_ascii=False)+"\n")
                log.flush()
            code=proc.wait()
        save(ev/"exit.json",dict(exit_code=code,finished=time.time()))
        return code


if __name__=="__main__":
    if "--legacy" not in sys.argv[1:]:
        from .review_native import main
        sys.exit(main())
    sys.argv.remove("--legacy")
    parser=argparse.ArgumentParser()
    parser.add_argument("schematic",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--seconds",type=int,default=1800)
    parser.add_argument("--checkpoint",type=int,default=0,help="Pin a strict partial route and branch from it")
    parser.add_argument("--engineering",action="store_true",help="Includes an extra tool-free Claude Code review with the same configured model on candidate boards")
    parser.add_argument("--minimal",action="store_true",help="Optional snapshot comparisons and probe replay without prescribed design steps")
    parser.add_argument("--no-guidance",action="store_true",help="Keep the original engineering context without electrical guidance")
    parser.add_argument("--scorecard",type=Path,help="Evaluator-owned goals JSON, frozen before engineering run")
    parser.add_argument("--compact",action="store_true",help="Prefer compact placement and two copper layers if feasible. No board-specific hints.")
    parser.add_argument("--tune-spec",type=Path,help="KiCad native local tuning only, sealed delivery and endpoint specification required")
    parser.add_argument("--post-review",action="store_true",help="Fork the same model’s sealed strict delivery for independent re-evaluation")
    parser.add_argument("--review-retry",action="store_true",help="Resume after a tool correction at a strict checkpoint")
    parser.add_argument("--objective",default="",help="Current user objectives, no design answers")
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--strict-continuation",type=Path,
                       help="Resume one failed, strict, same-model run without relaxing any rules.")
    modes.add_argument("--authorized-continuation",type=Path,
                        help="Only after explicit permission. Carry the model's own failed strict run into a fresh session.")
    opt=parser.parse_args()
    sys.exit(legacy_run(opt.out,opt.schematic.resolve(),opt.seconds,opt.authorized_continuation,
                 strict_continuation=opt.strict_continuation,checkpoint=opt.checkpoint,objective=opt.objective,review_retry=opt.review_retry,post_review=opt.post_review,tune_spec=opt.tune_spec,engineering=opt.engineering,compact=opt.compact,scorecard=opt.scorecard,guidance=not opt.no_guidance,minimal=opt.minimal))
