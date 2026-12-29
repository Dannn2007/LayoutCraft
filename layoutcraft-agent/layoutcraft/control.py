"""Deterministic control for --adaptive, same candidates and budget, no model calls."""
from .models import StopRun

def choose(stage,frame):
    if stage=="plan":return dict(frame["seed"],options=frame["example_options"])
    if stage=="choose_scheme":
        choices=frame["routers"]
        k=frame["recommended"]
        if frame.get("challenge"):
            from .challenge import choose_scheme
            k=choose_scheme(frame["options"],choices,frame["challenge"]) or k
        return dict(id=k if k in choices else next(iter(choices)),router="native",
                    reason="使用通过工程预检的推荐机电方案与内核布线器。")
    base=frame["baseline"]
    options=frame.get("offers",[])
    if not options:
        if frame["incumbent"]:return dict(op="finish",reason="可行布局已经试完。")
        raise StopRun("STOPPED","没有新布局通过预检。")
    moves=frame.get("joint_moves",{})
    probes={r["id"]:r for r in frame.get("local_routes",[])}
    def rank(t):
        k=t["id"]
        j=moves.get(k,{})
        m=t["metrics"]
        s=probes.get(k,{})
        repair=j.get("kind")=="relieve" and j["parent"]==(frame["last"] or {}).get("id")
        tested=s.get("status")=="ROUTED"
        load=m["load"]
        grade=m["score"]+60*load+.4*s.get("mm",0)+2*s.get("vias",0)
        if "fabrication" in t:
            fab=t["fabrication"]
            grade+=.003*fab["layer_area_mm2"]
            if not base:
                bank=fab["fan_clearance_mm"]>0
                return (not tested,s.get("status")=="BLOCKED",not bank,
                        m["all_crossings"] if bank else load,grade,k)
        if base:
            return (not repair,s.get("status")=="BLOCKED",not tested,grade,k)
        return (not tested,s.get("status")=="BLOCKED",load,grade,k)
    local=[q for q in options if moves.get(q["id"],{}).get("kind")=="compose"]
    chosen=min(local or options,key=rank)
    msg=dict(op="try",id=chosen["id"],priority=[],why="优先使用失败反馈或局部试布通过的低代价候选。")
    if not base:return msg
    key="failure" if base["failure"] else "wire_mm"
    if frame.get("challenge") and not base["failure"]:
        key=next((s for s in ("missing_loops","functional_gap_mm","wire_mm") if base.get(s,0)>0),key)
    if local:
        move=moves[chosen["id"]]
        key="wire_mm"
        msg["why"]="以实际合格布局为起点，优先检查局部引线或供电端点和整板代价。"
    if not base["failure"] and base[key]<=0:return dict(op="finish",reason="线长目标已到下界。")
    probes=((frame.get("workpiece") or {}).get("engineering") or {}).get("probes",[])
    route=[q for q in probes if q.get("shadow_coverage_delta_pp",0)>=0][:3] if local and move.get("mode")=="trim" else []
    if route:
        msg["priority"]=[q["net"] for q in route]
        msg["why"]="优先复算独立试布中省孔最多、其次节线最多的普通双端网络。"
    saving=sum(q["mm_saving"] for q in route)
    pred=[dict(key=key,direction="down",delta=-min(saving or 1,base[key]))]
    for extra in (("projected_wire_mm",) if base["failure"] else ("wire_mm","vias","functional_gap_mm")):
        if extra==key:continue
        if extra in base:
            change=-sum(q["via_saving"] for q in route) if extra=="vias" else 0
            pred.append(dict(key=extra,direction="down" if change<0 else "flat",delta=change))
    msg["diagnosis"]=dict(evidence=key,mechanism="escape" if base["failure"] else "return" if key=="functional_gap_mm" else "loop" if key=="missing_loops" else "crossing",
        cause="根据局部试布和投影拥塞尝试降低绕行或恢复连通，复查整板成本。",predictions=pred)
    return msg
