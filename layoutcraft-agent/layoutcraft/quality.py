"""Electrical eligibility before the first incumbent, plus portable, non-binding evidence."""
from math import isfinite
from .project import digest

def limits(x):
    allowed={"min_functional_coverage_pct","max_contact_skew_mm","max_feed_squares",
             "max_loop_mm","max_vias","max_layer_area_mm2"}
    if not isinstance(x,dict) or set(x)-allowed:raise ValueError("Unknown quality limit")
    for k,v in x.items():
        if type(v) not in (int,float) or not isfinite(v) or v<0 or (k.endswith("_pct") and v>100) or (
                k=="max_vias" and type(v)!=int):
            raise ValueError("Invalid quality limit "+k)
    return x

def measured(x):
    return type(x) in (int,float) and isfinite(x) and x>=0

def review(m,policy):
    """No calibrated numerical minimum is assumed. No path is different from zero coverage."""
    limits(policy)
    pd=m.get("pdn") or {}
    errors=[]
    def need(ok,label):
        if not ok:errors.append(label)
    need(pd.get("reference"),"reference:missing")
    need(pd.get("unreached_returns")==0,"return:unreached")
    for t in ("signals","functional"):
        x=pd.get(t,{})
        length=x.get("length_mm")
        need(measured(length),t+":missing")
        if length:
            coverage=x.get("covered_pct")
            need(measured(coverage) and 0<coverage<=100,t+":no_reference")
            need(measured(x.get("gap_mm")),t+":missing_gap")
    integrity=m.get("integrity",{})
    need(integrity.get("contact_errors")==[],"contacts:unknown")
    need("unresolved" in integrity and "loops" in integrity,"loops:unknown")
    errors.extend("loop:"+k for k in integrity.get("unresolved",[]))
    loops=[]
    for x in integrity.get("loops",[]):
        need(all(measured(x.get(k)) for k in ("forward_mm","return_mm","projected_mm")),"loop:"+x["pin"])
        if measured(x.get("projected_mm")):loops.append(x["projected_mm"])
    feeds=pd.get("feeds",[])
    for r in feeds:
        need(measured(r.get("squares")),"feed:"+r["port"]+"/"+r["sink"])
    orient=m.get("pin_evidence",{}).get("orientations",{})
    skew=[]
    for port,sides in orient.items():
        need(set(sides)=={"A","B"},port+":orientation")
        for side,r in sides.items():
            need(r.get("unreached_returns")==0 and measured(r.get("skew_mm")) and
                 measured(r.get("gap_mm")),port+":"+side+":unknown")
            if measured(r.get("skew_mm")):skew.append(r["skew_mm"])
    cov=pd.get("functional",{}).get("covered_pct")
    observed=dict(min_functional_coverage_pct=cov,max_contact_skew_mm=max(skew,default=None),
            max_loop_mm=max(loops,default=None),max_feed_squares=pd.get("worst_squares"),
            max_vias=m.get("total",{}).get("vias"),max_layer_area_mm2=m.get("production",{}).get("layer_area_mm2"))
    for k,v in policy.items():
        z=observed[k]
        need(measured(z) and (z>=v if k.startswith("min_") else z<=v),"contract:"+k)
    return dict(eligible=not errors,blocks=sorted(set(errors)),observed=observed,
                coverage_bound=bool(pd.get("functional",{}).get("length_mm")),
                policy=policy,physical="UNVERIFIED")

def features(d):
    from .banks import dense_qfp
    g=d["joint"]["groups"]
    return sorted(k for k,on in dict(dense=dense_qfp(d),clock=g["clock"],diff=g["diff"],
        analog=g["analog"],sense=g["sense"],supply=g["supply"],multi_rail=len(g["supply"])>=3,
        bypass=d["power"]["loops"]).items() if on)

def screen(old,new):
    """True incumbent protection. No amount of averaging may buy off a lost rail."""
    from .integrity import challenge,priority
    from .protection import compare
    reasons=list(new["eligibility"]["blocks"])
    if reasons:return False,reasons
    if old is None:return True,[]
    a,b=old["metrics"],new["metrics"]
    reasons=sorted(set(challenge(a,b)+compare(a,b)))
    if not reasons and priority(b)>=priority(a):reasons=["no_strict_gain"]
    return not reasons,reasons

def index(entries):
    """Only bounded enums and aggregate measurements may cross board boundaries."""
    if not isinstance(entries,list) or len(entries)>2048:raise ValueError("Invalid experience library")
    allowed={"dense","clock","diff","analog","sense","supply","multi_rail","bypass"}
    for r in entries:
        if not isinstance(r,dict) or set(r)!={"source","features","layers","intervention","outcome","direction","physical","proof"}:
            raise ValueError("Invalid experience entry")
        if any(type(r[k])!=str or len(r[k])!=64 or any(c not in "abcdef0123456789" for c in r[k])
               for k in ("source","proof")):raise ValueError("Invalid experience identity")
        if (not isinstance(r["features"],list) or not all(type(z)==str for z in r["features"]) or
            r["features"]!=sorted(set(r["features"])) or set(r["features"])-allowed or
            type(r["layers"])!=int or r["layers"] not in (2,4) or r["physical"]!="UNVERIFIED" or
            r["intervention"] not in ("control","stack","outline","placement","recovery") or
            r["outcome"] not in ("accepted","veto","unrouted","ineligible") or
            type(r["direction"])!=dict or set(r["direction"])-{"wire_mm","vias","functional_gap_mm","missing_loops","failure"} or
            any(v not in ("up","down","flat","unknown") for v in r["direction"].values())):
            raise ValueError("Unbounded experience data")
    return entries

def retrieve(entries,source,traits):
    matches=[]
    for r in index(entries):
        if r["source"]==source:continue
        common=set(traits)&set(r["features"])
        if not common:continue
        score=len(common)/len(set(traits)|set(r["features"]))
        if score>=.5:matches.append((-score,r["proof"],r))
    return [x[-1] for x in sorted(matches,key=lambda x:x[:2])[:3]]

def lesson(source,features,phase):
    trial=phase["trial"]
    changes={}
    base=phase["context"].get("baseline") or {}
    for k in ("failure","wire_mm","vias","functional_gap_mm","missing_loops"):
        after=trial["observed"].get(k)
        if k in base and after is not None:
            changes[k]="up" if after>base[k] else "down" if after<base[k] else "flat"
    result=("unrouted" if trial["observed"]["failure"] else "ineligible" if not trial["eligibility"]["eligible"]
            else "accepted" if trial["promoted"] else "veto")
    return dict(source=source,features=features,layers=trial["layers"],intervention=trial["intervention"],
                outcome=result,direction=changes,physical="UNVERIFIED",proof=digest(trial))

