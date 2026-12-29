"""Read-only schematic import, explicit mechanical/electrical contract."""
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
import hashlib, json, os, shutil, subprocess, xml.etree.ElementTree as ET
from math import isfinite

KC = Path("/Applications/KiCad/KiCad.app/Contents")
CLI = os.getenv("KICAD_CLI") or shutil.which("kicad-cli") or str(KC/"MacOS/kicad-cli")
KPY = os.getenv("KICAD_PYTHON", str(KC/"Frameworks/Python.framework/Versions/Current/bin/python3"))
LIB = os.getenv("KICAD_FOOTPRINT_DIR",str(KC/"SharedSupport/footprints"))
MM = 1000000

def nm(v):
    if type(v) not in (int,float) or not isfinite(v) or abs(v)>1500:
        raise ValueError(f"Invalid millimeter value {v}")
    return int((Decimal(str(v))*MM).to_integral_value(rounding=ROUND_HALF_UP))

def canonical(v):
    return json.dumps(v,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':'))

def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()

def sha(file):
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()

def save(file, value):
    path=Path(file)
    tmp=path.with_name(path.name+".new")
    with tmp.open("x",encoding="utf8") as f:
        json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)

def execute(cmd, payload=None,timeout=60):
    result=subprocess.run(cmd,capture_output=True,text=True,timeout=timeout,input=payload)
    if result.returncode:
        msg="\n".join(s for s in result.stderr.splitlines() if not s.startswith("Fontconfig"))
        raise RuntimeError(f"{cmd[0]} failed ({result.returncode}) {msg[-900:]} {result.stdout[-200:]}")
    return result.stdout.strip()

def bridge(op, **kw):
    return json.loads(execute([KPY, str(Path(__file__).with_name("kicad_bridge.py"))],
                              canonical(dict(op=op,**kw))))

def load_netlist(xml):
    root=ET.parse(xml).getroot()
    items,nets={},{}
    for el in root.findall("./components/comp"):
        ref=el.get("ref")
        fp=el.findtext("footprint")
        if any(p.get("name")=="exclude_from_board" for p in el.findall("property")):
            continue
        if ref in items or not ref or '?' in ref or not fp or ':' not in fp:
            raise ValueError(f"{ref} needs a unique reference and resolved footprint")
        stamp=el.findtext('tstamps','').split()
        sheet=el.find("sheetpath")
        prefix=sheet.get("tstamps","/") if sheet is not None else "/"
        items[ref]=dict(fp=fp,value=el.findtext("value",""),pins={},functions={},description=el.findtext("description",""),
                        excluded_bom=any(q.get("name")=="exclude_from_bom" for q in el.findall("property")),
                        path=prefix.rstrip("/")+"/"+(stamp[0] if stamp else ""))
        if any(q.get("name")=="dnp" for q in el.findall("property")):items[ref]["dnp"]=True
        extra_fields={v.get("name"):v.text or "" for v in el.findall("./fields/field") if v.get("name")
                      and v.get("name").lower() not in ("reference","footprint","datasheet","value","description")}
        if extra_fields:items[ref]["symbol_fields"]=extra_fields
        fields={(v.get("name") or "").lower():v.text or "" for v in el.findall("./fields/field")}
        fields.update({(v.get("name") or "").lower():v.get("value","") for v in el.findall("property")})
        for key,names in (("mpn",("mpn","manufacturer part number","manufacturer_part_number","mfr part #")),
                          ("manufacturer",("manufacturer","mfr","maker")),("datasheet",("datasheet",))):
            value=next((fields[s] for s in names if fields.get(s)),el.findtext(key,""))
            if value and value.strip() not in ("","~"):items[ref][key]=value.strip()
    for el in root.findall("./nets/net"):
        name=el.get("name")
        if not name or name in nets:
            raise ValueError("Missing or repeated net name")
        nodes=[]
        for n in el.findall("node"):
            ref,pin=n.get("ref"),n.get("pin")
            if ref not in items:
                continue
            if not pin or pin in items[ref]["pins"]:
                raise ValueError(f"Invalid pin assignment {ref}.{pin}")
            items[ref]["pins"][pin]=name
            items[ref]["functions"][pin]=n.get("pinfunction","")
            nodes.append([ref,pin])
        if nodes:
            nets[name]=sorted(nodes)
    if not items or not any(len(n)>1 for n in nets.values()):
        raise ValueError("Empty board or no connected nets")
    return items,nets

DEFAULT_WEIGHTS={"area_mm2":0.04,"wire_mm":1,"peak_load":15,"affinity_mm":0.6,"loop_mm2":0.15,"detour_excess":3}
def contract(raw,items,nets):
    extra=set(raw)-{"size_mm","fixed","keepouts_mm","clearance_mm","edge_mm","gap_mm",
                    "width_mm","net_widths_mm","weights","near","blocks","edge_side","roles",
                    "layers","plane_nets","loops","plane_thermal","hard_limits","max_distance_mm","objectives","max_size_mm","critical_nets"}
    if extra:
        raise ValueError(f"Unsupported constraints {sorted(extra)}")
    def size(v):
        w,h=map(nm,v)
        if min(w,h)<5*MM or max(w,h)>300*MM:
            raise ValueError("Board size outside supported range 5..300 mm")
        return [w,h]
    fixed={}
    for ref,(x,y,a) in raw.get("fixed",{}).items():
        if a not in (0,90,180,270):
            raise ValueError("Unsupported fixed angle")
        fixed[ref]=[nm(x),nm(y),a]
    keepouts=[]
    for rect in raw.get("keepouts_mm",[]):
        x,y,u,v=map(nm,rect)
        if not (0<=x<u and 0<=y<v):
            raise ValueError("Invalid keepout")
        keepouts.append([x,y,u,v])
    weights=DEFAULT_WEIGHTS|raw.get("weights",{})
    if set(weights)!=set(DEFAULT_WEIGHTS) or any(type(v) not in (int,float) or not isfinite(v) or v<0 for v in weights.values()):
        raise ValueError("Unknown or invalid objective weights")
    widths={n:nm(w) for n,w in raw.get("net_widths_mm",{}).items()}
    c=dict(size=size(raw["size_mm"]) if "size_mm" in raw else None,
           max_size=size(raw.get("max_size_mm",[150,150])),fixed=fixed,keepouts=keepouts,
           clearance=nm(raw.get("clearance_mm",0.25)),gap=nm(raw.get("gap_mm",0.55)),
           edge=nm(raw.get("edge_mm",1.0)),width=nm(raw.get("width_mm",0.25)),widths=widths,
           sides=raw.get("edge_side",{}),blocks=raw.get("blocks",{}),roles=raw.get("roles",{}),
           weights=weights,near=raw.get("near",[]),critical=raw.get("critical_nets",[]),
           limits=[[r,s,nm(d)] for r,s,d in raw.get("max_distance_mm",[])],
           objectives=raw.get("objectives","compact, short critical connections, low congestion"))
    c.update(layers=raw.get("layers",2),planes=raw.get("plane_nets",[]),loops=raw.get("loops",{}),
             thermal=raw.get("plane_thermal",{}),hard_limits=raw.get("hard_limits",{}))
    if c["layers"] not in (2,4) or not isinstance(c["planes"],list) or len(c["planes"])>c["layers"]-2:
        raise ValueError("Use up to two inner planes on a four-layer stack")
    if set(c["planes"])-set(nets) or len(c["planes"])!=len(set(c["planes"])):
        raise ValueError("Invalid plane assignment")
    if not isinstance(c["loops"],dict) or not isinstance(c["thermal"],dict) or not isinstance(c["hard_limits"],dict):
        raise ValueError("Expected named loops and limits")
    terminals={r+"."+pin for r,i in items.items() for pin in i["pins"]}
    for group in c["loops"].values():
        if not isinstance(group,list) or len(group)<3 or set(group)-terminals: raise ValueError("Loop requires existing ref.pin terminals")
    for name,m in c["thermal"].items():
        if name not in c["planes"] or type(m)!=int or m<0: raise ValueError("Invalid plane via minimum")
    for k,v in c["hard_limits"].items():
        if k not in {"PLACE-CRIT-LEN","PLACE-DETOUR","PLACE-CONGEST","PLACE-LOOP-AREA"} or type(v) not in (int,float) or not isfinite(v) or v<=0:
            raise ValueError("Invalid explicit threshold")
        if (k=="PLACE-LOOP-AREA" and not c["loops"]) or (k=="PLACE-CRIT-LEN" and not c["critical"]):
            raise ValueError("Missing loop members or critical net list")
    if min(c['clearance'],c['width'],*widths.values())<200000 or c["edge"]<500000 or c["gap"]<0:
        raise ValueError("Minimum supported width/clearance 0.2 mm, edge 0.5 mm")
    if set(c["sides"].values())-{"left","right","top","bottom"}:
        raise ValueError("Unknown edge")
    group=[r for members in c["blocks"].values() for r in members]
    refs=set(group)|set(fixed)|set(c["roles"])|set(c["sides"])
    for r,s in c["near"]:
        refs.update((r,s))
    for r,s,d in c["limits"]:
        refs.update((r,s))
        if d<=0: raise ValueError("Invalid max distance")
    if len(group)!=len(set(group)) or refs-set(items) or (set(widths)|set(c["critical"]))-set(nets):
        raise ValueError(f"Invalid contract references {refs-set(items)} or nets or overlapping groups")
    return c

def single_sheet_aliases(nets):
    """The CLI XML decodes literal slashes. Preserve the root marker on local nets."""
    def encode(n):
        root="/" if n.startswith("/") else ""
        return root+n[len(root):].replace("/","{slash}")
    aliases={n:encode(n) for n in nets if encode(n)!=n}
    if len({aliases.get(n,n) for n in nets})!=len(nets):
        raise ValueError("Ambiguous KiCad net escape")
    return aliases

def import_design(sch,raw,run,library_map=None):
    from . import dependencies
    if sch.suffix!=".kicad_sch" or not sch.is_file():
        raise ValueError("Supply a readable .kicad_sch")
    pages=dependencies.sheets(sch)
    xml=run/"netlist.xml"
    execute([CLI,"sch","export","netlist","--format","kicadxml","-o",str(xml),str(sch)])
    items,nets=load_netlist(xml)
    c=contract(raw,items,nets)
    libroot=str(Path(LIB).expanduser().resolve())
    bindings=dependencies.resolve(items,libroot,library_map)
    if bindings or pages:save(run/"dependencies.json",dict(sheets=pages,lands=bindings,physical="UNVERIFIED"))
    shapes=bridge("describe",items=items,libroot=libroot)
    for ref,info in items.items():
        shape=shapes[info['fp']]
        info.update(shape)
        if ref in bindings and {p["pin"] for p in info["pads"] if p["pin"]}!=set(info["pins"]):
            raise ValueError("Unmatched library pin "+ref)
        missing=set(info["pins"])-{p["pin"] for p in info["pads"]}
        if missing: raise ValueError(f"{ref} missing pads {missing}")
    aliases=dependencies.aliases(xml,nets) if pages else single_sheet_aliases(nets)
    extra={"sheets":pages} if pages else {}
    if bindings:extra["library_exceptions"]=bindings
    return dict(items=items,nets=nets,c=c,libroot=libroot,source_hash=sha(sch),net_aliases=aliases,**extra)
