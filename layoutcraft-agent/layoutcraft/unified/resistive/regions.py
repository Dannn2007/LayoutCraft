"""Discover narrow shared fanout windows from an open pin and its neighbours."""
import math
from collections import defaultdict
from pathlib import Path
import numpy as np
from layoutcraft.patch_maze import shape

def detect(b,islands,profile,meta,step):
    names=meta['names'];pins=meta['pins'];inv={p[3]:(names.index(n)+1,i) for n in names for i,p in enumerate(pins[n])}
    face=set(profile['same_face']);rails=set(profile['supply']);g=profile['reference']
    parts={p['ref']:np.asarray(p['at'])*1e-6 for p in b['parts']}
    pads=defaultdict(list);opened=set();counts=defaultdict(set)
    for p in b['pads']:
        if not p['pin'] or p['net']not in names:continue
        counts[p['net']].add(islands[p['net']][p['id']]);pads[p['ref']].append(p)
    opened={n for n,c in counts.items() if len(c)>1}
    terminal=lambda t:t['ref']+'.'+t['pin']
    pos=lambda t:np.asarray(t['at'])*1.e-6
    regions=[]
    for ref,items in pads.items():
        for a in items:
            n=a['net'];key=terminal(a)
            if n not in opened or n in rails|face|{g} or key not in inv or len(items)<4:continue
            origin=pos(a);diff=origin-parts[ref];axis=int(abs(diff[1])>abs(diff[0]))
            if abs(diff[axis])<.5:continue
            norm=np.zeros(2);norm[axis]=np.sign(diff[axis]);tan=np.array([norm[1],-norm[0]])
            row=sorted([p for p in items if abs((pos(p)-origin)@norm)<.06],key=lambda p:float((pos(p)-origin)@tan))
            idx=row.index(a)
            if len(row)<3:continue
            neighbours=row[max(0,idx-2):idx]+row[idx+1:idx+3]
            spacing=min(math.dist(origin,pos(t)) for t in neighbours)
            if spacing<.2 or spacing>1.3:continue
            order=[];ends=[];tight=0
            for t in neighbours:
                m=t['net']
                if m==n or m in rails|{g} or m in order:continue
                pts=[(np.array(x[:2])*step+meta['off']) for x in pins[m]]
                if max(math.dist(x,origin)for x in pts)>max(8,spacing*14):continue
                order.append(m);ends.extend(pts);tight+=int(m in face)
            if len(order)<2:continue
            order.sort(key=lambda m:(m not in face,m))
            # A terminal trapped between short local nets and a one-face group has
            # fewer legal escape angles than an ordinary bus pin.
            radius=max(np.linalg.norm(x-origin)for x in ends)
            dg=[(i,q[3]) for i,q in enumerate(pins.get(g,[])) if
                .25<(np.array(q[:2])*step+meta['off']-origin)@norm<radius+spacing and
                abs((np.array(q[:2])*step+meta['off']-origin)@tan)<=max(2.6,5*spacing)]
            dg.sort(key=lambda p:(-len(pads[p[1].rsplit('.',1)[0]]),p[1]))
            score=4*tight+2*int(len(pins[n])>=3)+len(order)+sum(m in opened for m in order)
            points=np.array(ends+[origin]);lo=points.min(0)-max(1.3,spacing*3);hi=points.max(0)+max(1.3,spacing*3)
            regions.append(dict(score=score,anchor=key,net=n,group=order,opened=[x for x in [n]+order if x in opened],
                origin=origin.tolist(),normal=norm.tolist(),spacing=round(spacing,4),grounds=dg,
                bounds=[lo.tolist(),hi.tolist()],centerline=round(float(np.median([(x-origin)@norm for x in ends if (x-origin)@norm>0]) if any((x-origin)@norm>0 for x in ends) else spacing),4)))
    return sorted(regions,key=lambda x:(-x['score'],x['anchor']))

def tile(path,meta,region,profile):
    g=profile['reference'];ns=meta['names'];pins=meta['pins']
    k=region['net'];head=ns.index(k)+1;pin=next(i for i,t in enumerate(pins[k]) if t[3]==region['anchor'])
    bounds=np.rint((np.array(region['bounds'])-meta['off'])/meta['pitch']).astype(int).clip(1,meta['W']-2)
    with open(path/'tile','w')as f:
        print(*bounds.ravel(),head,pin,file=f)
        for n in region['group']:print(ns.index(n)+1,0,file=f)
        if len(region['grounds'])>=2:print(ns.index(g)+1,len(region['grounds']),*[p[0]for p in region['grounds']],file=f)
    with open(path/'port','w')as f:print(*region['normal'],region['spacing'],region['centerline'],file=f)

