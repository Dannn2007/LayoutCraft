"""Whole-bank escape choices. All proposed launches remain subject to Space and DRC."""
from collections import defaultdict
from math import dist
from time import monotonic
from .project import MM,digest
from . import egress
from .router import Space

def grouped(d,p,pp,step,protected,skip,exits,mode,deadline):
    """Jointly select inward drill launches or keep the outward channel free.
    One drill per simple signal. Carry alternative compatible sets across corners.
    """
    rows=defaultdict(list)
    groups=defaultdict(list)
    for pad in pp:
        groups[pad["net"]].append(pad)
        axis=egress.lead(d,p,pad)
        if axis:rows[pad["ref"],axis[:2]].append((pad,axis))
    choices={}
    lines=[]
    bank_log=[]
    seen=set()
    price={name:1/(1+i) for i,name in enumerate(d.get("conflict_nets",[]))}
    for (ref,(dx,dy)),row in sorted(rows.items()):
        row.sort(key=lambda t:(t[0]["y"] if dx else t[0]["x"],t[0]["pin"]))
        candidates=[]
        for idx,(q,axis) in enumerate(row):
            n=q["net"]
            if n in protected or n in skip or len(groups[n])!=2 or n in seen:continue
            if monotonic()>=deadline:raise TimeoutError("Bank reservation")
            seen.add(n)
            dest=next(t for t in groups[n] if t is not q)
            u,v=dest["x"]-q["x"],dest["y"]-q["y"]
            cross=dx*u+dy*v
            sp=Space(d,p,n,pp,[t for t in exits if t[0]!=n],[],step)
            launch=next((z for z in egress.ports(sp,q,axis) if z[0]<0),None)
            if not launch:continue
            _,s,hole=launch
            tip=sp.xy(hole)
            track=[n,0,list(sp.xy(s)),list(tip),sp.width]
            via=[n,list(tip)]
            cost=p["topology"]["nets"].get(n,{}).get("crossings",0)
            weight=3+min(cost,12)*.18+1.4*(cross<0)+price.get(n,0)*5
            if mode in (7,8):weight+=3.4*(idx%2==mode-7)
            if mode==9:weight-=3.9
            if mode==10:weight=1+max(0,cross/MM)/10
            choices[n]=(ref,q["pin"],track,via)
            candidates.append((n,weight))
            lines.append((n,sp.via_spacing,sp.policy["track_gap"],sp.radius))
        bank_log.append(dict(device=ref,axis=[dx,dy],pads=[q["pin"] for q,_ in row],
                             nets=[q["net"] for q,_ in row],choices=candidates))
    # Competing drill sites and escape necks form a conflict graph. Beam search
    # avoids letting the first routable signal monopolise the entire pad row.
    from shapely import LineString,Point
    conflict=defaultdict(set)
    paths={n:LineString(t[2:4]) for n,(_,_,t,h) in choices.items()}
    pts={n:Point(h[1]) for n,(_,_,t,h) in choices.items()}
    for j,(a,spacing,gap,rad) in enumerate(lines):
        for b,limit,other,r in lines[:j]:
            margin=max(gap,other)+1000
            ta,tb=choices[a][2][4]/2,choices[b][2][4]/2
            if (pts[a].distance(pts[b])<=max(spacing,limit)
                or paths[a].distance(paths[b])<=ta+tb+margin
                or pts[a].distance(paths[b])<=rad+tb+margin
                or pts[b].distance(paths[a])<=r+ta+margin):
                conflict[a].add(b)
                conflict[b].add(a)
    frontier=[(0,())]
    for arm in bank_log:
        for n,weight in arm.pop("choices"):
            if monotonic()>=deadline:raise TimeoutError("Bank search")
            steps=[(round(value-weight,6),keys+(n,)) for value,keys in frontier if not conflict[n].intersection(keys)]
            frontier=sorted(frontier+steps)[:48]
    bank={n:choices[n] for n in frontier[0][1]}
    for row in bank_log:
        row["via_in"]=[n for n in row["nets"] if n in bank]
    return bank,dict(groups=bank_log,conflict_edges=sum(map(len,conflict.values()))//2,
                     eligible=len(choices),reserved=len(bank),hash=digest(bank))

def skeleton(d):
    g=d["joint"]["groups"]
    return sorted({n for n in g["ground"]+g["supply"] if len(d["nets"].get(n,[]))>1},
                  key=lambda n:(n not in g["ground"],-len(d["nets"][n]),n))

def prewire(d,order,groups,attempt):
    rails=skeleton(d)
    # Preserve sensitive bundles, clock, and explicit critical nets ahead of the main tree.
    pinned=set(d["c"]["critical"]+d["joint"]["groups"]["clock"]+d["joint"]["groups"]["diff"])
    pinned.update(d.get("fanout_order",{}).get("sequence",[]))
    if not d["c"]["planes"]:
        rails=[n for n in rails if n not in d["joint"]["groups"]["ground"]]
    trunk=[n for n in rails if n in order and n not in pinned]
    if attempt==1:trunk.sort(key=lambda n:(n not in d["c"]["planes"],len(groups[n]),n))
    elif attempt==2:trunk.sort(key=lambda n:(n in d["c"]["planes"],-len(groups[n]),n))
    order[:]=[n for n in order if n in pinned]+trunk+[n for n in order if n not in pinned and n not in trunk]
    return rails

def dense_qfp(d):
    return any(it["fp"].startswith(("Package_QFP:","Package_DFN_QFN:")) and
               len(it["pins"])>=32 for it in d["items"].values())

def alternatives(d,plan,seed,relations,check):
    from .compact import pack
    if not dense_qfp(d) or not relations:return
    c=d["c"]
    # One lane for necks and two for staggered drills at each pad row.
    pitch=c.get("via_nm",[600000])[0]+c["clearance"]
    extra=2*(2*pitch+c["width"]+c["clearance"])
    size=c["size"] or [min(v+extra,limit) for v,limit in zip(seed["size"],c["max_size"])]
    if any(a>b for a,b in zip(size,c["max_size"])):return
    for style,turn in ((1,0),(2,180),(0,270)):
        check()
        p=pack(d,plan,size,style,True,turn=turn,bindings=relations,perimeter=True,fan_space=3*pitch)
        if p:yield p

def seal(done,rails):
    tree={n:done[n] for n in rails if n in done}
    return dict(hash=digest(tree),before=len(done),order=list(done),
                rails={n:dict(segments=len(t),vias=len(v),
                mm=round(sum(dist(a,b) for _,_,a,b,_ in t)/MM,4)) for n,(t,v) in tree.items()})

