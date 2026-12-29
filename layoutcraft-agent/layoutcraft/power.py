"""Local power copper synthesis. All dimensions in nm. No inferred current rating."""
from collections import Counter,defaultdict
from copy import deepcopy
from math import dist,ceil
from time import monotonic
import re
import shapely as sh
from . import router,grid,objectives
from .project import MM,digest
from .geometry import pads
from .circuits import function
from .rulebook import FACES,OFFSET

def ground_returns(it,net):
    # A grounded enable, address strap or logic input is not a power return.
    from .pdn import return_pin
    return sorted(j for j,v in it["pins"].items() if v==net and (return_pin(it,j) or
                  re.fullmatch(r"(?:[APD]?GND|VSS|EP|TP|PAD|EPAD|EXP)[0-9]*",function(it,j))))

def identify(d):
    g=d["joint"]["groups"]
    loops=[]
    modern=d.get("pdn_version")
    if modern:
        from .pdn import RAIL
        from .causal import concerns
        suspect={q["part"] for q in concerns(d) if q["kind"]=="polarity"}
    for ref,it in sorted(d["items"].items()):
        pins=it["pins"]
        ret=sorted(set(pins.values())&set(g["ground"]))
        if len(ret)!=1:continue
        for k,n in sorted(pins.items()):
            regulator_input=modern and function(it,k)=="VI" and any(function(it,j)=="VO" for j in pins)
            if n not in g["supply"] or not (regulator_input or re.fullmatch(RAIL if modern else "V(M[AB]?|MOT|IN|I|BAT)",function(it,k))):continue
            if modern and (n in ret or not ground_returns(it,ret[0])):continue
            caps=[]
            for c,i in d["nets"][n]:
                if modern and c in suspect:continue
                part=d["items"][c]
                if "capacitor" not in part["fp"].lower() or len(part["pins"])!=2:continue
                for u,v in part["pins"].items():
                    if v==ret[0]:caps.append([c,i,u])
            returns=ground_returns(it,ret[0]) if d.get("return_pin_policy") else sorted(j for j,v in pins.items() if v==ret[0])
            if d.get("electrical_version") and function(it,k) in ("AVDD","VDDA"):
                analog=sorted(j for j,v in pins.items() if v==ret[0] and function(it,j) in ("VSSA","AVSS","AGND"))
                if analog:returns=analog
            if caps or modern:loops.append(dict(device=ref,pin=k,net=n,ground=ret[0],capacitors=sorted(caps),returns=returns))
    return dict(loops=loops,supply=g["supply"],phase=g["phase"],protected=sorted(set(
        g["sense"]+g["diff"]+g["analog"]+g["clock"]+g["pump"]+d["c"]["critical"])),
        limits="Geometric proxies only. No stack thickness, current, temperature or impedance sign-off.")

def prepare(d,p):
    pp=list(pads(d,p["poses"]))
    for q in pp:q["copper"]=router.pad_geometry(q,p["poses"][q["ref"]])
    return pp

def share(d,p,wire,pp,deadline):
    """Replace short plane fanouts by a path to a retained anchor. Do not chain moves."""
    g=d["joint"]["groups"]
    protected=set(d["power"]["protected"])
    quiet={r for net in protected for r,i in d["nets"][net]}
    quiet.update(x for loop in d["power"]["loops"] for x in
                 [loop["device"],*(r for r,k,t in loop["capacitors"])])
    # Do not trade away local bypass connections just to decrease the count.
    rails=set(g["supply"]+g["logic"])
    for r,item in d["items"].items():
        nodes=set(item["pins"].values())
        if ("capacitor" in item["fp"].lower() and nodes.intersection(rails)
                and nodes.intersection(g["ground"])):quiet.add(r)
    step=100000
    cache={}
    log=[]
    for n in dict.fromkeys(d["c"]["planes"]):
        if n in protected or d["c"]["thermal"].get(n):continue
        tracks=wire["tracks"]
        vias=wire["vias"]
        edges=defaultdict(list)
        for t in tracks:
            if t[0]==n and t[1]==0:
                for a in t[2:4]:edges[tuple(a)].append(t)
        anchors={tuple(a) for net,a in vias if net==n}
        drilled=set()
        stations={}
        for q in pp:
            if q["net"]!=n:continue
            a=(round(q["x"]/step)*step,round(q["y"]/step)*step)
            if 0 not in q["copper"] or not q["copper"][0].covers(sh.Point(a)):continue
            stations[a]=q["ref"]
            for pt in edges:
                if dist(pt,a)<2*MM and q["copper"][0].covers(sh.Point(pt)):
                    stations[pt]=q["ref"]
            if q["plated"]:drilled.add(a)
        sp=router.Space(d,p,n,pp,[t for t in tracks if t[0]!=n],[v for v in vias if v[0]!=n],step)
        sp.cache=cache
        sp.faces={0}
        sp.aggressors=[]
        def node(t):return (t[0]//step,t[1]//step,0)
        fixed=set()
        for a in sorted(anchors,key=lambda a:(len(edges[a]),a)):
            if a in fixed or len(edges[a])!=1 or monotonic()+1>=deadline:continue
            path=[a]
            old=[]
            while len(old)<12:
                cur=path[-1]
                choices=[t for t in edges[cur] if t not in old]
                if len(choices)!=1:break
                t=choices[0]
                old.append(t)
                path.append(tuple(t[2] if tuple(t[3])==cur else t[3]))
                if path[-1] in stations:break
            start=path[-1]
            if len(path)<2 or start not in stations or stations[start] in quiet:continue
            # A shared segment can feed additional terminals before its far endpoint.
            if any(q["net"]==n and 0 in q["copper"] and q["ref"]!=stations[start] and
                   sh.LineString(path).intersects(q["copper"][0]) for q in pp):continue
            if any(function(d["items"][stations[start]],key) in ("VI","VIN","VO","VOUT","V3P3OUT")
                   for key in d["items"][stations[start]]["pins"]):continue
            # Two supply pins on one IC may share only a very close connection.
            limit=3.4*MM if len(d["items"][stations[start]]["pins"])>6 else 6.4*MM
            goals={node(t) for t in (anchors|drilled)-{a} if dist(start,t)<limit}
            if not goals:continue
            try:
                hops=grid.path(sp,{node(start)},goals,deadline,0)
                pts=router.simplify(sp,hops)
            except router.NoRoute:continue
            if len(pts)<2 or len(pts)>7 or any(not sp.free(i,j) for i,j in zip(pts,pts[1:])):continue
            line=sh.LineString([sp.xy(i) for i in pts])
            if line.length>limit:continue
            if any(line.intersection(sh.LineString(t[2:4])).length>0 for t in tracks if t[0]==n and t not in old):continue
            tip=sp.xy(pts[-1])
            anchors.remove(a)
            fixed.add(tip)
            vias.remove([n,list(a)])
            for t in old:tracks.remove(t)
            tracks.extend([n,0,list(sp.xy(i)),list(sp.xy(j)),sp.width] for i,j in zip(pts,pts[1:]))
            log.append(dict(net=n,removed=list(a),anchor=list(tip),ref=stations[start],
                            length_mm=round(line.length/MM,4),action="share_plane"))
    return log

def single_layer(d,p,wire,pp,deadline):
    """Reroute an entire ordinary signal on one face only if the detour is bounded."""
    count=Counter(n for n,pt in wire["vias"])
    protect=set(d["power"]["protected"]+d["power"]["phase"]+d["power"]["supply"]+d["c"]["planes"])
    log=[]
    cache={}
    for n,k in count.most_common():
        if k<2 or n in protect or monotonic()+1>=deadline:continue
        group=[q for q in pp if q["net"]==n]
        if len(group)!=2:continue
        others=[t for t in wire["tracks"] if t[0]!=n]
        ov=[v for v in wire["vias"] if v[0]!=n]
        length=sum(dist(*t[2:4]) for t in wire["tracks"] if t[0]==n)
        sp=router.Space(d,p,n,pp,others,ov,100000)
        if 0 not in sp.faces:continue
        sp.cache=cache
        sp.faces={0}
        try:
            new,vs=router.route_one(sp,group,False,0,deadline,0)
        except router.NoRoute:continue
        if vs or not new:continue
        after=sum(dist(*t[2:4]) for t in new)
        if after>min(length*1.12,length+2*MM):continue
        log.append(dict(net=n,removed=[a for net,a in wire["vias"] if net==n],before_mm=round(length/MM,3),
                        length_mm=round(after/MM,3),action="single_layer"))
        wire.update(tracks=others+new,vias=ov)
    return log

def parallel(d,p,wire,pp):
    """Compare legal neighbours of current transitions. One companion per eligible rail."""
    result=[]
    for net in d["power"]["supply"]+d["power"]["phase"]:
        policy=d["policy"][net]
        holes=[a for n,a in wire["vias"] if n==net]
        if (not policy["via_allowed"] or not holes or policy["max_vias"] is not None and
                len(holes)>=policy["max_vias"] or net in d["c"]["planes"]):continue
        space=router.Space(d,p,net,pp,[t for t in wire["tracks"] if t[0]!=net],wire["vias"],50000)
        if space.faces!={0,1}:continue
        choices=[]
        radius=ceil((space.via_spacing+70000)/space.step)
        for via in holes:
            if any(via!=v and dist(via,v)<1.6*MM for v in holes):continue
            arms=[(z,u if v==via else v,w) for n,z,u,v,w in wire["tracks"] if n==net and via in (u,v)]
            if {z for z,b,w in arms}!={0,1}:continue
            width=min(max(w for j,u,w in arms if j==z) for z in (0,1))
            if width<400000 and len(arms)<3:continue
            for i in range(-radius-5,radius+6):
                for j in range(-radius-5,radius+6):
                    if not space.via_spacing/space.step<dist((0,0),(i,j))<radius+5:continue
                    q=[round(via[0]/space.step)+i,round(via[1]/space.step)+j,0]
                    b=list(space.xy(q))
                    if not space.via(tuple(q)):continue
                    # Keep a full copper bridge, free of foreign copper on both faces.
                    seg=sh.LineString([via,b])
                    free=min((seg.distance(shape)-margin for idx in space.lines for shape,margin,owner in idx.rows
                            if owner!=net),default=0)
                    if free<100000:continue
                    choices.append((len(arms),width,min(free,MM),-dist(b,via),via,b))
        if choices:
            branch,w,gap,_,a,b=max(choices)
            wire["vias"].append([net,b])
            result.append(dict(net=net,base=a,extra=b,arms=branch,approach_nm=w,span_nm=round(dist(a,b))))
    return result

def pours(d,p,wire,pairs,*,halo=1.25):
    c=d["c"]
    w,h=p["size"]
    e=c["edge"]+5000
    window=sh.box(e,e,w-e,h-e)
    # A zone outline is never allowed to cross a mechanical keepout.
    zones=[]
    for n in d["power"]["supply"]+d["power"]["phase"]:
        pol=d["policy"][n]
        gap=max(c["clearance"],pol["track_gap"],pol["pad_gap"],*pol["pair_gaps"].values())+20000
        if n in c["planes"]:continue
        for z,face in enumerate(FACES):
            if pol["layers"] is not None and face not in pol["layers"]:continue
            paths=[sh.LineString([a,b]) for net,j,a,b,_ in wire["tracks"] if n==net and j==z]
            if not paths:continue
            bus=n in d["power"]["supply"]
            extra=[sh.LineString([r["base"],r["extra"]]) for r in pairs if r["net"]==n]
            lines=sh.union_all(paths+extra)
            if lines.length<1.5*MM and not extra:continue
            radius=(halo if bus else .88)*MM
            geo=lines.buffer(radius,quad_segs=2).intersection(window)
            for piece in sh.get_parts(geo):
                if piece.geom_type!="Polygon" or piece.area<MM*MM:continue
                poly=sh.Polygon(piece.exterior).simplify(45000)
                if any(poly.distance(sh.box(*x))<gap for x in c["keepouts"]):continue
                outline=[[round(x),round(y)] for x,y in poly.exterior.coords[:-1]]
                if len(outline)<3 or not sh.Polygon(outline).is_valid:continue
                zones.append(dict(net=n,layer=face,outline=outline,clearance=gap,minimum=max(200000,pol["width"]),
                     priority=1+len(zones)+(1000 if bus else 0)))
    return zones

def optimize(d,p,raw,deadline):
    wire=deepcopy(raw)
    pp=prepare(d,p)
    removed=share(d,p,wire,pp,deadline)
    if d.get("topology"):
        from .topology import recover
        removed+=recover(d,p,wire,pp,deadline)
    else:removed+=single_layer(d,p,wire,pp,deadline)
    objectives.widen(d,p,wire)
    pairs=parallel(d,p,wire,pp)
    zones=pours(d,p,wire,pairs)
    if any({z["layer"] for z in zones if z["net"]==r["net"]}!=set(FACES) for r in pairs):
        for r in pairs:wire["vias"].remove([r["net"],r["extra"]])
        pairs=[]
        zones=pours(d,p,wire,pairs)
    wire["local_zones"]=zones
    wire["routing"]["power"]=dict(removed=removed,pairs=pairs,initial_vias=len(raw["vias"]),
         eliminated=len(raw["vias"])-len(wire["vias"])+len(pairs),final_vias=len(wire["vias"]),
         before=digest(raw),zone_count=len(zones))
    return wire


def validate_plan(d,p,wire):
    meta=d.get("power")
    if not meta:return ["unauthorized_power"]
    zones=wire.get("local_zones",[])
    move=wire["routing"].get("power")
    if not move:return [] if not zones else ["missing_power_ledger"]
    failures=[]
    pairs=move["pairs"]
    if d.get("pdn_version"):
        from .pdn import outlines
        if zones!=outlines(d,p,wire,move.get("mode","local")):failures.append("unexpected_pour")
    elif zones!=pours(d,p,wire,pairs):failures.append("unexpected_pour")
    patches=move.get("stitches",{})
    pts=patches.get("points",[])
    if patches:
        from .pdn import reference
        n=reference(d)
        if (not n or n!=patches.get("net") or move.get("mode") not in ("shield","mesh") or not pts
                or len(pts)!=patches["before"]-1 or len(set(map(tuple,pts)))!=len(pts)
                or any([n,pt] not in wire["vias"] for pt in pts)):failures.append("ground_stitches")
    if move["final_vias"]!=len(wire["vias"]) or move["initial_vias"]-move["eliminated"]+len(pairs)+len(pts)!=len(wire["vias"]):
        failures.append("via_accounting")
    count=Counter(n for n,a in wire["vias"])
    for n,k in count.items():
        pol=d["policy"][n]
        if not pol["via_allowed"] or (pol["max_vias"] is not None and pol["max_vias"]<k):failures.append("via_policy:"+n)
    for r in pairs:
        if (r["net"] not in meta["supply"]+meta["phase"] or r["extra"]==r["base"] or
            any([r["net"],r[k]] not in wire["vias"] for k in ("base","extra"))):
            failures.append("invalid_companion")
    return failures

def loop_estimate(d,p):
    pos=defaultdict(list)
    for pad in pads(d,p["poses"]):pos[pad["ref"],pad["pin"]].append((pad["x"],pad["y"]))
    total=0
    for row in d["power"]["loops"]:
        if not row["returns"] or not row["capacitors"]:continue
        dev=row["device"]
        def cost(cap):
            r,k,j=cap
            return min(dist(a,b) for a in pos[dev,row["pin"]] for b in pos[r,k])+min(
                   dist(a,b) for i in row["returns"] for a in pos[dev,i] for b in pos[r,j])
        total+=min(map(cost,row["capacitors"]))
    return round(total/MM,3)
