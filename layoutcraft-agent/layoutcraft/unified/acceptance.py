"""Post-refill decision. A blocked or incomplete result always stays a review candidate."""
import json
from pathlib import Path


def load(p):
    return Path(p).read_text(encoding="utf-8")


def read(p):
    return json.loads(load(p))


def write(p,obj):
    Path(p).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


def judge(row, phase, baseline, protected, lost):
    failures = [k for k in ("added_errors","added_warnings","lost_pairs","body_vias","top_only_breaks") if row[k]]
    if not row["same_fixed"]:
        failures.append("fixed_geometry")
    if lost:
        failures.append("lost_after_repair")
    ratios=[]
    for net in protected:
        if net in row["missing"]:
            failures.append("disconnected_"+net)
        for key in ("R020","R025"):
            value=phase[net[-1]][key]
            if not value or not baseline[net[-1]][key]:
                failures.append("missing_sheet_solution")
            else:
                ratios.append(value/baseline[net[-1]][key])
    # Minimize total disconnections before comparing electrical estimates.
    score=[-row["connected"],row["opens"],max(ratios,default=1e9),row["vias"],row["length_mm"]]
    return score, failures


def lost_pairs(before,after):
    return sum(len(set(connected)-set(after[n][p]))
               for n,pads in before.items() for p,connected in pads.items())//2


def complete(status):
    return (status["multi"]>0 and status["connected"]==status["multi"] and
            not status["missing"] and status["opens"]==0)
