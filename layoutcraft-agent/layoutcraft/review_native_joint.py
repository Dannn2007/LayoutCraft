"""Native, opt-in routing branches. Only the existing candidate book may switch the draft."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from .project import digest, save, sha
from .review_native_project import PCB, read
from .review_native_intent import inspect_board, meaningful
from .review_native_options import geometry_key, tradeoffs, board_status

HELP = """
## 双层联合重布
局部冲突、供电或回流问题值得拆改时，主动在本轮 intent.json 的 checks.joint 给出策略，可用于有断点的实布稿和全通稿。可随时自己编辑 KiCad。无需联合重布时省略此项。
{"reference":"参考地网名","preserve":["必须保留原铜的网"],"feedback":[["器件.脚","器件.脚"]],"supply":[],"same_face":[]}
feedback 从 paths 的去程或返回段里选有基准、必须守住直流铜阻的同网端点，至少一对在参考地。可选 monitor 同格式，参与终验。preserve 非空，不能锁住整个参考地。supply 全网至少 0.26 mm，same_face 仅正面无孔。不要为使用工具编造条件。按实际电气功能自行决定，保护另一模块和同一器件的其他引脚。不能据直流电阻推断动态性能。仅支持指定双层工艺与直线段。
有断点先联合构造，需允许重建未保护的铜。全通则从现有铜直接起步。收到 anchors 后按实际几何设计局部方案。still_open 表示本轮构造未通，可按 construction 和 regions 在原稿上直接补断点。仍需比较整板，若冲突来自摆位可直接重新布局。
本轮优先执行 joint，能继承 repair.protected 和 repair.top_only，其他旧补线参数不兼容时将保留原稿。要恢复原增量补线或单独调长，下一轮移除 joint。不可为适配求解器降低制造或电气要求。
"""

PROPOSE = """只读，查 $PCB_CONTEXT 下的 anchors 文件及同名 .kicad_pcb。它是本次局部求解的实际起点，可能与工作稿不同。先看整板和原理图，按 paths 的工况、去回和受扰端，主动提出有意义的替代走法；可分别让不同功能优先，最多两套。只回复 JSON
{"token":"所给 token","alternatives":[{"path":"功能关系名","idea":"解决什么冲突，改动哪些网络、可能伤及谁","remove":["t3"],"vias":[],"links":[["t3.a","t3.b"]]}]}
不要照抄示例。points 内 pN 是单个焊盘，tN.a 和 tN.b 是线端，vN 是原孔。remove 只填允许拆的 tN/vN，原锚点仍可引用。可选 guides 每项 [锚点,偏移x毫米,偏移y毫米,层名] 生成同网引导点 g0、g1 等。vias 每项 [锚点,偏移x毫米,偏移y毫米] 生成同网过孔 x0、x1 等。links 每项 [起点,终点] 交由内核自动寻路，可加第3项 F.Cu 或 B.Cu 限制该段同面，null 允许换层，第4项可选线宽毫米。默认沿用线端较宽值，纯焊盘间按工艺下限及 supply 取值，核对实际电流。用同网多段串接引导点，兼顾拆开的所有支路。坐标表单位 nm。若无合理局部方案可交空数组继续普通联合求解。"""


def policy(config, evidence):
    """Only derive numerical gates from explicitly protected, traceable electrical legs."""
    cfg = config["joint"]
    if not isinstance(cfg,dict) or set(cfg)-{"reference","preserve","same_face","supply","feedback","monitor"}:
        raise ValueError("Invalid joint policy")
    old = config.get("repair",{})
    if not isinstance(old,dict) or set(old)-{"protected","top_only"}:
        raise ValueError("Cannot carry other incremental-only constraints into joint routing")
    p = dict(supply=[],same_face=[],monitor=[]) | cfg
    for k,prior in (("preserve","protected"),("same_face","top_only"),("supply",None)):
        for names in (p.get(k),old.get(prior,[])):
            if not isinstance(names,list) or not all(isinstance(n,str) and n for n in names):
                raise ValueError("Expected net list for "+k)
        p[k]=sorted(set(p[k]+old.get(prior,[])))
    if not isinstance(p.get("reference"),str) or not p["preserve"] or p["reference"] in p["preserve"]:
        raise ValueError("Expected a routable reference and frozen nets")
    # A different branch of a shared rail may be open. The field solver checks
    # connectivity of these specific terminals before accepting a baseline.
    known = {tuple(sorted(t["pins"])):t["net"] for v in evidence["paths"].values()
             for t in v["forward"]+v["returns"] if t.get("net")
             and t.get("gap") in (None,"OPEN_NET","NO_COPPER_MEASUREMENT")}
    for k in ("feedback","monitor"):
        if not isinstance(p.get(k),list) or any(not isinstance(pair,list) or len(pair)!=2
                or tuple(sorted(pair)) not in known for pair in p[k]):
            raise ValueError("Missing or unverified electrical pair in "+k)
    if not any(known[tuple(sorted(pair))]==p["reference"] for pair in p["feedback"]):
        raise ValueError("Need reference endpoints from paths")
    return p


def worker(root, action, deadline):
    """Bound the entire subprocess tree, including native grid search, KiCad and MILP."""
    seconds = min(600,deadline-time.time()-8)
    if seconds<1:return dict(status="NO_BUDGET")
    cmd=[sys.executable,"-m","layoutcraft.unified.resistive.eco.agent",str(root.resolve()),action]
    with (root/(action+".log")).open("x") as log:
        with subprocess.Popen(cmd,cwd=Path(__file__).resolve().parents[1],stdout=log,
                              stderr=subprocess.STDOUT,start_new_session=True,
                              env=dict(os.environ,OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")) as child:
            try:
                code=child.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                try:os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                return dict(status="TIMEOUT")
    if code:return dict(status="UNVERIFIED",exit=code,log=action+".log")
    return read(root/(action+".json"))


def prepare(w,row,intent,evidence,config):
    if len(row["layers"])!=2:return dict(status="UNSUPPORTED_STACK")
    if not row["tracks"]:return dict(status="NO_FIRST_PASS")
    if row.get("locks") or not row.get("parity_checked") or row.get("parity"):
        return dict(status="CHECK_PARENT")
    folder=w.out/"versions"/row["version"]
    pro=folder/"input.kicad_pro"
    if not pro.is_file():return dict(status="MISSING_PROCESS")
    active=w.work/pro.name
    if active.is_symlink() or not active.is_file() or sha(active)!=sha(pro):
        return dict(status="STALE_PROCESS")
    if (folder/"input.kicad_dru").exists() or (w.work/"input.kicad_dru").exists():
        return dict(status="UNSUPPORTED_CUSTOM_RULES")
    if any("/" in k for k in w.info["facts"].get("sheets",{})):
        return dict(status="UNSUPPORTED_SHEET_DIRECTORY")
    if sha(folder/PCB)!=row["hash"]:raise ValueError("STALE_PARENT")
    if read(pro)["board"]["design_settings"].get("drc_exclusions"):
        return dict(status="UNSUPPORTED_EXCLUSIONS")
    req=dict(parent=row["hash"],intent=intent["hash"],process=sha(pro),open=row["open"],
             policy=policy(config,evidence),seed=20277069)
    root=folder/("joint-%03d"%len(w.info.get("checks",[])))
    root.mkdir()
    save(root/"request.json",req)
    result=worker(root,"prepare",w.deadline)
    result.update(folder=root.name,parent=row["hash"],process=req["process"])
    if result["status"]=="READY":
        import shutil
        binding=read(root/"witness.json")
        name=row["version"]+"-"+root.name
        if digest(binding)!=result["token"] or binding["request"]!=digest(req):
            raise ValueError("STALE_CONSTRUCTION")
        shutil.copyfile(root/"anchors.json",w.shared/(name+".json"))
        pcb=w.shared/(name+".kicad_pcb")
        shutil.copyfile(root/binding["directory"]/PCB,pcb)
        if sha(pcb)!=binding["board"]:raise ValueError("CHANGED_WITNESS")
        result.update(anchors=name+".json",board_file=pcb.name)
    return result


def side_effects(parent, row, evidence):
    """Placement is frozen, so look for changed copper and pins outside declared legs."""
    old,new=parent["copper_by_net"],row["copper_by_net"]
    changed={n for n in old.keys()|new.keys() if old.get(n)!=new.get(n)}
    legs=[leg for p in evidence["paths"].values() for leg in p["forward"]+p["returns"]]
    traced={pin for leg in legs for pin in leg["pins"]}
    outside={pin for pin,contacts in row["pin_contacts"].items() if pin not in traced
             and any(t["net"] in changed for t in contacts)}
    return dict(changed_nets=sorted(changed),untraced_pins=sorted(outside),
                untraced_nets=sorted(changed-{leg.get("net") for leg in legs}))


def finish(loop,parent,job,answer):
    from .review_native_tools import attempt, checkpoint
    w=loop.w
    folder=w.out/"versions"/parent["version"]
    root=folder/job["folder"]
    req=read(root/"request.json")
    if (req["parent"]!=parent["hash"] or sha(folder/PCB)!=parent["hash"]
            or req["intent"]!=loop.intent["hash"] or sha(folder/"input.kicad_pro")!=req["process"]):
        raise ValueError("STALE_PARENT")
    if len(answer)>65536:raise ValueError("Oversized local plans")
    reply=json.loads(answer.strip().removeprefix("```json").removesuffix("```").strip())
    if reply["token"]!=job["token"]:raise ValueError("STALE_WITNESS")
    plans=reply["alternatives"]
    if (not isinstance(plans,list) or len(plans)>2 or any(not isinstance(v,dict) or
            v.get("path") not in loop.intent["paths"] or not meaningful(v.get("idea")) for v in plans)):
        raise ValueError("Identify a protected path and local hypothesis")
    save(root/"plans.json",reply)
    result=worker(root,"finish",w.deadline)
    result.update(parent=parent["version"],hash=parent["hash"],intent=req["intent"],proposals=plans,
                  policy=req["policy"],process=req["process"])
    if result["status"]!="REVIEW":return result
    # Import only independently checked branches. Never write a tool proposal into work/.
    for item in result["history"]:
        if not item.get("accepted"):continue
        try:
            pcb=(root/item.pop("pcb")).resolve(strict=True)
            if not pcb.is_relative_to(root.resolve()) or sha(pcb)!=item["board"]:
                raise ValueError("STALE_ROUTE")
            if time.time()+5>=w.deadline:raise ValueError("NO_BUDGET")
            version=w.route_copy(pcb,item["board"],folder)
            row,evidence=inspect_board(w.out,version,loop.intent,parent)
            if (row["hash"]!=item["board"] or row["open"] or not row["parity_checked"] or
                    row["errors"]>parent["errors"] or row["warnings"]>parent["warnings"] or
                    row.get("locks") or row["parity"] or row["poses"]!=parent["poses"] or
                    row["layers"]!=parent["layers"] or row["pads"]!=parent["pads"]):
                raise ValueError("ROUTE_READBACK_FAILED")
            if any(geometry_key(old)==geometry_key(row) for old in [parent,*loop.candidates.values()]):
                item.update(duplicate=True)
                continue
            row["joint_process"]=req["process"]
            checks=attempt(checkpoint,w,row,loop.intent,evidence,"joint",False)
            item.update(version=version,native=board_status(row),checks=checks.get("report", "UNVERIFIED"),
                        effects=tradeoffs(loop.intent,row,evidence,parent),impact=side_effects(parent,row,evidence))
            loop.measured[version]=checks
            loop.candidates[version]=row
        except Exception as exc:
            item.update(accepted=False,readback_error=str(exc)[:160])
    return result
