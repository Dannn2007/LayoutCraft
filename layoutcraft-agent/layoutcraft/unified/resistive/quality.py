"""Inspect the physical trace graph. Branches and vias split a centreline chain."""
from collections import defaultdict
import math
import shapely as sh
from layoutcraft.patch_maze import shape

def kinks(b,original,pol):
    old={t['id']for t in original['tracks']};jobs=defaultdict(list)
    for t in b['tracks']:
        if t['id']not in old:jobs[t['net'],t['layer']].append(t)
    vias={(t['net'],tuple(t['at']))for t in b['vias']}
    defects=[];count=0
    for (n,z),ts in jobs.items():
        adj=defaultdict(list)
        for i,t in enumerate(ts):
            for k in ['a','b']:adj[tuple(t[k])].append(i)
        anchors={a for a in adj if len(adj[a])!=2 or (n,a)in vias}
        pads=[shape(p['shapes'][z]) for p in b['pads'] if p['net']==n and p['shapes'].get(z)]
        seen=set()
        for start in sorted(anchors):
            for i in adj[start]:
                points=[start]
                while i not in seen:
                    seen.add(i);t=ts[i]
                    x=tuple(t['a'])if tuple(t['b'])==points[-1]else tuple(t['b'])
                    points.append(x)
                    if x in anchors:break
                    i=next(k for k in adj[x]if k!=i)
                if len(points)<4:continue
                # Count short alternating turns, excluding the inside of a pad.
                turns=[]
                for a,c,d in zip(points,points[1:],points[2:]):
                    u=(c[0]-a[0],c[1]-a[1]);v=(d[0]-c[0],d[1]-c[1])
                    cross=u[0]*v[1]-u[1]*v[0]
                    if abs(cross)<.1*math.hypot(*u)*math.hypot(*v):continue
                    if any(g.covers(sh.Point(c)) for g in pads):continue
                    turns.append((c,1 if cross>0 else -1))
                chain=[]
                for pt,s in turns:
                    if chain and math.dist(pt,chain[-1][0])>230000:chain=[]
                    chain.append((pt,s))
                    if len(chain)>=2 and chain[-2][1]!=s:count+=1
                    if len(chain)>=4 and sum(a[1]!=c[1]for a,c in zip(chain,chain[1:]))>=2:
                        defects.append(dict(net=n,layer=z,path=[a for a,_ in chain]));chain=[]
    return dict(short_alternations=count,clusters=defects)

