"""Variable-outline rectangle packing. Features follow pad functions, never designators."""
from math import dist,sqrt,ceil
from collections import defaultdict, Counter
from .project import MM,digest
from .geometry import rotate,transform,feasible,evaluate,errors,overlap
from .objectives import estimate
from .floorplan import inside

def subtract(free,rect,gap):
    l,t,r,b=rect
    x,y,u,v=l-gap,t-gap,r+gap,b+gap
    more=set()
    for a,c,e,f in free:
        if u<=a or v<=c or x>=e or y>=f:
            more.add((a,c,e,f))
            continue
        if a<x:more.add((a,c,x,f))
        if c<y:more.add((a,c,e,y))
        if e>u:more.add((u,c,e,f))
        if f>v:more.add((a,v,e,f))
    return sorted(q for q in more if not any(q!=s and inside(q,s) for s in more))

def pack(d,plan,size,style=0,decouple=False,turn=0,shift=(0,0),*,bindings=None,perimeter=False,guided=False,fan_space=0):
    items,c=d["items"],d["c"]
    meta=d["joint"]
    if guided:
        from .guidance import Corridors,allowed
        lanes=Corridors(d)
    g=meta["groups"]
    w,h=size
    edge=c["edge"]
    gap=c["gap"]
    free=[(edge,edge,w-edge,h-edge)]
    poses={}
    boxes={}
    for region in c["keepouts"]:free=subtract(free,region,0)
    nets={r:set(it["pins"].values()) for r,it in items.items()}
    coords=defaultdict(list)
    def matches(r,kind):return nets[r].intersection(g[kind])
    def family(r):return items[r]["fp"].split(":")[0].lower()
    def ic(r):return len(items[r]["pins"])>=8 and "connector" not in family(r)
    def dims(r,a=0):return transform(items[r]["bbox"],[0,0,a])
    def put(r,pos):
        nonlocal free
        q=transform(items[r]["bbox"],pos)
        if feasible(c,size,r,q,boxes):return False
        if guided:
            if not allowed(c,poses,r,*pos[:2]):return False
            lanes.place(r,pos)
        poses[r]=pos
        boxes[r]=q
        reserve=gap
        if perimeter and d.get('joint_version') and len(items[r]["pins"])>=24:
            reserve=max(gap,1550000)
        if guided and ic(r) and len(items[r]["pins"])>=24:
            from .rulebook import VIA
            reserve=max(reserve,2*c.get("via_nm",[VIA])[0]+c["clearance"]+c["width"])
        if fan_space and ic(r) and len(items[r]["pins"])>=16:
            reserve=max(reserve,fan_space)
        free=subtract(free,q,reserve)
        for pad in items[r]["pads"]:
            net=items[r]["pins"].get(pad["pin"])
            if net:
                x,y=rotate(pad["x"],pad["y"],pos[2])
                coords[net].append((pos[0]+x,pos[1]+y))
        return True
    for r,pos in c["fixed"].items():
        if not put(r,pos):return
    def insert(r,cx,cy,ang,others=(),prefer=2):
        if r in poses:return True
        candidates=[]
        for a in [ang,*others]:
            l,t,u,v=dims(r,a)
            x0=int(cx)-(l+u)//2
            y0=int(cy)-(t+v)//2
            for x,y,X,Y in free:
                if X-x<u-l or Y-y<v-t:continue
                i=min(max(x-l,x0),X-u)
                j=min(max(y-t,y0),Y-v)
                q=[i,j,a]
                bb=transform(items[r]["bbox"],q)
                if feasible(c,size,r,bb,boxes):continue
                if guided and not allowed(c,poses,r,i,j):continue
                surcharge=lanes.penalty(nets[r],bb) if guided else 0
                candidates.append((surcharge+dist([i,j],[x0,y0])+(a!=ang)*prefer*MM,q))
        return bool(candidates) and put(r,min(candidates)[1])
    def count(r,kind):return len(matches(r,kind))
    def order(rs):return sorted(rs,key=lambda r:(-len(items[r]["pads"]),r))
    def center(r):
        x,y,u,v=boxes[r]
        return (x+u)//2,(y+v)//2
    def pin(r,n):
        pad=next(q for q in items[r]["pads"] if items[r]["pins"].get(q["pin"])==n)
        x,y,a=poses[r]
        u,v=rotate(pad["x"],pad["y"],a)
        return x+u,y+v
    def orient(r,ns,side):
        pp=[q for q in items[r]["pads"] if items[r]["pins"].get(q["pin"]) in ns]
        return min((sum(rotate(p["x"],p["y"],a)[side%2] for p in pp)*(1 if side<2 else -1),a)
                   for a in (0,90,180,270))[1]
    def paired(r,s):
        return sorted(nets[r]&nets[s]-set(g["ground"]+g["logic"]))
    if d.get("protected_version"):
        from .protection import reserve
        if not reserve(d,size,poses,insert):return
    if d.get("exploration_version")==26:
        from .mating import orientations
        for r,side,angle,f in orientations(d,style,turn):
            x,y=dict(top=(w*f,0),bottom=(w*f,h),left=(0,h*f),right=(w,h*f))[side]
            if not insert(r,x,y,angle):return
    # Slot anchors reflect connector access and the driver's pin-bank direction.
    for r,side in sorted(c["sides"].items()):
        if r in poses:continue
        a=dict(top=180,bottom=0,left=270,right=90)[side]
        if count(r,"phase"):a=orient(r,{items[r]["pins"].get("1")},1)
        x,y=dict(top=(w*.23,0),bottom=(w*(.52+.035*(style%3)),h),left=(0,h*.5),right=(w,h*.5))[side]
        if not insert(r,x,y,a):return
    bridges=order(r for r in items if ic(r) and count(r,"phase")>=2)
    for r in bridges:
        heads=[s for s in items if "connector" in family(s) and count(s,"phase")>=2 and len(paired(s,r))>=2]
        if not heads:continue
        head=order(heads)[0]
        if not insert(head,0,h*(.46+.025*(style%3)),0):return
        a=orient(r,matches(r,"phase"),0)
        hx,hy=center(head)
        # Reserve an escape corridor between the opposing pad banks.
        width=boxes[head][2]+(4.8+.65*(style%3))*MM
        if not insert(r,width-dims(r,a)[0],hy,a):return
        x,y=center(r)
        shunts=sorted((pin(r,n)[1],s,n) for n in matches(r,"sense") for s,k in d["nets"][n]
                       if s!=r and family(s).startswith("resistor"))
        for py,s,n in shunts:
            sign=1 if py>=y else -1
            side=1 if sign>0 else 3
            if not insert(s,boxes[head][2]+1.65*MM,y+sign*(4.3+.35*(style%2))*MM,orient(s,{n},side)):return
        # Keep other passives out of the escape corridor.
        free=subtract(free,[boxes[head][2],boxes[r][1],boxes[r][0],boxes[r][3]],0)
        for s in sorted(items):
            if count(s,"pump")==2 and s!=r and s not in poses and "capacitor" in family(s):
                if not insert(s,boxes[r][0],boxes[r][1]-1.8*MM,180,(0,90,270)):return
        if decouple:
            # Split bypass capacitors across opposite ends of the VM pin bank.
            for loop in d["power"]["loops"]:
                if loop["device"]!=r:continue
                z=next((z for z,_,_ in loop["capacitors"] if z not in poses),None)
                if not z:continue
                pp=next(t for t in items[r]["pads"] if t["pin"]==loop["pin"])
                tx,ty=rotate(pp["x"],pp["y"],a)
                end=1 if ty>0 else -1
                if end<0 and style==0:continue
                y0=boxes[r][3]+1.65*MM if end>0 else boxes[r][1]-1.65*MM
                angle=orient(z,{loop["net"]},0)
                insert(z,x+tx+.9*MM,y0,angle,(90,270))
    # Put each path's series component on its own side of the pair centreline.
    usb=order(r for r in items if ic(r) and count(r,"diff")>=2)
    for pair in meta["pairs"]:
        both=set(pair["+"]+pair["-"])
        ports=order(r for r in items if "connector" in family(r) and len(nets[r]&both)>=2)
        chips=[r for r in usb if len(nets[r]&both)>=2]
        if not ports or not chips:continue
        head,chip=ports[0],chips[0]
        if not insert(head,w*.53,h,0):return
        if poses[head][2]!=0:continue
        legs=[]
        for sign in ("+","-"):
            n=next((n for n in pair[sign] if n in nets[head]),None)
            m=next((n for n in pair[sign] if n in nets[chip]),None)
            if not m or not n:break
            legs.append((pin(head,n)[0],n,m))
        if len(legs)!=2:continue
        legs.sort()
        axis=sum(v[0] for v in legs)//2
        y=boxes[head][1]-gap
        for i,(_,n,m) in enumerate(legs):
            rs=[s for s in items if family(s).startswith("resistor") and n!=m and {m,n}<=nets[s]]
            if rs:
                s=rs[0]
                if not insert(s,axis+(2*i-1)*1.29*MM,y-2.35*MM,orient(s,{n},3)):return
        offsets={items[chip]["pins"].get(q["pin"]):q for q in items[chip]["pads"]}
        def local(n,a):
            t=offsets[n]
            return rotate(t["x"],t["y"],a)
        a=min((0,90,180,270),key=lambda a:local(legs[0][2],a)[0]-local(legs[1][2],a)[0])
        correction=sum(local(t[2],a)[0] for t in legs)//2
        offset=(.635 if style%2==0 else -.635)*MM if correction and style==0 else 0
        if not insert(chip,axis-correction+offset,y-5.4*MM-dims(chip,a)[3],a):return
    controllers=order(r for r in items if ic(r) and r not in poses)
    for chip in controllers:
        if fan_space and len(items[chip]["pins"])>=16:
            if not insert(chip,w*.5,h*.46,turn):return
            continue
        if not insert(chip,w*(.55+.032*(style%3))+shift[0]*MM,
                      h*(.37,.295,.315)[style]+shift[1]*MM,turn,() if turn else (90,180,270)):return
    for chip in controllers+usb:
        if chip not in poses:continue
        for s in order(r for r in items if "crystal" in family(r) and len(paired(r,chip))>=2):
            legs=paired(chip,s)
            x,y=center(chip)
            tx,ty=[sum(pin(chip,n)[i] for n in legs)//len(legs) for i in (0,1)]
            a=90 if abs(tx-x)>abs(ty-y) else 0
            if chip in usb:a=90 if style==0 else 0
            axis=1 if a==90 else 0
            n=min(legs,key=lambda n:pin(chip,n)[axis])
            a=min([a,a+180],key=lambda rot:min(rotate(q["x"],q["y"],rot)[axis] for q in items[s]["pads"] if items[s]["pins"].get(q["pin"])==n))
            if a%180:
                tx=(boxes[chip][0]-3.7*MM) if tx<x else (boxes[chip][2]+3.7*MM)
            else:ty=(boxes[chip][1]-3.7*MM) if ty<y else boxes[chip][3]+3.7*MM
            if not insert(s,tx,ty,a,((a+90)%360,(a+270)%360)):return
            if style!=0:
                for n in legs:
                    for r,_ in d["nets"][n]:
                        if r in poses or "capacitor" not in family(r):continue
                        px,py=pin(s,n)
                        vertical=0 if a%180 else 1
                        if vertical:py+=(-1 if style==1 else 1)*4.6*MM
                        else:px-=4.6*MM
                        angle=orient(r,{n},(2 if vertical==0 else (3 if style==1 else 1)))
                        insert(r,px,py,angle,(0,180,90,270))
    if perimeter and d.get("joint_version"):
        from .coupled import distribute
        proposal=next(distribute(d,plan,dict(size=size,poses=poses),partial=True),None)
        if not proposal:return
        for r,pose in proposal.items():
            if not put(r,pose):return
    # Orient multi-pin sensor inputs toward the analogue receiver. Exclude
    # headers without both a reference and a power connection.
    for s in order(r for r in items if "connector" in family(r) and r not in poses
                   and matches(r,"ground") and matches(r,"logic") and len(nets[r])==3):
        signal=next(iter(nets[s]-set(g["logic"]+g["ground"])),"")
        if signal:insert(s,w,h*.28,orient(s,{signal},0),(0,180))
    # Large packages first. Free rectangle boundaries and nearby pin targets
    # form the finite search domain for each remaining package.
    weights={n:z for key,z in (("ground",.12),("logic",.16),("supply",2.3),("clock",5),("analog",2),
              ("sense",4),("phase",5),("pump",6),("diff",6)) for n in g[key]}
    from .circuits import local_links
    pin_links=local_links(d) if d.get("causal") else {}
    offsets={(r,t["pin"]):(t["x"],t["y"]) for r,it in items.items() for t in it["pads"]}
    adjacent=defaultdict(list)
    for r,s in plan["near"]:
        adjacent[r].append(s)
        adjacent[s].append(r)
    power_pins=defaultdict(list)
    if d.get("pdn_version"):
        for row in d["power"]["loops"]:
            for cap,pin_id,ret in row["capacitors"]:
                if len(row["returns"])==1:
                    power_pins[cap].append((ret,row["device"],row["returns"][0],3))
                power_pins[cap].append((pin_id,row["device"],row["pin"],5))
    if bindings:
        # Keep distinct supply pins paired to distinct capacitors. Anchors
        # must exist before their dependent components get promoted.
        power_pins.clear()
        for ref,links in bindings.items():
            for target,anchor,weight,kind in links:
                s,k=anchor.rsplit(".",1)
                power_pins[ref].append((target.rsplit(".",1)[1],s,k,weight))
    def area(r):
        a,b,f,j=items[r]["bbox"]
        return (f-a)*(j-b)
    def rank(r):
        # Keep tie breaks stable across interpreter seeds in the single-A solver.
        names=sorted(nets[r]) if d.get("electrical_version") else nets[r]
        score=sum(weights.get(n,1) for n in names if coords[n])
        urgent=bool(decouple and any(s in poses for k,s,j,z in power_pins[r]))
        if bindings:
            affinity=max((z for k,s,j,z in power_pins[r] if s in poses),default=0)
            return (affinity>0,affinity,area(r)>25*MM**2,score,area(r),r)
        return (urgent,area(r)>25*MM**2, bool(matches(r,"clock")),score+.4*sum(s in poses for s in adjacent[r]),area(r),r)
    while len(poses)<len(items):
        def ordered(key):
            priority=plan.get("priority",[]) if d.get("chief_version") else []
            return (len(priority)-priority.index(key) if key in priority else 0,rank(key))
        r=max(sorted(set(items)-set(poses)),key=ordered)
        targets=[(q,n,weights.get(n,1)) for q in items[r]["pads"]
                 if (n:=items[r]["pins"].get(q["pin"])) and coords[n]]
        exact=[]
        ordinary=[] if bindings and power_pins[r] else pin_links.get(r,[])
        for pin_id,s,sid,z in ordinary+(power_pins[r] if decouple else []):
            if s in poses:
                sx,sy,angle=poses[s]
                i,j=rotate(*offsets[s,sid],angle)
                exact.append((offsets[r,pin_id],(sx+i,sy+j),z))
        close=[center(s) for s in adjacent[r] if s in poses]
        best=None
        for a in (0,90,180,270):
            l,t,u,v=dims(r,a)
            pads=[(*rotate(q["x"],q["y"],a),n,z) for q,n,z in targets]
            sights=close+[coords[n][0] for _,_,n,z in pads if z>=1]
            if decouple and power_pins[r] and exact:
                sights=[(x-rotate(*uv,a)[0],y-rotate(*uv,a)[1]) for uv,(x,y),z in exact]
            tx,ty=([sum(q[j] for q in sights)//len(sights) for j in (0,1)] if sights else [w//2,h//2])
            opts=set()
            for x,y,X,Y in free:
                if X-x<u-l or Y-y<v-t:continue
                opts.update([(x-l,y-t),(X-u,y-t),(x-l,Y-v),(X-u,Y-v),
                    (min(max(tx,x-l),X-u),min(max(ty,y-t),Y-v))])
            for x,y in sorted(opts):
                cost=sum(z*min(dist((x+i,y+j),q) for q in coords[n]) for i,j,n,z in pads)
                for uv,dest,z in exact:
                    i,j=rotate(*uv,a)
                    cost+=z*dist((x+i,y+j),dest)
                cost+=sum(.65*dist([x,y],q) for q in close)
                if "connector" in family(r):
                    cost+=min(x+l,y+t,w-x-u,h-y-v)*(3.2 if d.get("protected_version") else .42)
                if guided:
                    if not allowed(c,poses,r,x,y):
                        lanes.rejected+=1
                        continue
                    cost+=lanes.penalty(nets[r],[x+l,y+t,x+u,y+v])
                key=(cost,x,y,a)
                if best is None or key<best:best=key
        if not best or not put(r,list(best[1:])):return
    slots={k:[0,0,w,h] for k in plan["blocks"]}
    p=dict(poses=poses,size=size,blocks=plan["blocks"],affinities=plan["near"],variant="compact",
           floor=dict(slots=slots,method="free_rectangles"),search=dict(method="pin_banks",style=style))
    if guided:p["search"]["corridors"]=dict(reserved=len(lanes.reservations),penalized=lanes.penalized,
                                           limit_pruned=lanes.rejected)
    if perimeter:p["search"]["perimeter"]=True
    if fan_space:p["search"]["fan_space"]=fan_space
    if d.get("topology"):p["search"].update(turn=turn,shift=list(shift))
    return finish(d,plan,p,decouple)

def finish(d,plan,p,decouple):
    size,poses=p["size"],p["poses"]
    if errors(d,p):return
    if d.get("power"):p["search"]["decouple"]=decouple
    if d.get("protected_version"):
        from .protection import mechanical
        p["mechanical"]=mechanical(d,p)
        if p["mechanical"]["clustered"]:return
    p["id"]="P-"+digest([size,poses])[:12]
    p.update(evaluate(d,p,p["affinities"]))
    from .kernel import Kernel
    proof=Kernel(d,plan).rule_check(p)
    if proof["verdict"]!="pass":return
    p["bound_checks"]=proof["bound_checks"]
    p["estimate"]=estimate(d,p)
    if d.get("power"):
        from .power import loop_estimate
        p["estimate"]["loop"]=loop_estimate(d,p)
    if d.get("topology"):
        from .topology import plan_layers
        p["topology"]=plan_layers(d,p)
    patch=dict(patch_id=p["id"],source="optimization_driven",kind="placement",target=[],
         args=dict(variant="compact",objective="joint",preserve=[]),expected=p["metrics"],cost=p["cost"],
         kernel_version="planner-0.14" if d.get("protected_version") else "planner-0.13" if d.get("pdn_version") else "planner-0.12" if d.get("causal") else "planner-0.11" if d.get("decision_policy") else "planner-0.10" if d.get("topology") else "planner-0.9" if d.get("power") else "planner-0.8")
    p["patch"]=dict(patch,hash=digest(patch))
    return p

def pool(d,plan,check,limit=12):
    c=d["c"]
    area=sum((x-a+c["gap"])*(y-b+c["gap"]) for a,b,x,y in (it["bbox"] for it in d["items"].values()))
    side=sqrt(area)/MM
    choices=[]
    seen=set()
    for density in (1.36,1.52,1.23,1.30,1.66,1.86,2.05):
        for style in range(3):
            check()
            aspect=(1.12,1.22,1.04)[style]
            if d.get("chief_version"):
                shape=d["intent"]["option"]["shape"]
                aspect={"horizontal":1.5,"vertical":1/1.5,"reverse":1/aspect,"compact":aspect}[shape]
            size=c["size"] or [ceil(side*sqrt(density*f))*MM+2*c["edge"] for f in (aspect,1/aspect)]
            if any(x>y for x,y in zip(size,c["max_size"])):continue
            if (tuple(size),style) in seen:continue
            seen.add((tuple(size),style))
            for decouple in ([False,True] if d.get("power",{}).get("loops") else [False]):
                p=pack(d,plan,size,style,decouple)
                if p and not any(q["id"]==p["id"] for q in choices):
                    choices.append(p)
                    if len(choices)>=limit:return choices
    return choices
