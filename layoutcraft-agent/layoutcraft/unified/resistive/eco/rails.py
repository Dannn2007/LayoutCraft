"""Select variable widths with manufacturable clearances; verify the actual field separately."""
import numpy as np
from .geometry import *
from ..field import measure

def profile(t,space,cap,offset=True):
    n,z,w=t['net'],t['layer'],t['width']
    if w>=cap or t['locked']:return [t]
    a,c=np.array(t['a']),np.array(t['b'])
    size=max(abs(c-a))
    unit=(c-a)/size
    if not all(abs(u) in (0,1) for u in unit):return [t]
    side=np.array([-unit[1],unit[0]])
    def point(x,off=0):return (a+x*unit+off*side).round().astype(int).tolist()
    def room(u,v):
        width=space.width(n,z,sh.LineString([u,v]))
        return min(cap, int(width//10000)*10000)
    basic=max(w,room(a,c))
    out=[dict(t,width=basic)]
    if size<260000 or basic>=cap:return out
    L=math.hypot(*unit)
    k=max(2,round(size*L/175000))
    xx=np.linspace(0,size,k+1).round().astype(int)
    best=size/basic
    # One wide middle section, joined by two octilinear transitions if displaced.
    for sign in [0,-1,1] if offset else [0]:
        for off in ([0] if sign==0 else range(50000,min(451000,int(size*.45)),50000)):
            d=sign*off
            gaps=[room(point(x,d),point(y,d))for x,y in zip(xx,xx[1:])]
            need=w+2*off*L
            for i in range(k):
                if xx[i]<off or gaps[i]<need:continue
                width=cap
                for j in range(i+1,k+1):
                    if size-xx[j]<off:break
                    width=min(width,gaps[j-1])
                    if width<need or width<=basic:break
                    dist=xx[j]-xx[i]
                    if dist*L<180000:continue
                    value=(size-dist)/basic+dist/width+.04*(i>0)+.04*(j<k)
                    if value>=best:continue
                    u,v=point(xx[i],d),point(xx[j],d)
                    q,r=point(xx[i]-off),point(xx[j]+off)
                    chain=[point(0),q,u,v,r,point(size)]
                    cand=[]
                    for l,(x,y) in enumerate(zip(chain,chain[1:])):
                        if x==y:continue
                        new=width if l==2 else (basic if not off else max(w,min(width,room(x,y))))
                        if off and l in (1,3) and room(x,y)<new:break
                        cand.append(track(n,z,x,y,new))
                    else:
                        best=value;out=cand
    return out

def terms(b,p):
    nets={t['ref']+'.'+t['pin']:t['net']for t in b['pads']}
    return [(n,pair) for pair in p['feedback']+p['monitor'] if (n:=nets[pair[0]])in p['supply']]

def upgrade(b,o,p,limits,cap=950000):
    """Width options use the distribution of normalized DC losses on unflooded rails."""
    pairs=terms(b,p)
    r,mp=measure(b,dict(feedback=[t[1]for t in pairs]),50000,True)
    if any(not v for v in r.values()):raise ValueError('Disconnected supply')
    protected={key(t)for t in items(o)}
    weak={n:max(r['-'.join(k)]/limits['-'.join(k)] for u,k in pairs if u==n)for n in mp}
    space=Space(b,p)
    ans=[]
    for v in b['tracks']:
        n=v['net']
        if n not in mp or v['locked'] or key(v) in protected or weak[n]<=1:
            ans.append(v);continue
        m=mp[n]
        def volts(a):
            i,j=[round((q-m[k])/m['step'])for q,k in zip(a,'xy')]
            return {k:d[b['layers'].index(v['layer']),j,i]*1000 for k,d in m['pot'].items()}
        a,c=volts(v['a']),volts(v['b'])
        drops={k:abs(a[k]-c[k])for k in a if r[k]>limits[k]}
        value=max(drops.values(),default=0)
        if value<=.17:
            ans.append(v);continue
        # Only severe local drops justify displacing the track axis.
        high=any(u>.65 and r[k]>1.45*limits[k] for k,u in drops.items())
        limit=cap if high else 510000
        raw=[v]
        if high and v['length']>3000000 and v['a'][0]==v['b'][0]:
            obstacles=[u for u in b['vias']if u['net']!=n and geo(u).distance(geo(v))<800000]
            if obstacles:
                hole=min(obstacles,key=lambda u:(geo(u).distance(geo(v)),key(u)))
                mid=[v['a'][0],hole['at'][1]]
                if min(v['a'][1],v['b'][1])+450000<mid[1]<max(v['a'][1],v['b'][1])-450000:
                    raw=[track(n,v['layer'],x,y,v['width'])for x,y in [(v['a'],mid),(mid,v['b'])]]
        for t in raw:
            for w in profile(t,space,limit,high):
                if w['length']>480000:ans.extend(profile(w,space,limit,False))
                else:ans.append(w)
    return dict(b,tracks=ans)
