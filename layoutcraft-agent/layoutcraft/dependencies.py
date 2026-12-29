"""Schematic-only dependency closure and opt-in, hash-pinned land pattern catalog."""
from pathlib import Path
import json,re,shutil
from .project import sha,save
PROP=re.compile(r'\(\s*property\s+"Sheet\s*file"\s+"([^"]*)"',re.I)
def sheets(root):
    root=Path(root).resolve()
    result={}
    def walk(p,stack):
        if p in stack or len(stack)>24:raise ValueError("Cyclic or too deep schematic")
        if p!=root:
            name=p.relative_to(root.parent).as_posix()
            if name in result:return
            if len(result)>=256:raise ValueError("Too many schematic dependencies")
            result[name]=sha(p)
        text=p.read_text(encoding="utf8")
        refs=PROP.findall(text)
        if len(refs)!=len(re.findall(r'\(\s*sheet(?=\s|\))',text,re.I)):
            raise ValueError("Unresolved schematic hierarchy")
        for ref in refs:
            if (not ref.endswith(".kicad_sch") or Path(ref).is_absolute() or
                any(x in ref for x in ("\\","$",":","\n")) or ".." in Path(ref).parts):
                raise ValueError("Unsupported sheet path "+ref)
            child=(p.parent/ref)
            if not child.is_file() or child.resolve()!=child:
                raise ValueError("Missing or indirect schematic sheet "+ref)
            walk(child,stack+[p])
    walk(root,[])
    return result

def stage(src,target,design):
    paths=design.get("sheets",{})
    if not paths:return
    if sheets(src)!=paths:raise ValueError("Schematic dependencies changed")
    for name in paths:
        dest=target.parent/name
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src.parent/name,dest)
    if sheets(target)!=paths:raise ValueError("Sheet copy changed")

def aliases(xml,nets):
    from xml.etree import ElementTree as ET
    from .project import single_sheet_aliases
    names=sorted({s.get("name") for s in ET.parse(xml).findall("./design/sheet") if s.get("name")},key=len,reverse=True)
    result=single_sheet_aliases(nets)
    for net in list(result):
        prefix=next((n for n in names if net.startswith(n) and n!="/"),None)
        if prefix:
            actual=prefix+net[len(prefix):].replace("/","{slash}")
            if actual==net:result.pop(net)
            else:result[net]=actual
    if len({result.get(k,k) for k in nets})!=len(nets):raise ValueError("Ambiguous hierarchical net")
    return result

def resolve(items,libroot,manifest):
    """Never fuzzy-match missing packages, infer missing pins or load PCB files."""
    if not manifest:return {}
    f=Path(manifest).resolve()
    catalog=json.loads(f.read_text())
    resolved={}
    for ref,it in items.items():
        rule=catalog.get(it["fp"])
        if not rule:continue
        if rule.get("value") and it["value"] not in rule["value"]:raise ValueError("Part mismatch "+ref)
        if any(it["functions"].get(pin)!=fn for pin,fn in rule.get("functions",{}).items()):
            raise ValueError("Pin function mismatch "+ref)
        if set(it["pins"])!=set(map(str,range(1,rule["pins"]+1))):raise ValueError("Pin coverage "+ref)
        lib,name=rule["land"].split(":")
        if not all(re.fullmatch(r'[\w+][\w.()+-]*',s) for s in (lib,name)):raise ValueError("Bad land ID")
        root=f.parent if rule["source"]=="external" else Path(libroot)
        pattern=root/(lib+".pretty")/(name+".kicad_mod")
        if not pattern.is_file() or pattern.resolve()!=pattern or sha(pattern)!=rule["sha256"]:
            raise ValueError("Unpinned library geometry "+ref)
        if rule.get("rename") and (rule["rename"]!={"SH":"5"} or it["functions"].get("5")!="Shield_5"):
            raise ValueError("Unapproved pad renumbering")
        it["land_binding"]=dict(rule,root=str(root))
        resolved[ref]=dict(rule,requested=it["fp"])
    return resolved

