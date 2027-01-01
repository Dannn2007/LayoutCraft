"""Repair high-resistance paths without changing outline, rules or zone definitions."""
import shapely as sh
import numpy as np
from layoutcraft.patch_maze import shape
from .field import measure

def widen(b,pol,defects=()):
    remove=[];add=[];ground=pol['reference'];freeze=set(pol['preserve'])
    def line(t):return sh.LineString([t['a'],t['b']])
    for z in b['layers']:
        obs=[];nets=[];rads=[]
        def push(n,g,r):
            nets.append(n);obs.append(g);rads.append(r)
        for pad in b['pads']:
            if pad['shapes'].get(z):push(pad['net'],shape(pad['shapes'][z]),1500)
            if pad['drill'][0]:push(pad['net'],sh.Point(pad['at']),max(pad['drill'])/2+200000)
        for v in b['vias']:push(v['net'],sh.Point(v['at']),max(v['width']/2,v['drill']/2+200000))
        for t in b['planes']:
            if t['layer']==z and t['net']in freeze:push(t['net'],shape(t['polygons']),20000)
        for t in b['keepouts']:
            if t['layer']==z and t['tracks']:push('!',shape(t['polygons']),0)
        push('',shape(b['outline']).boundary,220000)
        jobs=[]
        for t in b['tracks']:
            if t['layer']!=z:continue
            n=t['net']
            if t['id']in defects and not t['locked'] and n not in freeze and t['length']<150000:
                remove.append(t['id']);continue
            if n==ground and not t['locked'] and not t['arc']:jobs.append((t,len(nets)))
            push(n,line(t),t['width']/2)
        idx=sh.STRtree(obs)
        for t,i in jobs:
            g=obs[i]
            room=min((g.distance(obs[k])-rads[k]-131000 for k in idx.query(g,predicate='dwithin',distance=2000000)if nets[k]!=ground),default=1000000)
            target=next((v for v in [600000,500000,400000,350000,300000,260000,225000,200000,175000,150000] if room*2>=v and v>t['width']),0)
            if not target:continue
            remove.append(t['id']);add.append(dict(net=ground,width=target,a=t['a'],b=t['b'],layer=z))
    return dict(remove=remove,add=add)

def stitch(b,pol,limits,limit=14):
    """Prefer legal parallel returns where unit-current trials see large layer voltage gaps."""
    r,m=measure(b,pol,50000,True)
    n=pol['reference'];data=m[n];H,W=data['risk'].shape[1:]
    xs=data['x']+np.arange(W)*data['step'];ys=data['y']+np.arange(H)*data['step']
    obs=[]
    for p in b['pads']:
        for g in p['shapes'].values():
            if g:obs.append(shape(g).buffer(493000 if p['net']!=n else 325000))
        if p['drill'][0]:obs.append(sh.Point(p['at']).buffer(max(p['drill'])/2+660000))
    for t in b['tracks']:
        if t['net']!=n:obs.append(sh.LineString([t['a'],t['b']]).buffer(t['width']/2+493000))
    for t in b['vias']:obs.append(sh.Point(t['at']).buffer(max(t['drill']/2+660000,t['width']/2+493000)))
    for k in b['keepouts']:
        if k['vias']:obs.append(shape(k['polygons']).buffer(305000))
    for k in b['planes']:
        if k['net']!=n:obs.append(shape(k['polygons']).buffer(515000))
    region=shape(b['outline']).buffer(-650000)-sh.union_all(obs);sh.prepare(region)
    y,x=np.where(sh.intersects_xy(region,xs,ys[:,None]));u=xs[x];v=ys[y]
    out=[];scores=[]
    def add(i,category):
        out.append(dict(at=[int(u[i]),int(v[i])],net=n,width=560000,drill=300000))
        scores.append(category)
        return np.hypot(u-u[i],v-v[i])
    val=np.zeros(len(u))
    for key,volt in data['pot'].items():
        if not limits.get(key):continue
        gap=np.nan_to_num(volt[0,y,x]-volt[1,y,x])*1000
        # Derivative of effective resistance w.r.t. cross-layer conductance is -gap**2.
        val+=gap**2/limits[key]**2 * max(.08,r[key]/limits[key]-1)
    for _ in range(limit):
        if not len(val) or val.max()<.00012:break
        j=val.argmax();dist=add(j,float(val[j]))
        val*=np.where(dist<900000,0,np.minimum(1,(dist/3e6)**3))
    return r,dict(vias=out,scores=scores)

