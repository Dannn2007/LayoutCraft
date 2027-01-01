"""Optional memory and factual comparisons. No proposed geometry, thresholds or selector."""
from . import review_choices, review_intent, review_spice
from .project import save

BASE = ("schematic","research","place","route","resume","inspect_layout","path_lengths",
        "evidence","simulators","simulate","history","deliver")
TOOLS = BASE + ("move_group","rearrange","compare","plane_access")
PROMPT = """作业号是不可覆盖的快照。可用 base、move_group、rearrange、resume 分支或回退。history 列合格版本。compare(first,second) 展示实际变化，并按你最近一次有效的端口探针复测。操作顺序、测量内容和最终取舍由你决定。"""

def enable(w):
    if any(w.manifest.get(k) for k in ("phase6","engineering","tuning","simulation_policy")):
        raise ValueError("Choose a separate fresh minimal session")
    w.manifest.update(minimal=1,contact_feedback=1)
    save(w.root/"run.json",w.manifest)

def last_probes(w):
    probes=None
    for event in review_intent.events(w):
        row=event["record"]
        if (event["action"]=="simulate_result" and row.get("status")=="COMPUTED"
                and row.get("evidence") and row.get("probes")):
            probes=row["probes"]
    return probes

def compare(w,first,second):
    diff=w.compare(first,second)
    diff["port_check"]={"status":"NOT_REQUESTED"}
    probes=last_probes(w)
    if probes and first!=second and diff["states"]==["PASS","PASS"]:
        try:
            sim=review_spice.run(w,second,probes,first)
            diff["port_check"]=dict(review_choices.port_change(sim),probes=probes,
                evidence=sim.get("evidence"),previous=sim.get("previous_evidence"),
                direction="second minus first",hardware="UNVERIFIED")
        except (ValueError,OSError,RuntimeError) as exc:
            diff["port_check"]=dict(status="UNVERIFIED",error=type(exc).__name__)
    return diff

def changes(w,r):
    pool=review_choices.inventory(w)
    ids=pool["eligible"]
    summary={"eligible":ids,"families":pool["families"]}
    if ids and ids[0]!=r["job"]:
        d=w.compare(ids[0],r["job"])
        summary.update(first=ids[0],moved=sorted(d["actual_centers"]),
                       copper_changed=d.get("changed_track_or_via_nets"),
                       scope="Copper object edits, not proof of performance. compare for details.")
    return summary
