"""Decision support from the current verified board only. No placement or trace input from the model."""
from collections import Counter
from copy import deepcopy
from time import monotonic
import shapely as sh
from shapely import LineString, Polygon
from . import compose, incremental, power, router
from .project import digest, MM
from .router import Index, NoRoute

PROMPT="""
Use workpiece.engineering.faults to identify a measured return gap and its smallest functional
module. Compare the nets covered with the module preview's critical and interrupted nets.
A trim may ALSO name 1..3 nets from engineering.probes as priority, in execution order.
These are individual trial routes on the incumbent, not additive gains or filled-board checks.
On solid internal references, shadow_gap_delta_mm and shadow_coverage_delta_pp
project the change across ALL signal tracks from pad and drill clearances. Negative coverage
is a warning even for a shorter route. This proxy cannot see actual refill or plane islands.
Keep [] to leave signal routes intact. The executor re-solves against the new placement,
rejects any individual cost regression and rechecks the board. Protect both plug orientations,
the worst feed and loop continuity. A module's priority still means routing order only.
"""

def _candidates(d,w):
    """Rank only ordinary two-terminal nets. Exclude all classified and paired nets."""
    m=w["prior"]
    locked=set(m["pdn"]["critical"])|set(d["power"]["protected"])|set(d["c"]["planes"])
    for group in d["joint"]["groups"].values():locked.update(group)
    for pair in d["joint"]["pairs"]:locked.update(pair["+"]+pair["-"])
    locked.update(t["inner"] for t in d.get("fanout_order",{}).get("channels",[]))
    copper=w["snapshot"]["copper"]
    counts=Counter(v[0] for v in copper["vias"])
    rows={n:dict(mm=incremental.length([t for t in copper["tracks"] if t[0]==n]),vias=counts[n])
          for n in d["nets"] if n not in locked and len(d["nets"][n])==2}
    names=[n for n,x in rows.items() if x["mm"]>0]
    return sorted(names,key=lambda n:(-rows[n]["vias"],-rows[n]["mm"],n))[:32]

def _trial(d,p,wire,pp,net,end,cache,shield,price):
    """Re-solve one complete two-pin net, keeping pours, other nets and track width fixed."""
    pins=sorted((q for q in pp if q["net"]==net),key=lambda q:(q["ref"],q["pin"]))
    if len(pins)!=2:return None
    old=[t for t in wire["tracks"] if t[0]==net]
    ts=[t for t in wire["tracks"] if t[0]!=net]
    vs=[v for v in wire["vias"] if v[0]!=net]
    count=len(wire["vias"])-len(vs)
    step=wire["routing"]["grid_nm"]
    if not old or not 0<step<=100000:return None
    try:
        sp=router.Space(d,p,net,pp,ts,vs,step)
        if any(t[4]!=sp.width for t in old):return None
        sp.cache=cache
        sp.stats=Counter()
        sp.wave=True
        sp.routed={net}
        sp.via_price=price
        if shield:
            sp.voids=_voids(d,pp,vs)
        sp.policy=dict(sp.policy,max_vias=min(count,sp.policy["max_vias"] if sp.policy["max_vias"] is not None else count))
        critical=d["workpiece"]["prior"]["pdn"]["critical"]
        holes=[(LineString([a,b]),sp.radius+d["c"]["clearance"]+20000,n)
               for n,z,a,b,width in ts if n in critical]
        for zone in wire.get("local_zones",[]):
            if zone["net"] not in d["power"]["supply"]+d["power"]["phase"]:continue
            z=0 if zone["layer"]=="F.Cu" else 1
            poly=Polygon(zone["outline"])
            gap=zone["clearance"]+1000
            sp.lines[z]=Index(sp.lines[z].rows+[(poly,sp.width/2+gap,"rail")],sp.hits)
            holes.append((poly,sp.radius+gap,"rail"))
        sp.holes=Index(sp.holes.rows+holes,sp.hits)
        fresh,drills=router.route_one(sp,pins,False,0,end,0)
        if not fresh:return None
        router.bevel(fresh,drills,{net},maximum=200000)
    except NoRoute:
        return None
    saved=round(incremental.length(old)-incremental.length(fresh),6)
    removed=count-len(drills)
    if saved<0 or removed<0 or (not removed and saved<.05):return None
    return dict(net=net,via_saving=removed,mm_saving=saved),ts+fresh,vs+drills

def _voids(d,pp,vias):
    ground=d["workpiece"]["prior"]["pdn"]["reference"]
    gap=d["c"]["clearance"]
    return ([(sh.Point(at),d["c"]["via_nm"][0]/2+gap) for net,at in vias if net!=ground]+
        [(shape,gap) for q in pp if q["through"] and q["net"]!=ground
                 for shape in list(q["copper"].values())[:1]])

def _shadow(d,pp,tracks,vias):
    """Plane anti-pads, including the effect of a relocated hole on untouched neighbours."""
    planes=d["c"]["planes"]
    ground=d["workpiece"]["prior"]["pdn"]["reference"]
    if d["c"]["layers"]!=4 or planes!=[ground,ground]:return None
    voids=[shape.buffer(gap) for shape,gap in _voids(d,pp,vias)]
    excluded=set(d["joint"]["groups"]["supply"]+d["joint"]["groups"]["logic"]+[ground])
    lines=[LineString([a,b]) for n,z,a,b,width in tracks if n not in excluded]
    if not lines:return None
    mask=sh.union_all(voids)
    sh.prepare(mask)
    hit=sh.intersects(mask,lines)
    loss=sh.length(sh.intersection([line for line,touches in zip(lines,hit) if touches],mask)).sum()/MM
    return float(loss)

def _forecast(d,pp,trial,before):
    row,ts,vs=trial
    actual=d["workpiece"]["prior"]["pdn"]["signals"]
    if before is None or actual["covered_pct"] is None:return row
    after=_shadow(d,pp,ts,vs)
    if after is None or actual["length_mm"]<=row["mm_saving"]:return row
    new_gap=max(0,actual["gap_mm"]+after-before)
    ratio=100*(1-new_gap/(actual["length_mm"]-row["mm_saving"]))
    return dict(row,shadow_gap_delta_mm=round(after-before,5),
                shadow_coverage_delta_pp=round(ratio-actual["covered_pct"],4))

def _best(d,p,wire,pp,n,end,cache,before):
    options=[]
    modes=[(False,850)]
    if before is not None:modes.extend([(True,850),(True,300)])
    for shield,price in modes:
        trial=_trial(d,p,wire,pp,n,end,cache,shield,price)
        if trial:
            row=dict(_forecast(d,pp,trial,before),avoid_voids=shield,via_price=price)
            options.append((row,*trial[1:]))
    def rank(t):
        row=t[0]
        return (row.get("shadow_coverage_delta_pp",0)<0,-row["via_saving"],
                row.get("shadow_gap_delta_mm",0),-row["mm_saving"])
    return min(options,key=rank,default=None)

def brief(d,modules):
    w=d["workpiece"]
    if w.get("contract")!=incremental.contract(d):return None
    faults=[]
    for n,r in w["prior"]["pdn"]["critical"].items():
        if r["gap_mm"]<=0:continue
        choices=[k for k,v in modules.items() if n in v["links"]]
        choices.sort(key=lambda k:(modules[k]["role"]=="branch",len(modules[k]["members"]),k))
        faults.append(dict(net=n,gap_mm=r["gap_mm"],connected_gap_mm=r.get("connected_gap_mm"),
                           vias=r["vias"],modules=choices[:3]))
    faults.sort(key=lambda a:(-a["gap_mm"],a["net"]))
    s=w["snapshot"]
    p=s["candidate"]
    pp=power.prepare(d,p)
    probes=[]
    before=_shadow(d,pp,s["copper"]["tracks"],s["copper"]["vias"])
    cache={}
    end=monotonic()+25
    for n in _candidates(d,w):
        result=_best(d,p,s["copper"],pp,n,end,cache,before)
        if result:probes.append(result[0])
    probes.sort(key=lambda r:(r.get("shadow_coverage_delta_pp",0)<0,-r["via_saving"],-r["mm_saving"],r["net"]))
    return dict(source=w["pcb"],faults=faults,probes=probes,independent=True)

def authorize(d,p,info,priority):
    if not priority:return
    evidence=(info or {}).get("engineering")
    if (d.get("decision_version")!=32 or not evidence or not compose.reuse(d,p)
        or d["workpiece"]["contract"]!=incremental.contract(d) or evidence["source"]!=d["workpiece"]["pcb"]
        or len(priority)>3 or len(priority)!=len(set(priority))
        or not set(priority)<={t["net"] for t in evidence["probes"]}):
        raise ValueError("Unbound trim routing targets")

def refine(d,p,retained,priority):
    if not priority:return retained
    if (d.get("decision_version")!=32 or not compose.reuse(d,p)
        or d["workpiece"]["contract"]!=incremental.contract(d)
        or not set(priority)<=set(_candidates(d,d["workpiece"]))):
        raise ValueError("Invalid incremental scope")
    pp=power.prepare(d,p)
    wire=deepcopy(retained)
    log=dict(before=digest(retained),targets=list(priority),applied=[])
    cache={}
    end=monotonic()+12
    for n in priority:
        before=_shadow(d,pp,wire["tracks"],wire["vias"])
        trial=_best(d,p,wire,pp,n,end,cache,before)
        if not trial:continue
        row,tracks,vias=trial
        proposal=dict(wire,tracks=tracks,vias=vias,routing=deepcopy(wire["routing"]))
        ledger=proposal["routing"]["power"]
        ledger["final_vias"]=len(vias)
        ledger["eliminated"]+=row["via_saving"]
        if power.validate_plan(d,p,proposal):continue
        wire=proposal
        log["applied"].append(row)
    wire["routing"]["decision"]=log
    return wire
