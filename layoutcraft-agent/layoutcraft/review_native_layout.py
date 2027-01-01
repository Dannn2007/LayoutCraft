"""Unrouted evidence and placement constraints for the shared candidate lifecycle."""
from collections import Counter
import json
import subprocess
import shutil

from .project import digest, save, sha
from .review_native_project import PCB, read
from .review_native_options import Candidates, ELECTRICAL, COMPARE, TRIAL, relative_change, impact
from .review_native_peer import views
from .review_native_intent import meaningful

SCOPE = """本次只比较未布线的器件布局。禁止布线、试布、铺铜、仿真、下载或启动布线工具。历史笔记中的后续步骤均不执行。
只使用本项目文件、配套库、本机 KiCad 与本地脚本。原理图、板框、接口锁定、器件、封装、装配属性、焊盘、网表和工艺不变。"""
REQUEST = """从已恢复的 input.kicad_pcb 出发，先看原理图、两面整板及真实引脚，自己判断模块职责、核心器件与跨模块取舍。
原稿已归档。请用不同的工程假设，实际做出另一套核心布局。核心器件之间的相对位置、朝向或面及其相关器件组织应有实质变化，不能只微调边角件或整体平移。设计完全由你决定，不必先证明会更好。
直接在工作目录编辑 input.kicad_pcb，保留原封装实例。独立复查机械、网表和新增冲突。在 design.md 简记假设和影响。暂不选版。
本轮结束时单独一行 @layout {"core":["核心位号","另一核心位号"],"idea":"实际改变的关系及工程假设"}，用真实位号。下一轮会给你两份同口径证据。"""
CHOOSE = """现在只读。按同一标准先看 $PCB_CONTEXT 中各标签的整板两面及板文件，再核对焊盘和 placement.json。回看工况和反例，说明两稿各自的优势与代价。先选一个基稿，程序负责恢复。可在同一票加 try 借鉴另一稿的局部，focus 只填拟重排的位号，下一轮才动板。不试做则用 transfer 说明哪些优势不可移植或不值得改。
最后单独一行 @pick {"choice":"X或Y","X":"依据","Y":"依据","why":"整板取舍","risk":"反例或未知","try":{"focus":["位号"],"alternative":"借鉴什么、在何工况影响谁和代价"}}"""
FINAL = """现在只读，平等比较 X、Y、Z 全部板文件、各层及 placement.json。结合预测，核对哪些局部实际保住、哪些功能退化或仍未知。可选任一稿，不再返工。最后单独一行
@pick {"choice":"X或Y或Z","X":"依据","Y":"依据","Z":"依据","why":"整板取舍","risk":"反例或未知"}"""


def evidence(board, path):
    """Use identity, not counts, to separate inherited native findings from new ones."""
    from pcb_rules import board as pcb
    # KiCad knows placement transforms, assembly attributes and unfilled zones.
    details = json.loads(pcb.call([pcb.PY, "-B", "-c", """
import pcbnew as k, json, sys, math
b=k.LoadBoard(sys.argv[1])
def pads(f):
    a=math.radians(f.GetOrientationDegrees())
    c,s=math.cos(a),math.sin(a)
    for p in f.Pads():
        v=p.GetPosition()-f.GetPosition()
        yield [p.GetNumber(),p.GetNetname(),int(p.GetShape()),p.GetSize().x,p.GetSize().y,
               p.GetDrillSize().x,p.GetDrillSize().y,round((c*v.x-s*v.y)/1000),
               round((s*v.x+c*v.y)*(-1 if f.IsFlipped() else 1)/1000)]
if b.GetAreaCount() or b.GetTracks() or any(k.IsCopperLayer(g.GetLayer()) for g in b.GetDrawings()):
    print("null")
else:
    print(json.dumps([b.GetDesignSettings().GetBoardThickness(),sorted(
        [f.GetReference(),f.GetAttributes(),sorted(pads(f))] for f in b.GetFootprints())]))
""", str(path)]))
    native = board["native"]
    issues = [i for i in native["violations"] if i["severity"] == "error"] + native["schematic_parity"]
    parts = sorted((p["ref"], p["fp"], p["value"], p["locked"]) for p in board["parts"])
    objects = {p["id"]:[p["ref"], p.get("pin")] for p in board["parts"] + board["pads"]}
    return dict(identity=digest([parts, details]), extra_copper=details is None,
                locked=sorted(p["ref"] for p in board["parts"] if p["locked"]),
                issues=sorted(digest([i["type"], i["description"],
                                      sorted(str(objects.get(x["uuid"],x["uuid"])) for x in i["items"])])
                              for i in issues))


def check(row):
    if not row.get("parity_checked") or not row.get("poses") or row.get("locks") or not row.get("layout"):
        raise ValueError("LOCK_OR_READBACK_GAP")
    if row["tracks"] or row["vias"] or row["planes"] or row["copper_by_net"] or row["layout"]["extra_copper"]:
        raise ValueError("COPPER_PRESENT")


def compare_layout(a, b, core, fixed, *, local=False):
    check(a)
    check(b)
    if (any(a[k] != b[k] for k in ("pads", "outline", "layers"))
            or a["layout"]["identity"] != b["layout"]["identity"]
            or any(a["poses"][r] != b["poses"][r] for r in a["layout"]["locked"])):
        raise ValueError("BOARD_IDENTITY_CHANGED")
    if Counter(b["layout"]["issues"]) - Counter(a["layout"]["issues"]):
        raise ValueError("NEW_DRC_OR_PARITY_ISSUE")
    if not isinstance(core, list) or not core or not all(isinstance(k, str) and k in a["poses"] for k in core):
        raise ValueError("INVALID_CORE")
    moved = sorted(r for r, p in a["poses"].items() if p != b["poses"][r])
    if set(moved).intersection(fixed):
        raise ValueError("FIXED_MOVED")
    free = set(moved).difference(fixed, a["layout"]["locked"])
    if local:
        if not free.intersection(core) or not relative_change(a, b, a["poses"]):
            raise ValueError("NO_LOCAL_CHANGE")
        return moved
    # A lower bound against incidental motion. Engineering significance is still reviewed.
    if len(free) < 2 or not (free & set(core)) or not relative_change(a, b, core):
        raise ValueError("NO_CORE_REARRANGEMENT")
    return moved


def record(answer, marker):
    for line in reversed(answer.splitlines()):
        if line.strip().startswith(marker + " "):
            obj = json.loads(line.strip()[len(marker):])
            if isinstance(obj, dict):
                digest(obj)
                return obj
    raise ValueError("MISSING_" + marker[1:].upper())


class LayoutComparison:
    def __init__(self, watcher):
        self.w = watcher
        self.info = watcher.info
        self.report = self.info["layout_comparison"] = dict(state="PENDING", attempts=[])
        self.phase = "layout"
        self.retried = False
        self.base = None
        self.book = Candidates(watcher)

    def stop(self, reason):
        self.report.update(state="UNVERIFIED", reason=reason)
        self.phase = "closed"

    def snapshot(self):
        w = self.w
        w.sample()
        h = sha(w.work / PCB)
        w.pool.submit(lambda: None).result()
        for v, value in reversed(self.info["versions"].copy().items()):
            if value != h:
                continue
            folder = w.out / "versions" / v
            row = read(folder / "measured.json")
            if row.get("filename") == PCB and row.get("version") == v and row["hash"] == h == sha(folder / PCB):
                check(row)
                return row
        raise ValueError("NO_VERIFIED_CAPTURE")

    def begin(self):
        self.base = self.snapshot()
        if self.base["hash"] != self.info["restored"]:
            raise ValueError("RESTORE_MISMATCH")
        self.report["base"] = self.base["version"]
        self.book.rows[self.base["version"]] = self.base
        facts = self.info["facts"]
        return "\n".join((SCOPE, ELECTRICAL, facts["objective"], "机械约束 mm、角度、层 " +
            json.dumps(facts.get("mechanical", {}), ensure_ascii=False), REQUEST,
            "原理图索引、归档和读回结果位于 $PCB_CONTEXT。可用 python3 \"$PCB_REVIEW\" 读取工作稿。"))

    def present(self, trial, plan=None):
        w = self.w
        self.book.rows[trial["version"]] = trial
        self.expected = trial["hash"]
        if plan:
            self.pair = dict(zip("XY", sorted((self.base, trial), key=lambda r:r["hash"])))
            self.report.update(idea=plan["idea"], core=plan["core"],
                pair={k:dict(version=r["version"], hash=r["hash"]) for k,r in self.pair.items()})
            save(w.out / "layout-pair.json", self.report)
        else:
            self.pair["Z"] = trial
            self.report["fusion"] = dict(version=trial["version"], hash=trial["hash"])
        for tag, row in self.pair.items():
            if not plan and tag != "Z":continue
            folder = w.out / "versions" / row["version"]
            shutil.copyfile(folder / PCB, w.shared / (tag + ".kicad_pcb"))
            save(w.shared / (tag + ".json"), {k:row.get(k, []) for k in
                 ("version","hash","poses","contacts","pin_contacts","layers","errors","parity","warnings","open","locks","native_examples")})
            try:
                images = views(folder, row["layers"])
            except (OSError, subprocess.SubprocessError):
                images = {}
            if not images:self.report.setdefault("missing_views", []).append(tag)
            for name, image in images.items():
                (w.shared / (tag + "-" + name)).write_bytes(image)
        save(w.shared / "placement.json", dict(X_to_Y=impact(self.pair["X"], self.pair["Y"]),
             trial=self.book.history, assumption=self.report["idea"], missing_views=self.report.get("missing_views", [])))
        self.phase = "layout_choice"
        self.retried = False
        self.prompt = SCOPE + "\n" + ELECTRICAL + "\n" + (COMPARE+"\n"+CHOOSE if plan else FINAL)
        return self.prompt

    def choose(self, vote):
        key = vote.get("choice")
        if key not in tuple(self.pair) or not all(isinstance(vote.get(k), str) and vote[k].strip()
                                                  for k in (*self.pair,"why","risk")):
            raise ValueError("INCOMPLETE_CHOICE")
        row = self.pair[key]
        if "Z" in self.pair:
            if "try" in vote:raise ValueError("FUSION_ALREADY_TRIED")
        else:
            advisory = self.book.fresh(self.pair["X"], self.pair["Y"])
            if advisory:
                self.report["first_vote"] = vote
                return self.prompt + "\n保留了你的首判。重新核对以下只读意见，按版本与哈希匹配，复审原话中的字母参照 reviewer_labels，意见可反驳，未核实不算通过。\n" + json.dumps(advisory, ensure_ascii=False)
            if "try" in vote:
                other = self.pair["Y" if key=="X" else "X"]
                trial = vote["try"]
                if (not isinstance(trial, dict) or not meaningful(trial.get("alternative")) or not isinstance(trial.get("focus"), list)
                        or not trial["focus"] or not all(isinstance(r,str) and r in row["poses"] for r in trial["focus"])):
                    raise ValueError("INVALID_LOCAL_PROPOSAL")
                sources = dict.fromkeys(trial["focus"], other["version"])
                self.base = self.book.begin(row["version"], self.expected, sources,
                                            trial["alternative"], trial["focus"])
                self.report["provisional"] = vote
                self.phase = "fusion"
                return SCOPE+"\n"+TRIAL+"\n"+ELECTRICAL+"\n基稿 "+key+" 已恢复，参照另一稿。完成后简述实际得失，下一轮才选稿。"
            if not meaningful(vote.get("transfer")):
                raise ValueError("EXPLAIN_TRANSFER_OR_TRY")
        self.finish(vote)

    def finish(self, vote):
        row = self.pair[vote["choice"]]
        self.book.select(row["version"], self.expected, vote["why"])
        if self.snapshot()["hash"] != row["hash"]:
            raise ValueError("RESTORE_MISMATCH")
        self.report.update(state="LAYOUT_SELECTED", choice=vote, chosen_hash=row["hash"])
        self.phase = "closed"

    def next(self, answer):
        fixed = self.info["facts"].get("mechanical", {}).get("fixed", {})
        if self.phase == "fusion":
            event = self.book.history[-1]
            try:
                trial = self.snapshot()
                self.book.observe(self.base, trial)
                if event["seen_before"]:raise ValueError("REPEATED_LAYOUT")
                compare_layout(self.base, trial, event["focus"], fixed, local=True)
                event["actual"] = answer[:2000]
                donor = self.book.rows[next(iter(event["sources"].values()))]
                event["donor_comparison"] = {r:dict(source=donor["poses"][r],base=self.base["poses"][r],
                    actual=trial["poses"][r]) for r in event["focus"]}
            except ValueError as exc:
                event["rejected"] = str(exc)[:150]
                self.expected = sha(self.w.work / PCB)
                return self.finish(self.report["provisional"])
            return self.present(trial)
        if self.phase == "layout_choice":
            try:self.book.verify(self.expected)
            except (ValueError, OSError) as exc:return self.stop(str(exc)[:150])
        try:
            if self.phase == "layout":
                plan = record(answer, "@layout")
                if not isinstance(plan.get("idea"), str) or not plan["idea"].strip():
                    raise ValueError("NO_LAYOUT_RATIONALE")
                trial = self.snapshot()
                self.report["moved"] = compare_layout(self.base, trial, plan.get("core"), fixed)
                return self.present(trial, plan)
            return self.choose(record(answer, "@pick"))
        except ValueError as exc:
            reason = str(exc)[:150]
            self.report["attempts"].append(reason)
            if self.retried or reason in ("CANDIDATE_CHANGED","RESTORE_MISMATCH","CHANGED_DURING_CHOICE"):
                return self.stop(reason)
            self.retried = True
            prompt = SCOPE+"\n"+REQUEST if self.phase=="layout" else self.prompt
            return "上轮无法核实 "+reason+"。查阅当前读回，补正一次。\n"+prompt
