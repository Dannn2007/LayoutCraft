"""Temporary, job-scoped permissions. Never modify the strict source or its verifier."""
from copy import deepcopy
from . import mcu_rules, rulebook
from .project import nm


def apply_request(design, request, authorized):
    if not request:
        return design
    if not authorized:
        raise PermissionError("No authorization for this run")
    if set(request)-{"body_inset_mm","clock_vias_per_net","reason"}:
        raise ValueError("Unsupported conditional parameters")
    if not isinstance(request.get("reason"),str) or not request["reason"].strip():
        raise ValueError("Document reason and trade-off")
    inset=nm(request.get("body_inset_mm",0))
    vias=request.get("clock_vias_per_net",0)
    if inset<0 or type(vias)!=int or vias<0 or not (inset or vias):
        raise ValueError("Use nonnegative, explicit bounds")
    d=deepcopy(design)
    rules=d.get("mcu_rules",{})
    for ref,b in list(rules.get("bodies",{}).items()):
        x,y,u,v=b["box"]
        if 2*inset>=min(u-x,v-y):
            del rules["bodies"][ref]
        else:
            b["box"]=[x+inset,y+inset,u-inset,v-inset]
    if vias:
        for group in rules.get("pairs",[]):
            for n in group["nets"]:
                p=rulebook.net_policy(d,n)
                p["max_vias"]=min(vias,p["max_vias"]) if p["max_vias"] is not None else vias
                d["policy"][n]=p
    return d


def classify(strict, request, authorized):
    """Require strict DRC, parity, mechanical, fabrication and all non-requested checks."""
    if strict["status"]=="PASS":
        return "PASS"
    if not request or not authorized or any(strict[k] for k in ("drc_errors","unconnected","parity")):
        return "FAIL"
    rules=strict["rules"]
    result=rules.get("mcu",{})
    issues=result.get("violations",[])
    ids={r["id"] for r in issues}
    if (not issues or not rules.get("joint") or set(rules["blocking"])!=ids or
        set(strict["failures"])!={"rulebook_FAIL",*["rule:"+rid for rid in ids]}):
        return "FAIL"
    for row in issues:
        if row.get("reason"):
            return "FAIL"
        if row["id"]==mcu_rules.BODY:
            amount=nm(request.get("body_inset_mm",0))
            if amount<=0:
                return "FAIL"
            x,y,u,v=result["bodies"][row["ref"]]["box_nm"]
            if 2*amount<min(u-x,v-y):
                i,j=row["at_nm"]
                dx,dy=max(x+amount-i,0,i-u+amount),max(y+amount-j,0,j-v+amount)
                if 4*(dx*dx+dy*dy)<=row["diameter_nm"]**2:
                    return "FAIL"
        elif row["id"]==mcu_rules.CLOCK:
            limit=request.get("clock_vias_per_net",0)
            if (limit<=0 or not row["tracks_on"] or row["planes_on"]
                or not set(row["tracks_on"])<={"F.Cu","B.Cu"} or len(row["vias_nm"])>limit):
                return "FAIL"
        else:
            return "FAIL"
    return "CONDITIONAL"

