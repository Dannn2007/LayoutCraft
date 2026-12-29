"""Bounded instruments. The planner names a registered instrument, never a process or a file."""
from pathlib import Path
from math import exp, log, sqrt, pi, isfinite
import json, shutil, tempfile
from .project import CLI, execute, sha, MM
from . import vendor_docs
from .views import spatial

def inputs(values,d):
    if type(values)!=dict or set(values)-{"dielectric_height_mm","relative_permittivity","sheet_mohm","loads_a"}:
        raise ValueError("Unknown engineering input")
    def valid(x):return type(x) in (int,float) and isfinite(x) and x>0
    if any(not valid(v) for k,v in values.items() if k!="loads_a"):raise ValueError("Invalid physical input")
    loads=values.get("loads_a",{})
    if type(loads)!=dict or any(k not in d["nets"] or not valid(v) for k,v in loads.items()):
        raise ValueError("Unknown load or missing positive current")
    return values

def impedance(width_mm,params):
    """Hammerstad-Jensen, zero-thickness single microstrip, Qucs technical note 11.5-6,15-18."""
    h,er=params.get("dielectric_height_mm"),params.get("relative_permittivity")
    if not h or not er:return dict(status="UNKNOWN",need=[k for k in ("dielectric_height_mm","relative_permittivity") if k not in params])
    u=width_mm/h
    if not 0.01<=u<=100 or not 1<=er<128:return dict(status="OUTSIDE_MODEL")
    a=1+log((u**4+(u/52)**2)/(u**4+.432))/49+log(1+(u/18.1)**3)/18.7
    b=.564*((er-.9)/(er+3))**.053
    eff=(er+1)/2+(er-1)/2*(1+10/u)**(-a*b)
    f=6+(2*pi-6)*exp(-(30.666/u)**.7528)
    z=376.730313668/(2*pi*sqrt(eff))*log(f/u+sqrt(1+(2/u)**2))
    return dict(status="ESTIMATE",ohms=round(z,3),width_mm=width_mm,relative_permittivity=er,
        dielectric_height_mm=h,model="single outer microstrip, zero thickness, uniform continuous plane, no coupling or mask",
        source="https://qucs.sourceforge.net/tech/node75.html")

def supply(rows,net,params):
    estimates=[]
    for r in rows:
        if r["net"]!=net:continue
        record=dict(r)
        current=params.get("loads_a",{}).get(net)
        if current and params.get("sheet_mohm") and r["squares"] is not None:
            record.update(drop_mv=round(r["squares"]*params["sheet_mohm"]*current,5),current_a=current,
                          sheet_mohm=params["sheet_mohm"])
        estimates.append(record)
    status="ESTIMATE" if estimates and all("drop_mv" in x for x in estimates) else "UNKNOWN"
    return dict(status=status,feeds=estimates,model="one source-sink scenario per row, full load on that path, ideal vias, no return loss",
                need=[] if status=="ESTIMATE" else ["resolved feed","sheet_mohm","loads_a"])

def manual(records,ref):
    part=next((q for q in records["parts"] if q["ref"]==ref),None)
    if part is None:return dict(status="NO_BINDING",ref=ref)
    if part["status"]!="BOUND":return dict(status=part["status"],ref=ref,mpn=part["mpn"])
    doc=vendor_docs.confirm(records["documents"][part["mpn"]]["document"],part["mpn"])
    return dict(status="BOUND",part=part,document=doc)

def drc(board,seconds,d):
    with tempfile.TemporaryDirectory(prefix="layoutcraft-chief-") as tmp:
        shutil.copyfile(board,Path(tmp)/board.name)
        for ext,h in {".kicad_sch":d["source_hash"],**d["context"]}.items():
            if ext not in (".kicad_sch",".kicad_pro",".kicad_dru"):raise ValueError("Unsupported project file")
            p=board.with_suffix(ext)
            copy=Path(tmp)/p.name
            shutil.copyfile(p,copy)
            if sha(copy)!=h:raise ValueError("Changed project context")
        output=Path(tmp)/"drc.json"
        execute([CLI,"pcb","drc","--all-track-errors","--schematic-parity","--format","json",
                  "-o",str(output),str(Path(tmp)/board.name)],timeout=min(seconds,60))
        result=json.loads(output.read_text())
        problems=result["violations"]
        return dict(status="MEASURED",board_sha256=sha(board),errors=sum(t.get("severity")!="warning" for t in problems),
            warnings=sum(t.get("severity")=="warning" for t in problems),opens=len(result["unconnected_items"]),
            differences=len(result["schematic_parity"]),examples=[t["type"] for t in problems[:8]])

def read_copper(tool,board,d,net,params):
    from .rulebook import collect
    from .pdn_metrics import measure
    b=collect(board)
    if b["original"]!=sha(board):raise ValueError("PCB changed during measurement")
    if tool=="contacts":
        from .contacts import audit
        from .contacts import identify
        if not list(identify(d)):return dict(status="NO_MATCH")
        contacts=audit(b,d)
        return dict(status="MEASURED",ports={r:{s:{k:v for k,v in t.items() if k!="sections"}
                   for s,t in e["readings"].items()} for r,e in contacts.items()})
    m=measure(d,b,d["net_aliases"])
    if not m:return dict(status="UNKNOWN",need="reference")
    if tool=="supply":return supply(m["feeds"],net,params)
    return dict(status="MEASURED",reference=m["reference"],unreached=m["unreached_returns"],
                signals=m["signals"],functional=m["functional"],critical=m.get("critical",{}),
                limits="Adjacent connected copper projection, not EMC or actual return current")

def catalog(stage,has_board):
    options={"manual":"ref","paths":"","fabrication":""}
    if stage!="plan":options.update(impedance="net",ascii="id net",preflight="id")
    if stage=="layout" or stage.startswith("revise-"):options.update(preview="id edit")
    if has_board:options.update(drc="",returns="",contacts="",supply="net")
    return options

def validate(batch,menu,d,ids):
    if not isinstance(batch,list) or not 1<=len(batch)<=4:raise ValueError("Request 1..4 tools")
    for q in batch:
        if not isinstance(q,dict) or q.get("tool") not in menu:raise ValueError("Unavailable instrument")
        keys=menu[q["tool"]].split()
        if set(q)!={"tool",*keys}:raise ValueError("Instrument input fields")
        if "id" in keys and q["id"] not in ids:raise ValueError("Unknown layout")
        if "ref" in keys and q["ref"] not in d["items"]:raise ValueError("Unknown component")
        if "net" in keys and q["net"] not in d["nets"]:raise ValueError("Unknown net")
        if "edit" in keys and not isinstance(q["edit"],dict):raise ValueError("Expected edit")
    return batch

def execute_read(q,controller,board):
    from .kernel import Kernel
    from time import monotonic
    a=controller.agent
    tool=q["tool"]
    net=q.get("net")
    if tool=="manual":return manual(a.manuals,q["ref"])
    if tool=="paths":return controller.analysis["paths"]
    if tool=="fabrication":
        rec=json.loads((a.path/"fabrication.json").read_text())
        return {k:rec[k] for k in ("max_layers","verdict","inputs","issues")}
    if tool=="impedance":
        if controller.schemes:
            return {k:impedance(v[0]["policy"][net]["width"]/MM,controller.params) for k,v in controller.schemes.items()}
        return impedance(a.d["policy"][net]["width"]/MM,controller.params)
    if tool in ("ascii","preflight","preview"):
        key=q["id"]
        if controller.schemes:d,plan,_,p=controller.schemes[key]
        else:d,plan,p=a.d,a.plan,a.pool[key]
        if tool=="ascii":return spatial(d,p,net=net,zoom=2)
        if tool=="preview":return controller.preview(p,q["edit"])
        r=Kernel(d,plan).pre_route(p,version=a.version+1)
        return {k:r[k] for k in ("verdict","metrics","violations","hard_errors","report_hash")}
    path,expected=board
    if sha(path)!=expected:raise ValueError("Stale board")
    left=a.deadline-monotonic()
    if left<5:raise TimeoutError()
    data=drc(path,left,a.d) if tool=="drc" else read_copper(tool,path,a.d,net,controller.params)
    if sha(path)!=expected:raise ValueError("Changed tool inputs")
    return dict(data,board_sha256=expected)

