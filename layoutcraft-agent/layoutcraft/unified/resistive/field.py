"""DC transfer on the same model as the project benchmark. Current maps feed search."""
from collections import defaultdict
import math, json, sys
from pathlib import Path
import numpy as np
from scipy import sparse
from scipy.sparse.linalg import factorized
from layoutcraft import power_metrics as m
from layoutcraft.patch_maze import shape

def measure(b,policy,step=50000,field=False):
    grid=m.STEP
    try:
        m.STEP=step
        return solve(b,policy,field)
    finally:
        m.STEP=grid

def solve(b,policy,field):
    metal=m.Metal(b,{})
    rho=1.724e-8*(1+.00393*5)
    sheet=rho/35e-6
    via=rho*.0016/(math.pi*.0003*.00002)
    sets=defaultdict(list)
    for p,q in policy['feedback']+policy.get('monitor',[]):
        def net(r):
            names={t['net']for t in metal.pins[tuple(r.rsplit('.',1))]}
            if len(names)!=1:raise ValueError('Missing or ambiguous terminal '+r)
            return names.pop()
        if net(p)!=net(q):raise ValueError('Terminals on different nets')
        sets[net(p)].append((p,q))
    rect=[int(x)for x in shape(b['outline']).bounds]
    out={};maps={}
    for n,tests in sets.items():
        g=m.Network(metal,n,rect,diagonal=False)
        A=g.graph.copy();A.data=np.where(A.data<.5,1/via,1/sheet)
        A=A+A.T;_,components=sparse.csgraph.connected_components(A,directed=False)
        def nodes(t):
            return sorted({k for pad in metal.pins[tuple(t.rsplit('.',1))]for face in pad['shapes']if (k:=g.point(face,pad['at']))>=0})
        L=sparse.csgraph.laplacian(A).tocsc()
        groups=defaultdict(list)
        for p,q in tests:
            a,c=nodes(p),nodes(q);key=p+'-'+q
            if not a or not c or len(set(components[a+c]))!=1:
                out[key]=None;continue
            groups[components[a[0]]].append((p,q,a,c,key))
        for lab,items in groups.items():
            mask=components==lab;mask[items[0][2][0]]=False
            lu=factorized(L[mask][:,mask])
            y=np.zeros(len(mask));rhs=np.zeros(len(mask))
            for p,q,a,c,key in items:
                rhs[:]=0;rhs[a]+=1./len(a);rhs[c]-=1./len(c)
                y[mask]=lu(rhs[mask])
                R=float(y[a].mean()-y[c].mean())
                if R<=0:raise ValueError("Degenerate feedback terminals")
                out[key]=round(R*1000,7)
                if not field or [p,q] not in policy['feedback']:continue
                # Local fraction of dissipation per cell. A ranking heuristic only.
                if n not in maps:
                    maps[n]=dict(x=g.x0*m.STEP,y=g.y0*m.STEP,step=m.STEP,
                                 risk=np.zeros((2,*next(iter(g.ids.values())).shape)),pot={})
                data=maps[n];pot=np.zeros_like(data['risk'])
                for z,face in enumerate(b['layers']):
                    if face not in g.ids:continue
                    ids=g.ids[face];v=np.where(ids>=0,y[ids],0.)
                    pot[z]=np.where((ids>=0)&(components[ids]==lab),v,np.nan)
                    e=np.zeros_like(v)
                    for axis in range(2):
                        e1=np.swapaxes(e,0,axis);vv=np.swapaxes(v,0,axis);ii=np.swapaxes(ids,0,axis)
                        f=np.diff(vv,axis=0)**2*((ii[1:]>=0)&(ii[:-1]>=0))/(2*sheet*R)
                        e1[1:]+=f;e1[:-1]+=f
                    data['risk'][z]+=e
                data['pot'][key]=pot
            del lu
    return out,maps

if __name__=='__main__':
    d=Path(sys.argv[1]);b=json.load(open(d/'board.json'));p=json.load(open(sys.argv[2]))
    for step in (50000,40000):
        out,maps=measure(b,p,step,step==50000)
        (d/f'r{step}.json').write_text(json.dumps(out,indent=1))
        for n,t in maps.items():
            if n==p['reference']:np.savez_compressed(d/'reference.npz',**t)
        print(step,out,flush=True)

