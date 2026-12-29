"""Bounded, explainable stack choice from independently feasible trials."""
def choose(base,rows):
    options=sorted(rows,key=lambda r:(r["common_cost"],r["id"]))
    project=[r for r in options if r["proposal"]["stack"]=="project"]
    ref=[r for r in options if r["proposal"]["stack"]=="reference"]
    g=base["joint"]["groups"]
    sensitive=sorted(set(g["clock"]+g["diff"]))
    peak=min((r["estimated_load"] for r in project),default=None)
    relief=round(peak-min(r["estimated_load"] for r in ref),6) if ref and peak is not None else None
    dense=any(len(it["pins"])>=32 for it in base["items"].values())
    # Through-hole analog front ends can land on a reference plane without
    # adding fanout vias. Avoid a layer upgrade for a lone adjustment input.
    analog=sorted(set(g["analog"])-set(g["supply"]+g["logic"]))
    anchors=sum(1 for it in base["items"].values() for t in it["pads"]
                if t["plated"] and it["pins"].get(t["pin"]) in g["ground"])
    distributed=len(analog)>=2 and anchors>=12
    split_supply=False
    if distributed and base.get("electrical_version"):
        from .electrical import bipolar
        split_supply=any(bipolar(it,g["ground"]) for it in base["items"].values())
    need=bool(ref and (not project or (relief is not None and relief>0 and
                ((sensitive and (dense or peak>=.6)) or (distributed and (split_supply or relief>=.08)) or (peak>=.9 and relief>=.1)))))
    bank_risk=False
    if base.get("joint_search_version")==27 and ref and sensitive:
        from .banks import dense_qfp
        bank_risk=dense_qfp(base)
        need=need or bank_risk
    ranked=(ref+project) if need else (project+ref)
    reason=("无合规方案。" if not ranked else
            "密脚器件与敏感网络共用通道，优先以独立参考面释放外层。" if bank_risk else
            "敏感信号或通道拥塞且专用参考面降低了试排负载，选用四层。" if need and project else
            "只有专用参考面方案通过试排。" if need else
            "保留项目叠层，未发现足够的升层收益或无可行备选。")
    return ranked,dict(analog=analog,plated_returns=anchors,sensitive=sensitive,dense=dense,project_load=peak,load_reduction=relief,
                       reference_available=bool(ref),selected=ranked[0]["id"] if ranked else None,
                       reason=reason,method="return-risk-v1",calibrated=False)

from pathlib import Path
import json
from .project import bridge,digest,sha,nm

FIELDS={"drill":"min_through_hole_diameter","via":"min_via_diameter",
        "annulus":"min_via_annular_width","trace":"min_track_width","clearance":"min_clearance"}

def assess(items,inputs,profile,lib,project):
    """Use the strictest of KiCad, project and optional declared process minima."""
    if not isinstance(profile,dict) or set(profile)-({k+"_mm" for k in FIELDS}|{"max_layers"}):
        raise ValueError("Unsupported fabrication fields")
    cap=profile.get("max_layers",4)
    if type(cap)!=int or cap not in (2,4):raise ValueError("max_layers must be 2 or 4")
    required={}
    for key,setting in FIELDS.items():
        values=[lib['defaults'][key],nm(profile.get(key+"_mm",0)),nm(project.get(setting,0))]
        if min(values)<0:raise ValueError("Process minima must be nonnegative")
        required[key]=max(values)
    issues=[]
    def check(location,key,value,**detail):
        if value<required[key]:
            issues.append(dict(location=location,metric=key,observed=value,required=required[key],unit="nm",**detail))
    count=0
    for ref,fp in sorted(items.items()):
        for k,h in enumerate(lib["holes"][fp]):
            count+=1
            check(ref+"."+h["pin"],"drill",min(h["axes"]),footprint=fp,ordinal=k,**h)
    if inputs['layers']>cap:
        issues.append(dict(location="stack",metric="max_layers",observed=inputs['layers'],required=cap,unit="layers"))
    dia,drill=inputs["via_nm"]
    for k,v in [('drill',drill),('via',dia),('annulus',(dia-drill)//2)]:
        check("through_via",k,v)
    for k in ("trace","clearance"):check("routing",k,inputs[k])
    return dict(verdict="BLOCK" if issues else "PASS",issues=issues,holes_checked=count,profile=profile,
                inputs=inputs,required_nm=required,kicad_defaults_nm=lib['defaults'],max_layers=cap,
                project_mm={k:v for k,v in project.items() if k in FIELDS.values()},
                holes_hash=digest(lib['holes']),scope="Process minima only. Custom rules and local copper require postflight DRC.")

def library_hash(d,key):
    binding=next(x.get("land_binding",{}) for x in d["items"].values() if x["fp"]==key)
    lib,name=binding.get("land",key).split(":")
    pattern=Path(binding.get("root",d["libroot"]))/(lib+".pretty")/(name+".kicad_mod")
    if not pattern.is_file() and binding.get("source")=="external":
        pattern=Path(__file__).resolve().parent.parent/"examples/v30-libraries"/(lib+".pretty")/(name+".kicad_mod")
    return sha(pattern)

def inspect(d,sch,profile):
    c=d["c"]
    fine=bool(d.get("auto_fanout") and not c["critical"] and not c["widths"])
    items={r:i['fp'] for r,i in d['items'].items()}
    bindings={x["fp"]:x["land_binding"] for x in d["items"].values() if x.get("land_binding")}
    lib=bridge("fabrication",libroot=d["libroot"],footprints=sorted(set(items.values())),bindings=bindings)
    inputs=dict(layers=c["layers"],via_nm=[600000,300000] if fine else c.get("via_nm",[700000,350000]),
                trace=200000 if fine else min([c["width"],*c["widths"].values()]),
                clearance=200000 if fine else c["clearance"])
    pro=sch.with_suffix(".kicad_pro")
    project=json.loads(pro.read_text())["board"]["design_settings"].get("rules",{}) if pro.exists() else {}
    report=assess(items,inputs,profile,lib,project)
    report["libraries"]={key:library_hash(d,key) for key in lib["holes"]}
    return report

def filter_stacks(analysis,report):
    if report["max_layers"]<4:analysis["stacks"].pop("reference",None)

def audit(root,d,m):
    record=json.loads((root/"fabrication.json").read_text())
    if digest(record)!=m["fabrication_hash"] or digest(record)!=d["fabrication_hash"] or record["verdict"]!="PASS":
        raise ValueError("Unbound fabrication preflight")
    c=d["c"]
    if not (record["inputs"]["via_nm"]==c.get("via_nm",[700000,350000]) and record["inputs"]["trace"]==min([c["width"],*c["widths"].values()]) and record["inputs"]["clearance"]==c["clearance"]):
        raise ValueError("Fabrication inputs changed")
    if record["max_layers"]<d["c"]["layers"]:raise ValueError("Stack outside manufacturing capabilities")
    for key,h in record["libraries"].items():
        if library_hash(d,key)!=h:
            raise ValueError("Footprint changed since preflight")
    book=json.loads((root/"engineering.json").read_text())
    rows=[x for x in book["options"] if x["status"]=="feasible"]
    ranked,replay=choose(d,rows)
    selected=ranked[0]
    if d.get("chief_version")==21:
        selected=next((s for s in ranked if s["id"]==m["scheme"]["id"]),None)
        if (not selected or book["selected"]!=m["scheme"] or d["intent"]["choice"]!=m["scheme"] or
            d["intent"]["option"]!=selected["proposal"] or selected["proposal"]["stack"] not in book["analysis"]["stacks"]):
            raise ValueError("Unbound A scheme")
    if (book["comparison"]["stack_decision"]!=replay or m["scheme"]["id"]!=selected["id"]
            or selected["design"]["planes"]!=d["c"]["planes"] or selected["design"]["layers"]!=d["c"]["layers"]):
        raise ValueError("Stack decision changed")

def escapes(d):
    """Preserve paired lanes through labelled IO channels. Do not merge the nets."""
    from .circuits import function
    import re
    g=d["joint"]["groups"]
    lanes,control=[],set()
    for r,t in sorted(d["items"].items()):
        ns=t["pins"]
        if len(set(ns.values())&set(g["diff"]))<2:continue
        if t["fp"].startswith("Connector"):
            control.update(n for k,n in ns.items() if function(t,k) in ("CC1","CC2") and len(d["nets"][n])>1)
            continue
        if not re.search(r'ESD|TVS|USBLC',t["value"]+" "+t.get("description",""),re.I):continue
        for origin in g["diff"]:
            for k,n in ns.items():
                f=function(t,k)
                if n!=origin or not re.fullmatch("IO[0-9]+",f):continue
                others=[v for j,v in ns.items() if j!=k and function(t,j)==f and v not in g["diff"] and len(d["nets"][v])>1]
                if len(others)==1:lanes.append(dict(via_device=r,channel=f,outer=origin,inner=others[0]))
    order=list(dict.fromkeys([x["inner"] for x in lanes]+g["diff"]+g["clock"]+sorted(control)))
    return dict(channels=lanes,sequence=order)
