"""Atomic electrical neighbourhoods. All dimensions in integer nm until scoring."""
from copy import deepcopy
from math import dist
from . import contacts,electrical,protection,regional
from .compact import finish,subtract
from .geometry import transform,rotate,errors
from .guidance import allowed
from .project import MM,digest

PROMPT="""
With preview(id,edit) request {"kind":"joint","core":"U1","wide":true} for a recognised
device, using the supplied designator. wide explores controller and header displacement.
joint_moves are prechecked atomic placements. A locked port cannot be moved by a free edit.
Only a joint offer may reposition an unpinned connector or vertical header. Compare its two
contact estimates, return obstacles, bypass and clock spans, then check the real trial.
A rail_slide reuses measured copper and shortens terminal stubs. Use priority [] for it. All predicted spans are
geometric estimates. Confirm both contacts, every feed, functional reference and loops after refill."""

def groups(d,poses):
    """Never guess a pin on an ambiguous USB or short two unrelated power domains."""
    pins=regional.pinmap(d)
    try:ports=list(contacts.identify(d))
    except ValueError:ports=[]
    bypass=electrical.assignments(d,poses)
    headers=[r for r in protection.ports(d) if "pinheader" in d["items"][r]["fp"].lower()
             and "vertical" in d["items"][r]["fp"].lower()]
    cores=[]
    for r,chain in ports:
        sections={}
        for side in "AB":
            sections[side]=[[[".".join(start or (r,side+str(6+j))),".".join(end)]
                      for j,(net,start,end) in enumerate(section)] for section in chain]
        if not all(k in pins for s in sections.values() for pair in s for edge in pair for k in edge):continue
        core=chain[-1][0][2][0]
        cores.append((core,sections,{r:"interface",**{row[0][2][0]:"protection" for row in chain[:-1]}}))
    used={c for c,_,_ in cores}
    for row in sorted(bypass,key=lambda t:-electrical.span(t,poses,pins)):
        r=pins[row["source"]][0]
        if r in used or r in protection.ports(d):continue
        used.add(r)
        cores.append((r,{},{}))
    ground=set(d["joint"]["groups"]["ground"]+d["joint"]["groups"]["supply"])
    for core,sections,roles in cores:
        nets=set(d["items"][core]["pins"].values())-ground
        def common(r):return len(nets.intersection(d["items"][r]["pins"].values()))
        bank=sorted((r for r in headers if common(r)),key=lambda r:(-common(r),r))
        roles[core]="controller" if sections or len(d["items"][core]["pins"])>=24 else "device"
        if bank:roles[bank[0]]="header"
        loops=[q for q in bypass if pins[q["source"]][0]==core]
        for q in loops[:8]:roles[pins[q["cap"]][0]]="bypass"
        if len(roles)>1:yield core,sections,roles,loops[:8]

def escape_axis(item):
    """Estimate mouth opposite the USB data solder row. Reject axis ambiguity."""
    row=[(p["x"],p["y"]) for p in item["pads"] if p["pin"] in ("A6","A7","B6","B7")]
    if len(row)!=4:return
    box=item["bbox"]
    dx,dy=[(box[j]+box[j+2])/2-sum(pt[j] for pt in row)/4 for j in (0,1)]
    if max(abs(dx),abs(dy))<MM or min(abs(dx),abs(dy))*3>max(abs(dx),abs(dy)):return
    return ((1 if dx>0 else -1),0) if abs(dx)>abs(dy) else (0,(1 if dy>0 else -1))

def projections(pins,poses,sections,obstacles):
    """Charge the worse contact separately. Vias, planes and actual skew require routed copper."""
    contacts_mm={}
    paths=set()
    for side,chain in sections.items():
        lengths=[0.,0.]
        for pair in chain:
            for j,(a,b) in enumerate(pair):
                x,y=regional.xy(pins[a],poses)
                u,v=regional.xy(pins[b],poses)
                dx,dy=abs(x-u),abs(y-v)
                lengths[j]+=(max(dx,dy)+.41421356237*min(dx,dy))/MM
                paths.add((x,y,u,v))
        contacts_mm[side]=dict(span_mm=round(sum(lengths),5),skew_mm=round(abs(lengths[0]-lengths[1]),5))
    hits=0
    for x,y,u,v in paths:
        a,b=u-x,v-y
        for i,j,r in obstacles:
            f=max(0,min(1,((i-x)*a+(j-y)*b)/max(1,a*a+b*b)))
            if (i-x-a*f)**2+(j-y-b*f)**2<r*r:hits+=1
    return contacts_mm,hits

def move_list(base,poses,roles):
    out={}
    for r in sorted(poses):
        x,y,a=base[r]
        u,v,b=poses[r]
        if (x,y,a)!=(u,v,b):
            out[r]=dict(role=roles[r],shift_mm=[round((u-x)/MM,5),round((v-y)/MM,5)],turn=(b-a)%360)
    return out

def materialize(d,plan,parent,poses,entry):
    if errors(d,dict(size=parent["size"],poses=poses)):return
    q=deepcopy(parent)
    q["poses"]=poses
    q["search"]={k:parent["search"][k] for k in ("style","turn","decouple")}
    q["search"].update(method="electrical_group",coordination=entry)
    return finish(d,plan,q,True)

def proposal(d,plan,parent,group,check,*,wide=False,explore=False):
    core,sections,roles,loops=group
    pins=regional.pinmap(d)
    c=d["c"]
    base=parent["poses"]
    w,h=parent["size"]
    edge=c["edge"]
    free=[(edge,edge,w-edge,h-edge)]
    hard=set(c["fixed"])|set(c["sides"])|set(protection.holes(d))
    hard.update(regional.locked(d)-{r for r,k in roles.items() if k in ("interface","header")})
    axes={r:escape_axis(d["items"][r]) for r,k in roles.items() if k=="interface"}
    hard.update(r for r,a in axes.items() if not a)
    priority=["interface","controller","device","header","protection","bypass"]
    order=sorted(set(roles)-hard,key=lambda r:(priority.index(roles[r]),r))
    if len(order)<2:return []
    def box(r,pos):return transform(d["items"][r]["bbox"],pos)
    for rect in c["keepouts"]:free=subtract(free,rect,0)
    for r in sorted(set(base)-set(order)):free=subtract(free,box(r,base[r]),c["gap"])
    links=[t for items in electrical.restraints(d,base).values() for t in items
           if core in (pins[t[0]][0],pins[t[1]][0]) and t[3] in ("clock","feedback")]
    clocks=[t for t in links if t[3]=="clock"]
    devices={r for r,k in roles.items() if k in ("protection","controller","interface")}
    ground=d["joint"]["groups"]["ground"]
    holes=[(r,q["x"],q["y"],max(q["bbox"][2]-q["bbox"][0],q["bbox"][3]-q["bbox"][1])//2+c["clearance"])
           for r,it in d["items"].items() if r not in devices for q in it["pads"]
           if sections and q["plated"] and it["pins"].get(q["pin"]) not in ground]
    pairs=[]
    for key,t in sorted(pins.items()):
        if t[0]!=core or t[2] in ground or len(d["nets"][t[2]])>5:continue
        for r,k in d["nets"][t[2]]:
            if r!=core and r+"."+k in pins:pairs.append((t,pins[r+"."+k]))
    def cost(poses,detail=False):
        def obstacles():
            for r,x,y,radius in holes:
                i,j,a=poses[r]
                u,v=rotate(x,y,a)
                yield i+u,j+v,radius
        sides,hits=projections(pins,poses,sections,list(obstacles()))
        spans=[electrical.span(t,poses,pins) for t in loops]
        power=sum(spans)+max(spans,default=0)
        channel=sum(q["span_mm"] for q in sides.values())
        skew=max((q["skew_mm"] for q in sides.values()),default=0)
        signal=sum(dist(regional.xy(a,poses),regional.xy(b,poses))/MM for a,b in pairs)
        clock=electrical.edge_cost(pins,poses,clocks)/9
        score=(channel*1.8+skew*12+hits*4+power*2.1+electrical.edge_cost(pins,poses,links)*.9+signal*.24)
        if detail:return dict(contacts=sides,return_obstacles=hits,bypass_mm=round(sum(spans),5),
            longest_bypass_mm=max(spans,default=0),clock_mm=round(clock,5),fanout_mm=round(signal,5),score=round(score,5))
        return round(score,5)
    def candidates(r,poses,space):
        role=roles[r]
        targets=[base[r][:2]]
        offsets=[]
        if role=="bypass":
            for t in loops:
                if pins[t["cap"]][0]==r:
                    offsets.append((pins[t["cap"]],regional.xy(pins[t["source"]],poses)))
                    for k in t["returns"]:offsets.append((pins[t["ground"]],regional.xy(pins[k],poses)))
        if role=="protection":
            for pair in sections["A"]:
                for a,b in pair:
                    if pins[b][0]==r:targets.append(regional.xy(pins[a],poses))
                    if pins[a][0]==r:targets.append(regional.xy(pins[b],poses))
        if role in ("controller","device","header"):
            x,y,_=base[r]
            for dx,dy in ((1,0),(0,1),(-1,0),(0,-1)):
                targets.append([x+dx*MM,y+dy*MM])
        if role=="interface":targets.append(poses[core][:2])
        if role=="header":targets.append(poses[core][:2])
        targets.append([sum(axis)//len(axis) for axis in zip(*targets)])
        opts=set()
        for a in range(0,360,90):
            l,t,u,v=box(r,[0,0,a])
            goals=[(x-(l+u)//2,y-(t+v)//2) for x,y in targets]+[tuple(base[r][:2])]
            for own,(x,y) in offsets:
                dx,dy=rotate(*own[3:],a)
                goals.append((x-dx,y-dy))
            for L,T,U,V in space:
                if U-L<u-l or V-T<v-t:continue
                for x,y in goals:
                    i,j=min(max(x,L-l),U-u),min(max(y,T-t),V-v)
                    if role=="interface":
                        dx,dy=rotate(*axes[r],a)
                        if dx:i=edge-l if dx<0 else w-edge-u
                        if dy:j=edge-t if dy<0 else h-edge-v
                        if i+l<L or i+u>U or j+t<T or j+v>V:continue
                    if role=="header":
                        margin=min(i+l,j+t,w-i-u,h-j-v)
                        if margin>edge+round(parent["mechanical"]["ports"][r]["extra_mm"]*MM):continue
                    opts.add((i,j,a))
        # Limit fanout before detailed signal and projected reference scoring.
        return sorted(opts,key=lambda q:(min(dist(q[:2],g) for g in targets),q))[:36]
    # All movable members are removed together. Unplaced members contribute only a soft
    # estimate from the parent, never an occupied rectangle or an irrevocable decision.
    beam=[(base,free)]
    for j,r in enumerate(order):
        check()
        children=[]
        for poses,space in beam:
            stationary={k:v for k,v in poses.items() if k not in order[j:]}
            for pos in candidates(r,poses,space):
                if wide and roles[r] in ("header","controller","device") and list(pos)==base[r]:continue
                if not allowed(c,stationary,r,*pos[:2]):continue
                trial={**poses,r:list(pos)}
                children.append((cost(trial),[trial[k] for k in order[:j+1]],trial,space))
        beam=[]
        seen=set()
        for _,key,trial,space in sorted(children,key=lambda x:x[:2]):
            token=tuple(map(tuple,key))
            if token in seen:continue
            seen.add(token)
            beam.append((trial,subtract(space,box(r,trial[r]),c["gap"])))
            if len(beam)>=6:break
        if not beam:break
    out=[]
    before=cost(base,True)
    for poses,_ in beam:
        moves=move_list(base,poses,roles)
        if len(moves)<2:continue
        after=cost(poses,True)
        if not explore and after["score"]>=before["score"]:continue
        entry=dict(kind="joint",parent=parent["id"],core=core,moves=moves,before=before,after=after)
        q=materialize(d,plan,parent,poses,entry)
        if q:out.append(q)
        if len(out)==2:break
    return out

def expand(d,plan,ranked,choices,check):
    """Use a low pressure control and alternative escapes. Reserve room for repair offers."""
    eligible=[row for row in ranked if row["preflight"]=="pass"]
    if not eligible:return []
    low=min(eligible,key=lambda r:(r["metrics"]["load"],r["metrics"]["score"],r["id"]))
    guided=[r for r in eligible if "corridors" in choices[r["id"]]["search"]]
    parents=list(dict.fromkeys([next(iter(choices)),low["id"],*(r["id"] for r in guided[:3]+eligible[:3])]))
    options={}
    for k in parents:
        p=choices[k]
        families=list(groups(d,p["poses"]))
        for group in families[:2]:
            if group[1] or not any(t[1] for t in families):
                for wide in ((True,False) if group[1] or len(group[2])==2 else (False,)):
                    check()
                    items=proposal(d,plan,p,group,check,wide=wide)
                    if items:
                        q=items[0]
                        if q["id"] not in choices:options.setdefault(q["id"],q)
    def key(q):
        entry=q["search"]["coordination"]
        t=entry["after"]
        # Keep a distinct complete-chain alternative even when moving the MCU is expensive.
        coverage=len({v["role"] for v in entry["moves"].values()})
        return (-coverage,t["score"]+100*q["estimate"]["load"],q["id"])
    pool=sorted(options.values(),key=key)
    result=[]
    seen=set()
    for q in pool:
        t=q["search"]["coordination"]
        k=(t["parent"],t["core"])
        if k in seen:continue
        seen.add(k)
        result.append(q)
        if len(result)==3:break
    if d.get("exploration_version")==26:
        from .exploration import extend
        return extend(d,plan,parents,choices,result,check)
    return result

def observation(options):
    return {k:p["search"]["coordination"] for k,p in options.items() if "coordination" in p["search"]}


def reseat(d,plan,parent,wire,measured):
    """Translate a bypass along both terminal stubs on measured incumbent copper.

    A move must shorten existing straight arms, with no junctions, bends, vias or changes
    to neighbouring signals. The resulting netlist and refreshed fills are checked again.
    """
    from .power import prepare
    from .steer import refresh
    from shapely import Point,LineString
    if d["router"]["name"]!="native" or not measured.get("integrity"):return
    terminals={t["cap"]:t["pin"] for t in measured["integrity"]["loops"]}
    if not terminals:return
    tracks=wire["tracks"]
    step=50000
    clearance=d["c"]["clearance"]
    radius=d["c"].get("via_nm",[700000])[0]//2
    poses=deepcopy(parent["poses"])
    original=prepare(d,parent)
    changes={}
    savings={}
    for r in sorted(set(terminals)-regional.locked(d)):
        if not d["items"][r]["fp"].lower().startswith("capacitor"):continue
        pads=[t for t in original if t["ref"]==r]
        if len(pads)!=2:continue
        ends=[]
        for pad in pads:
            if pad["plated"] or 0 not in pad["copper"]:break
            dest=pad["copper"][0]
            arm=[(k,j) for k,(net,z,a,b,width) in enumerate(tracks)
                 if net==pad["net"] and z==0 for j,pt in enumerate((a,b)) if dest.covers(Point(pt))
                 and dist(pt,(pad["x"],pad["y"]))<=step]
            if len(arm)!=1:break
            idx,j=arm[0]
            here,there=tracks[idx][2+j],tracks[idx][3-j]
            if any(LineString(t[2:4]).distance(Point(here))==0
                   for k,t in enumerate(tracks) if k!=idx and t[1]==0):break
            v=[y-x for x,y in zip(here,there)]
            length=max(map(abs,v))
            if not length or any(abs(i) not in (0,length) for i in v):break
            ends.append((idx,j,tuple(i//length for i in v),length))
        if len(ends)!=2 or ends[0][2]!=ends[1][2]:continue
        dx,dy=ends[0][2]
        for size in range(min(20,min(e[3] for e in ends)//step-1),0,-1):
            move=(dx*step*size,dy*step*size)
            x,y,a=poses[r]
            test=dict(size=parent["size"],poses={**poses,r:[x+move[0],y+move[1],a]})
            if errors(d,test):continue
            revised=[q for q in prepare(d,test) if q["ref"]==r]
            if any(pad["copper"][0].distance(Point(pt))<radius+max(100000,clearance if n!=pad["net"] else 0)
                   for pad in revised for n,pt in wire["vias"]):continue
            if any(pad["copper"][0].distance(LineString([a,b]))<width/2+clearance
                   for pad in revised for n,z,a,b,width in tracks if z==0 and n!=pad["net"]):continue
            for idx,j,*_ in ends:changes[idx]=(j,move)
            poses=test["poses"]
            savings[terminals[r]]=round(2*dist((0,0),move)/MM,6)
            break
    if not savings:return
    entry=dict(kind="rail_slide",parent=parent["id"],copper=digest(wire),
        moves=move_list(parent["poses"],poses,dict.fromkeys(terminals,"bypass")),trim_mm=savings)
    q=materialize(d,plan,parent,poses,entry)
    if not q:return
    new=deepcopy(wire)
    for idx,(j,move) in changes.items():
        line=list(new["tracks"][idx])
        line[2+j]=[x+y for x,y in zip(line[2+j],move)]
        new["tracks"][idx]=line
    meta=new["routing"]
    new["routing"]=dict(algorithm=meta["algorithm"],attempt=meta["attempt"],grid_nm=meta["grid_nm"],
                      power=meta["power"],reuse=entry)
    return q,refresh(d,q,new)

