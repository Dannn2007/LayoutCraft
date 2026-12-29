"""One versioned knowledge source shared by the inspector and candidate search clients."""
import hashlib
import math
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.1.0"
BASE = set("""direction turn zero duplicate collinear overlap keepout short open parity drc
branch arc dangling named via_joint pad_turn via_keepout via_dangling refs courtyard
court_missing outline native_edge native_clearance native_hole silk silk_overlap""".split())
LEVELS = {"M":"MUST", "S":"SHOULD", "P":"PREFERENCE"}
STAGES = {"R":"布线", "P":"布局", "O":"优化", "V":"验收"}
METRICS = json.loads((ROOT/"corpus/metrics.json").read_text())
SOURCES = json.loads((ROOT/"corpus/sources.json").read_text())
NATIVE = {"short":["shorting_items"],"dangling":["track_dangling"],"via_dangling":["via_dangling"],
          "native_edge":["copper_edge_clearance"],"native_clearance":["clearance"],
          "native_hole":["hole_clearance","hole_to_hole"],"silk":["silk_over_copper"],
          "silk_overlap":["silk_overlap"]}
UNITS = {}
for unit,metrics in {
    "mm":"segment_min length track_edge track_gap pad_gap via_drill via_size via_ring hole_gap position distance_min distance_max pad_dist via_near return_via width skew net_gap align pitch via_align court_gap",
    "mm²":"hull zone_area_min zone_area_max envelope",
    "ratio":"coverage stretch", "count":"bends branches vias via_min via_box_min via_diff orient width_types via_types",
    "turn/mm":"bend_density"}.items():
    for key in metrics.split(): UNITS[key]=unit
MINIMUM = set("segment_min track_edge track_gap pad_gap via_drill via_size via_ring hole_gap distance_min width net_gap court_gap coverage via_min via_box_min zone_area_min".split())
SPECIAL = set("vip layers pad_net via_span freeze_net freeze_ref rotation face locked window order inside board_size avoid plane pair_layer evidence".split())
DEFAULT = {"direction":{"step_deg":45,"tolerance_deg":0.2},"turn":{"min_deg":135,"tolerance_deg":0.2}}
def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def file_hash(file):
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()

TEST_METHODS={"baseline":"Baselines.test_each_baseline","bound":"Bindings.test_all_scoped_rules",
              "evidence":"Bindings.test_all_external_evidence"}
DIRECTIONS=((1,0),(1,1),(0,1),(-1,1),(-1,0),(-1,-1),(0,-1),(1,-1))
def catalog():
    result={}
    for line in (ROOT/"corpus/rules.txt").read_text().splitlines():
        if not line or line.startswith("#"): continue
        if line.startswith("["):
            section=line[1:-1]
            continue
        rid,level,stage,scope,metric,src,title,hint=line.split("|")
        if rid in result or src not in SOURCES or metric not in BASE|set(UNITS)|SPECIAL:
            raise ValueError("Invalid rule "+rid)
        kind="baseline" if metric in BASE else "evidence" if metric=="evidence" else "bound"
        result[rid]={"id":rid,"section":section,"level":LEVELS[level],"stage":STAGES[stage],
                     "scope":scope,"metric":metric,"source":src,"requirement":title,
                     "solver_hint":hint,"kind":kind,"unit":UNITS.get(metric),
                     "operator":("min" if metric in MINIMUM else "max") if metric in UNITS else "predicate",
                     "defaults":DEFAULT.get(metric,{}),"waivable":False,
                     "threshold_basis":src if kind=="baseline" else "explicit_binding",
                     "reviewed_by":None,"publication":"candidate"}
        item=result[rid]
        item["measurement"]=METRICS[metric]
        item["test_cases"]={"suite":"tests.test_library."+TEST_METHODS[kind],"parameter":rid,
                            "cases":["normal","injected"] if kind!="evidence" else ["pass","fail","stale","tampered"]}
        item["required_fields"]=sorted(required_fields(item)) if kind!="baseline" else []
        item["scope_note"]=SOURCES[src][2]
    return result

def required_fields(r):
    metric=r["metric"]
    need={}
    def add(group,keys):
        if metric in group.split(): need.update({k:True for k in keys.split()})
    add("position rotation face locked distance_min distance_max court_gap window avoid inside order envelope freeze_ref align pitch orient", "refs")
    add("coverage plane zone_area_max zone_area_min face","layer")
    add("coverage return_via","return_net")
    add("return_via","span")
    add("return_via coverage plane zone_area_max zone_area_min stretch layers pad_net freeze_net","net")
    add("pad_dist via_near hull pad_net stretch","pads")
    add("skew via_diff pair_layer net_gap","nets")
    add("order pitch via_align align","axis")
    add("via_box_min via_align window avoid","box")
    add("layers","layers")
    add("rotation","angles")
    add("board_size","size")
    add("position","at")
    add("via_span","pairs")
    if r["id"].startswith(("PWR-","GND-","BUCK-","SIG-","HSI-","DRV-","XTAL-","THM-")) and metric in ("length","width","vias","via_min","via_box_min","branches"):
        need["net"]=True
    if metric in UNITS: need["limit"]=True
    return set(need)

def validate_scope(r,b):
    need=required_fields(r)
    metric=r["metric"]
    if set(need)-set(b): raise ValueError("Missing fields "+str(set(need)-set(b))+" for "+r["id"])
    allowed=set(need)|{"id","basis","promote_when"}
    if metric in ("segment_min bends stretch layers pad_gap via_drill via_size via_ring vip via_span branches length "
                  "via_min via_box_min vias via_types width_types width via_align bend_density track_edge hole_gap").split():
        allowed.add("net")
    if metric=="evidence": allowed.update(["target","evidence"])
    if set(b)-allowed: raise ValueError("Inapplicable binding fields "+str(set(b)-allowed)+" for "+r["id"])
    for key in ("net","return_net","layer","target"):
        if key in b and (not isinstance(b[key],str) or not b[key].strip()): raise ValueError("Bad "+key)
    if "axis" in b and b["axis"] not in ("x","y"): raise ValueError("Axis must be x or y")
    for key in ("refs","nets","layers","pads","span"):
        if key in b and (not isinstance(b[key],list) or not b[key] or not all(isinstance(v,str) and v for v in b[key]) or len(set(b[key]))!=len(b[key])):
            raise ValueError("Invalid list "+key)
    for key,n in (("box",4),("size",2),("at",2),("angles",None)):
        if key in b and (not isinstance(b[key],list) or not b[key] or (n and len(b[key])!=n) or not all(type(v) in (int,float) and math.isfinite(v) for v in b[key])):
            raise ValueError("Invalid dimensions "+key)
    if "box" in b and any(b["box"][i]>=b["box"][i+2] for i in (0,1)):
        raise ValueError("Invalid rectangle")
    if "size" in b and min(b["size"])<=0: raise ValueError("Board size must be positive")
    if "angles" in b and any(v<0 or v>=360 for v in b["angles"]): raise ValueError("Angles outside [0,360)")
    if "nets" in b and len(b["nets"])!=2: raise ValueError("Expected a net pair")
    if "span" in b and len(b["span"])<2: raise ValueError("Need at least two reference layers")
    if "pads" in b:
        size=len(b["pads"])
        if (size<3 if metric=="hull" else size!=(1 if metric in ("via_near","pad_net") else 2)):
            raise ValueError("Wrong number of pads")
    if "refs" in b:
        size=len(b["refs"])
        if metric in ("distance_min","distance_max","court_gap"):
            if size!=2: raise ValueError("Need two components")
        elif metric in ("pitch","align","order","orient","envelope"):
            if size<(3 if metric=="pitch" else 2): raise ValueError("Too few components")
        elif size!=1: raise ValueError("Need one component")
    if metric=="via_span" and (not isinstance(b["pairs"],list) or not b["pairs"] or
                               not all(isinstance(g,list) and len(g)>1 and all(isinstance(v,str) and v.strip() for v in g)
                                       and len(set(g))==len(g) for g in b["pairs"])):
        raise ValueError("Explicit layer lists required")
    if metric in ("return_via","coverage") and b["net"]==b["return_net"]: raise ValueError("Return net must be distinct")

def compile_profile(raw):
    """Static conflict lint. Independently evaluate all bindings, never let a later rule overwrite another."""
    rules=catalog()
    if not isinstance(raw,dict) or set(raw)-{"name","bindings","layers","conditions","notes"}:
        raise ValueError("Unknown profile field")
    if "layers" in raw and (type(raw["layers"])!=int or not 1<=raw["layers"]<=64):
        raise ValueError("Expected copper layer count")
    active=[(r,{},r["level"]) for r in rules.values() if r["kind"]=="baseline"]
    cond=raw.get("conditions",{})
    if not isinstance(cond,dict) or not isinstance(raw.get("bindings",[]),list):
        raise ValueError("Invalid profile")
    if any(type(v)!=bool and v is not None for v in cond.values()): raise ValueError("Invalid condition")
    seen=set()
    for b in raw.get("bindings",[]):
        if not isinstance(b,dict) or set(b)-{"id","basis","limit","net","nets","refs","pads","axis","layer","layers","pairs","at","box","angles","size","return_net","span","promote_when","evidence","target"}:
            raise ValueError("Unknown binding field")
        fingerprint=digest(b)
        if fingerprint in seen: raise ValueError("Duplicate binding")
        seen.add(fingerprint)
        r=rules.get(b.get("id"))
        if not r or r["kind"]=="baseline" or not isinstance(b.get("basis"),str) or not b["basis"].strip():
            raise ValueError("Binding requires known scoped rule and nonempty basis")
        validate_scope(r,b)
        if r["metric"] in UNITS:
            v=b.get("limit")
            if type(v) not in (int,float) or not 0<=v<1e9 or (r["metric"]=="coverage" and v>1):
                raise ValueError("Missing or invalid limit for "+r['id'])
            if UNITS[r["metric"]]=="count" and type(v)!=int:
                raise ValueError("Counts must be integers")
        level=r["level"]
        if "promote_when" in b:
            key=b["promote_when"]
            if not isinstance(key,str) or not key: raise ValueError("Expected named condition")
            if level!="MUST":
                flag=cond.get(key)
                if type(flag)!=bool and flag is not None: raise ValueError("Condition must be Boolean")
                level="MUST" if flag is True else "UNRESOLVED" if flag is None else level
        active.append((r,b,level))
    allowed={}
    for i,(r,b,lvl) in enumerate(active):
        if lvl!="MUST": continue
        if r["metric"]=="layers":
            domain=allowed.setdefault(b["net"],set(b["layers"]))
            domain.intersection_update(b["layers"])
            if not domain: raise ValueError("Conflicting allowed layers for "+b["net"])
        for t,a,lev in active[:i]:
            if lev!="MUST": continue
            if {r["metric"],t["metric"]}=={"distance_min","distance_max"} and sorted(a["refs"])==sorted(b["refs"]):
                if (b["limit"]-a["limit"])*(1 if r["metric"]=="distance_min" else -1)>0:
                    raise ValueError("Incompatible distance interval")
    return active

def solver_contract(raw):
    active=compile_profile(raw)
    bindings=[{"rule":r["id"],"level":l,"metric":r["metric"],"parameters":b or r["defaults"],
               "operator":r["operator"],"unit":r["unit"],"hint":r["solver_hint"]} for r,b,l in active]
    return {"version":VERSION,"source_hash":digest(catalog()),"profile_hash":digest(raw),
            "search":{"directions":list(map(list,DIRECTIONS)),
                      "state":["x","y","layer","incoming_direction","net","net_class"],
                      "ordinary_turn_steps":[-1,0,1],"min_inner_deg":135,
                      "reject":["zero_length","reverse","corner_cut","copper_keepout"]},
            "constraints":bindings,"integration":"export_only"}
