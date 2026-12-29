"""Connectivity-preserving pad coalescence and transactional local rerouting."""
from itertools import combinations
from time import monotonic
from .router import NoRoute
from .project import digest

def contacts(pads,groups):
    sets=[]
    for i,q in enumerate(pads):
        touching={i}
        for j,p in enumerate(pads[:i]):
            if p["ref"]!=q["ref"] or p["pin"]!=q["pin"]:continue
            if any(z in p["copper"] and s.intersection(p["copper"][z]).area>0 for z,s in q["copper"].items()):
                touching.add(j)
        others=[]
        for s in sets:
            if s&touching:touching.update(s)
            else:others.append(s)
        sets=[*others,touching]
    return [set().union(*(groups[i] for i in s)) for s in sets]

def escape_bank(d,p,allpads,step,protected,skip,exits):
    """Alternating inboard and outboard via escapes leave the outside of fine lead banks open."""
    from .router import Space
    from shapely import Point
    tracks=[]
    vias=[]
    result={}
    for q in allpads:
        r,n,k=q["ref"],q["net"],q["pin"]
        if not n or n in skip or n in protected or n in result or not k.isdecimal():continue
        if not d['items'][r]['fp'].startswith("Package_QFP:") or len(d['items'][r]['pins'])<32:continue
        if len(d['nets'][n])<2:continue
        x,y=q['x'],q['y']
        a,b,f,g=q['bbox']
        if min(f-a,g-b)>400000 or f-a==g-b:continue
        u,v=p["poses"][r][:2]
        dx,dy=((1 if x<u else -1),0) if f-a>g-b else (0,(1 if y<v else -1))
        if int(k)%2:dx,dy=-dx,-dy
        sp=Space(d,p,n,allpads,tracks+[t for t in exits if t[0]!=n and t[0] not in result],vias,step)
        if len(sp.faces)!=2 or sp.available()==0 or not sp.policy["via_allowed"]:continue
        start=(round(x/step),round(y/step),0)
        if not q['copper'][0].covers(Point(sp.xy(start))):continue
        for i in range(int((max(f-a,g-b)//2+500000)/step),1+int(2400000/step)):
            end=(start[0]+i*dx,start[1]+i*dy,0)
            if not sp.via(end) or not sp.free(start,end):continue
            t=[n,0,list(sp.xy(start)),list(sp.xy(end)),sp.width]
            hole=[n,t[3]]
            tracks.append(t)
            vias.append(hole)
            result[n]=(r,k,t,hole)
            break
    return result

def price(space,full,history):
    """Soft cost is used for probe paths only. The probe is never committed."""
    import numpy as np
    from .grid import raster
    w,h,hard,p=raster(space)
    _,_,all_mask,_=raster(full)
    layers=np.frombuffer(hard,dtype=np.uint8).reshape(3,h,w).copy()
    busy=np.frombuffer(all_mask,dtype=np.uint8).reshape(3,h,w)
    # Avoid paying to drill through a foreign conductor.
    if not getattr(full,"negotiate_vias",False):layers[2]=busy[2]
    cost=(busy[:2].astype(np.uint16)*52)
    if p:cost+=np.frombuffer(p,dtype=np.uint8).reshape(2,h,w)
    for z,index in enumerate(full.lines):
        for shape,margin,owner in index.rows:
            if owner not in history:continue
            key=shape,margin+10000,space.step
            if key not in space.cache:continue
            i,j,k,l,occupied=space.cache[key]
            cost[z,j:l,i:k][occupied]+=min(160,history[owner]*30)
    space.masks=w,h,layers.tobytes(),cost.clip(0,255).astype('uint8').tobytes()

def conflicts(full,probe,eligible):
    from shapely import LineString,Point
    losers=set()
    def check(index,line):
        for j in index.tree.query(line,predicate='dwithin',distance=index.margin+10000):
            shape,margin,owner=index.rows[j]
            if owner in eligible and shape.distance(line)<=margin+10000:losers.add(owner)
    for _,z,a,b,w in probe[0]:check(full.lines[z],LineString([a,b]))
    for _,pt in probe[1]:check(full.holes,Point(pt))
    return sorted(losers)

def negotiate(net,done,protected,draw,record,deadline):
    """Resolve congestion against the current frontier. Each real draw is hard.
    The entire chain is discarded on failure including timeouts."""
    from collections import Counter
    seed=done.copy()
    count=Counter()
    wait=[net]
    changes=[]
    used=set()
    record["chain"]=changes
    record["committed"]=False
    try:
        while wait and len(changes)<80:
            if monotonic()>deadline:raise TimeoutError("Chain deadline")
            target=wait.pop(0)
            try:
                draw(target)
                continue
            except NoRoute:pass
            eligible=set(done)-protected
            if not eligible:return False
            try:
                pulled=draw(target,(eligible,count))
                if not pulled or len(pulled)>5:return False
                for victim in pulled:
                    used.add(victim)
                    count[victim]+=1
                    del done[victim]
                if len(used)>24:return False
                changes.append([target,pulled])
                draw(target)
                wait.extend(pulled)
            except NoRoute:return False
        if wait or set(done)!=set(seed)|{net}:return False
        untouched=sorted(set(seed)-used)
        signature=digest({k:seed[k] for k in untouched})
        if signature!=digest({k:done[k] for k in untouched}):raise ValueError("Chain changed other copper")
        record.update(committed=True,preserved=signature)
        return True
    finally:
        if not record['committed']:
            done.clear()
            done.update(seed)

def repair(net,exc,done,protected,draw,log,deadline):
    hits=getattr(exc,"obstacles",{})
    ranked=sorted((n for n in hits if n in done),key=lambda n:(-hits[n],n))
    choices=[n for n in ranked if n not in protected][:5]
    event=dict(target=net,reason=str(exc),blockers={n:hits[n] for n in ranked[:10]},
               protected=[n for n in ranked if n in protected],trials=[])
    log.append(event)
    saved=done.copy()
    agenda=[(n,) for n in choices]+list(combinations(choices[:4],2))
    if len(choices)>=3:agenda.append(tuple(choices[:3]))
    seen=set()
    while agenda and len(seen)<24:
        group=agenda.pop(0)
        if group in seen:continue
        seen.add(group)
        if monotonic()>deadline:raise TimeoutError("Local reroute deadline")
        trial=dict(ripped=list(group),committed=False)
        event["trials"].append(trial)
        try:
            for x in group:del done[x]
            for x in (net,*group):draw(x)
            if set(done)!=set(saved)|{net}:raise ValueError("Lost routed net")
            keep=sorted(set(saved)-set(group))
            trial["preserved"]=digest({k:saved[k] for k in keep})
            if trial["preserved"]!=digest({k:done[k] for k in keep}):raise ValueError("Unrelated copper changed")
            trial["committed"]=True
            return True
        except NoRoute as failure:
            trial["failure"]=str(failure)
            # Follow a blocker discovered when reconnecting an earlier victim.
            if len(group)<5:
                more=getattr(failure,"obstacles",{})
                links=sorted((n for n in more if n in saved and n not in protected and n not in group),
                             key=lambda n:(-more[n],n))[:2]
                agenda.extend(group+(n,) for n in links)
                if len(group)>1:agenda.append(group[::-1])
        finally:
            if not trial["committed"]:
                done.clear()
                done.update(saved)
    return False
