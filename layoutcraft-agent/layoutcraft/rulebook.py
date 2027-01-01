"""Shared project constraints for placement, copper search and independent postflight."""
import json
import sys
from pathlib import Path
from functools import lru_cache
from decimal import Decimal, ROUND_CEILING
from math import dist
from .project import MM, save, digest, sha, canonical
from .geometry import pads

ROOT=Path(__file__).resolve().parents[2]/"layoutcraft-rules"
if not (ROOT/"pcb_rules/catalog.py").is_file():
    raise ImportError("Keep layoutcraft-rules alongside layoutcraft-agent")
sys.path.insert(0,str(ROOT))
from pcb_rules import catalog as library
from pcb_rules.search import allowed_turn, heading, reject_step, limits
from pcb_rules.catalog import DIRECTIONS
from pcb_rules.board import collect as _flat_collect

def collect(src):
    """KiCad's temporary validation project must contain the full sheet closure."""
    import tempfile,shutil
    from pcb_rules import board as reader
    from .dependencies import sheets
    src=Path(src).resolve()
    sch=src.with_suffix(".kicad_sch")
    pages=sheets(sch) if sch.is_file() else {}
    if not pages:return _flat_collect(src)
    if src.suffix!=".kicad_pcb" or not src.is_file():raise ValueError("Expected PCB")
    files=[src,sch]+[sch.parent/name for name in pages]
    files+=[src.with_suffix(s) for s in (".kicad_pro",".kicad_dru")]
    files+=[src.parent/name for name in ("fp-lib-table","sym-lib-table")]
    files+=[f for f in src.parent.glob("*.pretty/*.kicad_mod") if not f.is_symlink()]
    hashes={f.relative_to(src.parent).as_posix():sha(f) for f in files if f.is_file()}
    with tempfile.TemporaryDirectory(prefix="layoutcraft-hierarchy-") as folder:
        temp=Path(folder)
        for name,h in hashes.items():
            to=temp/name
            to.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(src.parent/name,to)
            if sha(to)!=h:raise ValueError("Evidence changed during copy")
        pcb=temp/src.name
        if sheets(temp/sch.name)!=pages:raise ValueError("Incomplete rule snapshot")
        out=temp/"native.json"
        reader.call([reader.CLI,"pcb","drc","--all-track-errors","--format","json","--refill-zones",
                    "--save-board","--schematic-parity","-o",str(out),str(pcb)])
        data=json.loads(out.read_text())
        if not all(type(data.get(k))==list for k in ("violations","unconnected_items","schematic_parity")):
            raise ValueError("Unexpected hierarchical DRC report")
        b=json.loads(reader.call([reader.PY,"-B",str(Path(reader.__file__).with_name("extract.py")),str(pcb)]))
        if not b["parts"] or not b["pads"]:raise ValueError("Empty board")
        b.update(native=data,parity=True,hashes=hashes,original=hashes[src.name],
                 basis=reader.digest(hashes),refilled=sha(pcb),name=src.name)
    if any(sha(src.parent/f)!=h for f,h in hashes.items()):raise ValueError("Rule sources changed")
    return b
from pcb_rules.evaluate import evaluate
from pcb_rules.report import render
from pcb_rules.inspectors import Inspector
from pcb_rules.evaluate import decide
if library.ROOT.resolve()!=ROOT.resolve():
    raise ImportError("Unexpected rule package")
OFFSET=90*MM
FACES=("F.Cu","B.Cu")
GRID=200_000
VIA=700_000
DRILL=350_000

def ceil_nm(v):
    return int((Decimal(str(v))*MM).to_integral_value(rounding=ROUND_CEILING))

def profile_for(d,extra):
    library.compile_profile(extra)
    c=d["c"]
    if extra.get("layers",c["layers"])!=c["layers"]:
        raise ValueError("Rule profile and stack-up disagree")
    bindings=list(extra.get("bindings",[]))
    def add(rid,**kwargs):
        row=dict(id=rid,basis="LayoutCraft project contract",**kwargs)
        if row not in bindings:bindings.append(row)
    add("DFM-001",limit=min([c["width"],*c["widths"].values()])/MM)
    add("GEO-013",limit=c["clearance"]/MM)
    add("GEO-012",limit=c["edge"]/MM)
    add("PAD-007",limit=c["clearance"]/MM)
    add("PAD-001")
    for i,n in enumerate(c["planes"]):
        add("GND-001",net=n,layer=f"In{i+1}.Cu")
    for net,nodes in d["nets"].items():
        if net not in c["planes"] and len(nodes)>1:
            add("DFM-001",net=net,limit=c["widths"].get(net,c["width"])/MM)
    p={**extra,"name":extra.get("name","LayoutCraft · 工程与全板规则"),
       "layers":c["layers"],"bindings":bindings}
    return p

@lru_cache(maxsize=16)
def compiled(key):
    return library.compile_profile(json.loads(key))

def active(d):
    return compiled(canonical(d["rules"]["profile"]))

def attach(d,extra):
    profile=profile_for(d,extra)
    spec=library.solver_contract(profile)
    d["rules"]=dict(profile=profile,version=spec["version"],catalog=spec["source_hash"],
                    profile_hash=spec["profile_hash"],contract_hash=digest(spec))
    stack={"F.Cu","B.Cu",*(f"In{i+1}.Cu" for i in range(d["c"]["layers"]-2))}
    for r,b,l in active(d):
        if l=="UNRESOLVED": raise ValueError(r["id"]+" requires condition "+b["promote_when"])
        if l!="MUST":continue
        names=set(b.get("nets",[]))|{b[k] for k in ("net","return_net") if k in b}
        if names-set(d["nets"]):raise ValueError(r["id"]+" missing networks "+str(sorted(names-set(d["nets"]))))
        if set(b.get("refs",[]))-set(d["items"]):raise ValueError(r["id"]+" missing components")
        if (set(b.get("layers",[]))|set(b.get("span",[]))|({b["layer"]} if "layer" in b else set()))-stack:
            raise ValueError(r["id"]+" unknown layer")
        if r["metric"] in ("freeze_ref","freeze_net"):
            raise ValueError(r["id"]+" requires an ECO baseline. Design starts from a schematic.")
    d["policy"]={n:net_policy(d,n) for n in d["nets"]}
    from .mcu_rules import bind
    bind(d)
    return spec

def net_policy(d,net):
    c=d["c"]
    p=limits(d["rules"]["profile"],net)
    p["width"]=max(p["width"],c["widths"].get(net,c["width"]))
    p.update(max_vias=None,hole_gap=c["clearance"],via_allowed=True,pair_gaps={})
    stack={"F.Cu","B.Cu",*(f"In{i+1}.Cu" for i in range(c["layers"]-2))}
    for r,b,l in active(d):
        if l!="MUST" or b.get("net",net)!=net: continue
        key=r["metric"]
        if key=="vias":
            p["max_vias"]=min(b["limit"],p["max_vias"]) if p["max_vias"] is not None else b["limit"]
        if key=="hole_gap":p["hole_gap"]=max(p["hole_gap"],ceil_nm(b["limit"]))
        if key=="net_gap" and net in b["nets"]:
            other=next(n for n in b["nets"] if n!=net)
            p["pair_gaps"][other]=max(p["pair_gaps"].get(other,0),ceil_nm(b["limit"]))
        if key=="via_span" and not any(set(pair)==stack for pair in b["pairs"]):p["via_allowed"]=False
        diameter,drill=c.get("via_nm",[VIA,DRILL])
        dims={"via_size":diameter,"via_drill":drill,"via_ring":(diameter-drill)//2}
        if key in dims and dims[key]<ceil_nm(b["limit"]):p["via_allowed"]=False
    return p

# Geometry that can be evaluated before any copper exists. Absolute coordinates
# in user profiles always have the same meaning as in the saved KiCad file.
EARLY=set("distance_min distance_max pad_dist pad_net hull align order pitch orient board_size position rotation face locked".split())

def early(d,p):
    if "rules" not in d:return []
    rows=[row for row in active(d) if row[0]["metric"] in EARLY]
    if not rows:return []
    def offset(point):return [n+OFFSET for n in point[:2]]
    w,h=p["size"]
    parts=[dict(id=r,ref=r,at=offset(pos),angle=pos[2],layer="F.Cu",locked=r in d["c"]["fixed"],polygons=[])
           for r,pos in p["poses"].items()]
    pp=[dict(id=q["ref"]+"."+q["pin"],ref=q["ref"],pin=q["pin"],net=q["net"],shapes={},
             at=offset([q["x"],q["y"]])) for q in pads(d,p["poses"])]
    b=dict(tracks=[],vias=[],pads=pp,parts=parts,planes=[],layers=list(FACES),
           outline=[[[offset(point) for point in [(0,0),(w,0),(w,h),(0,h)]]]])
    ck=Inspector(b)
    return [decide(ck,*row,ROOT) for row in rows]

def blocks(row):
    return row["level"] in ("MUST","UNRESOLVED") and row["status"] in ("FAIL","PENDING")

def public_constraints(d):
    return [{"id":r["id"],"level":level,"metric":r["metric"],"operator":r["operator"],
             "unit":r["unit"],**{k:v for k,v in b.items() if k not in ("basis","evidence","id")}}
            for r,b,level in active(d) if b or r["metric"] in ("turn","direction","keepout","via_keepout")]

def signature(d):
    if "rules" not in d:return None
    keys=[d["rules"],d["policy"]]
    if d.get("mcu_rules"):keys.append(d["mcu_rules"])
    if d.get("protect"):keys.append(d["protect"])
    return digest(keys)

def postflight(pcb,d,out,domain,copper=None):
    # Old V2 designs are audited against today's baseline even when their ledger
    # predates the rulebook. Never infer a pass from a historic DELIVERED flag.
    if "rules" not in d:
        d=dict(d)
        attach(d,{})
    profile=d["rules"]["profile"]
    spec=library.solver_contract(profile)
    if digest(spec)!=d["rules"]["contract_hash"]:raise ValueError("Rule catalog or profile changed")
    aliases=d.get("net_aliases",{})
    if aliases:
        from copy import deepcopy
        profile=deepcopy(profile)
        for entry in profile["bindings"]:
            for key in ("net","return_net"):
                if key in entry:entry[key]=aliases.get(entry[key],entry[key])
            if "nets" in entry:entry["nets"]=[aliases.get(n,n) for n in entry["nets"]]
        spec=library.solver_contract(profile)
    board=collect(pcb)
    report=evaluate(board,profile,domain=Path(domain))
    if sha(pcb)!=report["source_sha256"]: raise ValueError("PCB changed during rule audit")
    out.mkdir(exist_ok=False)
    for name,obj in (("native",board["native"]),("report",report),("constraints",spec),("profile",profile)):
        save(out/(name+".json"),obj)
    render(out/"report.html",report,board)
    turns=next(row for row in report["checks"] if row["id"]=="GEO-002")
    issues=[]
    by_id=library.catalog()
    for row in report["checks"]:
        if row["status"] not in ("FAIL","PENDING"):continue
        key=row["id"]
        issues.append(dict(id=key,level=row["level"],status=row["status"],blocking=blocks(row),
                           reason=row.get("reason"),net=row["binding"].get("net"),
                           evidence=row["evidence"][:8],observed=row["observed"],limit=row["limit"],
                           hint=by_id[key]["solver_hint"]))
    extra={}
    if d.get("joint") and report["verdict"]=="PASS":
        from .objectives import measure
        extra["joint"]=measure(d["joint"],board,aliases)
        if d.get("power"):
            from .power_metrics import measure as power_measure
            pairs=(copper or {}).get("routing",{}).get("power",{}).get("pairs",[])
            extra["joint"]["power_copper"]=power_measure(d["power"],board,aliases,pairs,exclusive=bool(d.get("pdn_version")))
            if d.get("pdn_version"):
                from .pdn_metrics import measure as pdn_measure
                pd=pdn_measure(d,board,aliases)
                if pd:extra["joint"]["pdn"]=pd
                if d.get("electrical_version"):
                    from .electrical import measure as pin_measure
                    extra["joint"]["pin_evidence"]=pin_measure(d,board,aliases)
                    if d.get("integrity_version")==24:
                        from .integrity import annotate
                        annotate(d,board,extra["joint"])
    from .mcu_rules import audit
    mcu=audit(d,board)
    blocked=list(report["blocking_ids"])
    if mcu["status"]!="N/A":
        save(out/"mcu-rules.json",mcu)
        extra["mcu"]=mcu
        for rid in sorted({row["id"] for row in mcu["violations"]}):
            blocked.append(rid)
            evidence=[row for row in mcu["violations"] if row["id"]==rid]
            issues.append(dict(id=rid,level="MUST",status="FAIL",blocking=True,
                               evidence=evidence,observed=len(evidence),limit=0))
    return dict(**extra,verdict="FAIL" if mcu["violations"] else report["verdict"],blocking=blocked,issues=issues,
                turn_violations=turns["observed"],active=report["active_ids"],summary=report["summary"],
                profile_sha256=report["profile_sha256"],catalog_sha256=report["catalog_sha256"],
                report_hash=report["report_hash"],board_sha256=report["source_sha256"])

def copy_evidence(extra,src,dst):
    """Freeze just the in-directory rule evidence needed for a later standalone audit."""
    import shutil
    def copy(relative):
        if relative.is_absolute() or ".." in relative.parts:raise ValueError("Evidence outside profile directory")
        origin=(src/relative).resolve()
        if not origin.is_relative_to(src) or not origin.is_file():return None
        target=dst/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists():shutil.copyfile(origin,target)
        return target
    for b in extra.get("bindings",[]):
        if b.get("evidence"):
            idx=Path(b["evidence"])
            frozen=copy(idx)
            if frozen:copy(idx.parent/json.loads(frozen.read_text())["artifact"])
