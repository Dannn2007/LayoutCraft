from layoutcraft.patch_maze import shape
import shapely as sh
import numpy as np, math

def strap(b,ref,fixed,locked,anchors,merged):
    """Link a hot pair of layer transitions across a fixed power barrier.
    Search a free lane, checking both endpoints and the thermal pad tap."""
    taps=[p['at'] for p in b['pads']if p['ref']+'.'+p['pin']in merged and p['drill'][0]]
    if not taps:return [],[]
    hubs=[v for v in anchors if min(math.dist(v,p) for p in taps)<4.5e6]
    hubs.sort()
    actual={tuple(v['at'])for v in b['vias']if v['id']in fixed and v['net']==ref}
    remote=sorted(v for v in anchors if v not in hubs and v in actual)
    if not hubs or not remote:return [],[]
    a,d=min(((a,d)for a in remote for d in hubs),key=lambda t:math.dist(*t))
    # The contact at the far end may move along the pad row toward an EP hole.
    if abs(d[0]-a[0])<abs(d[1]-a[1]):return [],[]
    sign=1 if d[0]>a[0]else -1
    ground=ref;w=260000
    obs=[[],[]];holes=[]
    def push(n,g,z,r):
        if n!=ref:obs[z].append(g.buffer(r+133000+w/2))
        if n!=ref:holes.append(g.buffer(r+485000))
    for p in b['pads']:
        for z,f in enumerate(b['layers']):
            if f in p['shapes']:
                g=shape(p['shapes'][f]);push(p['net'],g,z,0)
                if p['net']==ref:holes.append(g.buffer(313000))
        if p['drill'][0]:holes.append(sh.Point(p['at']).buffer(max(p['drill'])/2+657000))
    for t in b['tracks']+b['vias']:
        if t['id']not in fixed and t['net']not in locked:continue
        if 'at'in t:
            for z in range(2):push(t['net'],sh.Point(t['at']),z,max(t['drill']/2+200000,t['width']/2))
            holes.append(sh.Point(t['at']).buffer(810000))
        else:push(t['net'],sh.LineString([t['a'],t['b']]),b['layers'].index(t['layer']),t['width']/2)
    for t in b['planes']:
        if t['net'] in locked:push(t['net'],shape(t['polygons']),b['layers'].index(t['layer']),28000)
    for t in b['keepouts']:
        if t['vias']:holes.append(shape(t['polygons']).buffer(310000))
        if t['tracks']:obs[b['layers'].index(t['layer'])].append(shape(t['polygons']).buffer(w/2))
    for i in range(2):obs[i]=sh.union_all(obs[i]);sh.prepare(obs[i])
    holes=sh.union_all(holes);sh.prepare(holes)
    # Prefer the outside of the row, to preserve the interior escapes.
    goal=[tuple(p) for p in taps if math.dist(d,p)<4.7e6]
    choice=[]
    for t in goal:
        for dy in range(-6,8):
            q=(t[0],d[1]+dy*50000)
            if math.dist(d,q)>1.8e6 or holes.intersects(sh.Point(q)) or obs[1].intersects(sh.LineString([q,t])):continue
            for i in range(-22,32):
                y=d[1]+i*50000
                # 45 degree entry and exit.
                delta=min(420000,abs(a[1]-y))
                k=(a[0]+sign*delta,y);j=(q[0]-sign*abs(y-q[1]),y)
                l=(a[0],y+int(math.copysign(delta,a[1]-y)))
                seq=[a,l,k,j,q]
                seq=[p for i,p in enumerate(seq)if not i or p!=seq[i-1]]
                g=sh.LineString(seq)
                if obs[0].intersects(g) or not g.is_simple:continue
                score=abs(i+9)*300000+abs(dy)*60000 -sign*(q[0]-d[0])
                choice.append((score,seq,t))
    if not choice:return [],[]
    _,seq,t=min(choice)
    legs=[dict(a=x,b=y,net=ref,layer='F.Cu',width=w)for x,y in zip(seq,seq[1:])]
    legs.append(dict(a=seq[-1],b=t,net=ref,layer='B.Cu',width=w))
    return legs,[dict(at=seq[-1],net=ref,width=560000,drill=300000)]
