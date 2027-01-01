"""Screen front-side phase pours. Unit square lattice, equipotential pads on each port."""
from grid import profile,shape,sh,np,json,sys,Path
from scipy import sparse as sp
from scipy.sparse.linalg import spsolve
from scipy.sparse.csgraph import connected_components
import math,hashlib
from shapely.geometry import LineString
g=json.load(open('blank.json'))
def sheet(region,source,load,step):
    a,b,c,d=region.bounds
    x=(np.arange(math.floor(a/step),math.ceil(c/step))+.5)*step
    y=(np.arange(math.floor(b/step),math.ceil(d/step))+.5)*step
    mask=sh.intersects_xy(region,x[None,:],y[:,None])
    ids=np.full(mask.shape,-1,int)
    ids[mask]=np.arange(mask.sum())
    u=np.r_[ids[:,:-1].ravel(),ids[:-1].ravel()]
    v=np.r_[ids[:,1:].ravel(),ids[1:].ravel()]
    keep=(u!=-1)&(v!=-1)
    u,v=u[keep],v[keep]
    A=sp.coo_matrix((np.ones(len(u)),(u,v)),shape=(mask.sum(),)*2).tocsr()
    A=A+A.T
    L=sp.diags(np.asarray(A.sum(axis=1)).ravel())-A
    _,label=connected_components(A)
    yy,xx=np.nonzero(mask)
    src=sh.intersects_xy(source,x[xx],y[yy])
    sink=sh.intersects_xy(load,x[xx],y[yy])
    shared=np.intersect1d(label[src],label[sink])
    if not len(shared):return None
    free=np.isin(label,shared)&~(src|sink)
    V=src.astype(float)
    V[free]=spsolve(L[free,:][:,free],-(L@V)[free])
    I=L@V
    watts=((V[u]-V[v])**2).sum()
    assert np.max(abs(I[free]))<1e-9 and abs(I[src].sum()-watts)<1e-7 and abs(-I[sink].sum()-watts)<1e-7
    # Dirichlet lower bound and Thomson upper bound on this finite lattice.
    # Correct the approximate potential flow to conserve current at free nodes
    # by distributing signed divergence back along a multi-source BFS forest.
    from scipy.sparse.csgraph import breadth_first_order
    root=A.shape[0]
    ports=sp.csr_matrix((src|sink).astype(float).reshape(-1,1))
    augmented=sp.bmat([[A,ports],[ports.T,None]],format="csr")
    order,pred=breadth_first_order(augmented,root,directed=False)
    parent=pred[:-1]
    corr=np.zeros_like(V)
    for j in order[:0:-1]:
        if free[j]:
            corr[j]=-I[j]
            I[parent[j]]+=I[j]
    flow=V[u]-V[v]+np.where(parent[u]==v,corr[u],0)-np.where(parent[v]==u,corr[v],0)
    residual=np.bincount(u,flow,len(V))-np.bincount(v,flow,len(V))
    amps=residual[src].sum()
    assert amps>0 and np.max(abs(residual[free]))<1e-9
    lo=1/watts;hi=float(flow@flow)/(amps*amps)
    assert hi>=lo-1e-8 and hi-lo<1e-6
    return dict(lower=float(lo),upper=hi,residual=float(np.max(abs(residual[free]))))
cache={}
def check(folder):
    v=json.loads((folder/'check-copper.json').read_text())
    ans={}
    for name,l,pg in v['pours']:
        if name not in profile['phases'] or l!=0:continue
        pads=[(ref,shape(poly)) for k,ll,n,ref,poly in g['items'] if k=='pad' and ll==l and n==name]
        s=sh.union_all([p for ref,p in pads if ref.startswith(profile['driver']+'.')])
        t=sh.union_all([p for ref,p in pads if not ref.startswith(profile['driver']+'.')])
        z=shape(pg)
        conduct=sh.union_all([s,t,z]+[LineString([a,b]).buffer(w/2) for layer,a,b,w,h in v['tracks'].get(name,[]) if layer==0])
        key=hashlib.sha256(conduct.normalize().wkb+s.wkb+t.wkb).hexdigest()
        if key not in cache:
            r25,r20=sheet(conduct,s,t,.025),sheet(conduct,s,t,.020)
            cache[key]=dict(area=round(z.area,5),hash=key,R025=r25 and r25["upper"],
                R020=r20 and r20["upper"],bounds={"025":r25,"020":r20})
        ans[name[-1]]=cache[key]
    assert len(ans)==3
    (folder/'phase.json').write_text(json.dumps(ans,indent=2))
    print(folder,*[ans[p]['R020'] for p in 'ABC'],flush=True)
for folder in sys.argv[1:]:check(Path(folder))
