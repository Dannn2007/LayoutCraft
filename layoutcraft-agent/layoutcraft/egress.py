"""Fine pitch escape reservations and transactional congestion negotiation."""
from collections import Counter
from math import dist
from time import monotonic
from .project import digest,MM
from .router import NoRoute,Space

def lead(d,p,q):
    """Only peripheral, elongated front pads. Do not guess BGA or centre-pad axes."""
    r=q["ref"]
    n=q["net"]
    item=d["items"][r]
    if (not n or len(d["nets"].get(n,()))<2 or q["through"] or 0 not in q["copper"]
        or len(item["pins"])<16 or not item["fp"].startswith(("Package_QFP:","Package_DFN_QFN:"))):return
    a,b,c,e=q["bbox"]
    dx,dy=c-a,e-b
    if min(dx,dy)>450000 or abs(dx-dy)<100000:return
    u,v=p["poses"][r][:2]
    x,y=q["x"],q["y"]
    if dx>dy and abs(x-u)>dx//2:return ((1 if x>u else -1),0,dx//2)
    if dy>dx and abs(y-v)>dy//2:return (0,(1 if y>v else -1),dy//2)

def ports(sp,q,axis):
    """Enumerate a straight neck then legal drill sites, in both directions."""
    if not axis or 0 not in sp.faces:return []
    try:start=next(x for x in sorted(sp.terminals(q)) if x[2]==0)
    except (NoRoute,StopIteration):return []
    dx,dy,reach=axis
    drill=sp.policy["via_allowed"] and sp.available()!=0 and 1 in sp.faces
    viable=[]
    for sign in (1,-1):
        stop=(reach+sp.radius+sp.policy["pad_gap"]+100000+sp.step-1)//sp.step
        for i in range(max(1,(reach+sp.width//2+sp.policy["track_gap"])//sp.step),stop+1+MM//sp.step):
            end=(start[0]+i*sign*dx,start[1]+i*sign*dy,0)
            if not sp.free(start,end):break
            if drill and sp.via(end):
                viable.append((sign,start,end))
                break
    return viable

def reserve(d,p,pp,step,protected,skip,exits,mode,deadline):
    """Assign scarce launches first. A missing launch never proves a net impossible."""
    queue=[]
    for q in pp:
        n=q["net"]
        if n in protected or n in skip:continue
        sparse=mode in (4,5)
        if sparse and (not q["pin"].isdecimal() or int(q["pin"])%2!=mode-4):continue
        axis=lead(d,p,q)
        if not axis:continue
        if monotonic()>=deadline:raise TimeoutError("Escape budget")
        sp=Space(d,p,n,pp,[t for t in exits if t[0]!=n],[],step)
        options=[t for t in ports(sp,q,axis) if not sparse or t[0]<0]
        targets=[(s["x"],s["y"]) for s in pp if s["net"]==n and s["ref"]!=q["ref"]]
        if not targets:continue
        def score(t):
            sign,start,end=t
            length=min(dist(sp.xy(end),pt) for pt in targets)
            parity=int(q["pin"])%2 if q["pin"].isdecimal() else 0
            if mode in (0,1):return (sign!=(1 if parity!=mode else -1),length)
            return (length+(0 if sign>0 else MM),sign)
        queue.append((len(options),n,q,axis,sorted(options,key=score)))
    bank={}
    for _,n,q,axis,options in sorted(queue,key=lambda t:(t[0],t[1],t[2]["ref"],t[2]["pin"])):
        if not options or n in bank:continue
        if monotonic()>=deadline:raise TimeoutError("Escape budget")
        sp=Space(d,p,n,pp,[t for t in exits if t[0]!=n and t[0] not in bank]+[s[2] for s in bank.values()],
                 [s[3] for s in bank.values()],step)
        actual={x[0]:x for x in ports(sp,q,axis)}
        for sign,_,_ in options:
            if sign not in actual:continue
            _,start,end=actual[sign]
            tip=list(sp.xy(end))
            bank[n]=(q["ref"],q["pin"],[n,0,list(sp.xy(start)),tip,sp.width],[n,tip])
            break
    return bank

def corridor(space,paths):
    """Penalize reoccupying the previous conflict while preserving every hard mask."""
    import numpy as np
    import shapely as sh
    from .grid import raster
    w,h,hard,cost=space.masks if hasattr(space,"masks") else raster(space)
    price=np.frombuffer(cost,dtype="uint8").reshape(2,h,w).copy() if cost else np.zeros((2,h,w),dtype="uint8")
    for z,a,b,r in paths[-32:]:
        area=sh.LineString([a,b]).buffer(r) if a!=b else sh.Point(a).buffer(r)
        x,y,u,v=area.bounds
        i,j=max(0,int(x//space.step)),max(0,int(y//space.step))
        k,l=min(w,int(u//space.step)+1),min(h,int(v//space.step)+1)
        if i>=k or j>=l:continue
        hit=sh.intersects_xy(area,np.arange(i,k)*space.step,np.arange(j,l)[:,None]*space.step)
        rect=price[z,j:l,i:k]
        rect[hit]=np.minimum(rect[hit].astype("uint16")+24,255)
    space.masks=w,h,hard,price.tobytes()

def conflicts(space,wire,eligible,history):
    """Attribute the probe path to actual intersecting copper, not the entire flood."""
    from shapely import Point,LineString
    victims=set()
    def visit(idx,geom,faces,a,b):
        for i in sorted(idx.tree.query(geom,predicate="dwithin",distance=idx.margin+10000)):
            shape,margin,n=idx.rows[i]
            if n not in eligible or geom.distance(shape)>margin+10000:continue
            victims.add(n)
            # Only the victim should yield this section, not the net needing it.
            for z in faces:history.setdefault(n,[]).append((z,a,b,margin+space.step))
    for _,z,a,b,_ in wire[0]:visit(space.lines[z],LineString([a,b]),[z],a,b)
    for _,a in wire[1]:visit(space.holes,Point(a),[0,1],a,a)
    return sorted(victims)

def negotiate(target,done,protected,draw,log,deadline,limit=20):
    """Private reroute of the probe's conflict set. No outside net may change."""
    from copy import deepcopy
    saved=deepcopy(done)
    record=dict(target=target,method="path_conflicts",committed=False,chain=[])
    log.append(record)
    history={}
    used=set()
    waits=[target]
    visits=Counter()
    try:
        for _ in range(limit):
            if not waits:break
            if monotonic()>=deadline:raise TimeoutError("Local negotiation budget")
            n=waits.pop(0)
            movable=set(done)-protected
            if not movable:return False
            # Probe geometry identifies blockers. Discard it and route on hard geometry.
            victims=draw(n,(movable,visits),pressure=history)
            if not victims or len(victims)>5 or not set(victims)<=movable:return False
            used.update(victims)
            if len(used)>10:return False
            record["chain"].append([n,victims])
            for k in victims:
                visits[k]+=1
                del done[k]
            draw(n,pressure=history)
            for k in victims:
                try:draw(k,pressure=history)
                except NoRoute:waits.append(k)
        if waits or set(done)!=set(saved)|{target}:return False
        if monotonic()>=deadline:raise TimeoutError("Local negotiation budget")
        keep=sorted(set(saved)-used)
        before=digest({k:saved[k] for k in keep})
        if before!=digest({k:done[k] for k in keep}):raise ValueError("Unrelated copper changed")
        record.update(committed=True,preserved=before,ripped=sorted(used-{target}),unchanged=len(keep))
        return True
    except NoRoute as exc:
        record["failure"]=str(exc)
        return False
    finally:
        if not record["committed"]:
            done.clear()
            done.update(saved)

