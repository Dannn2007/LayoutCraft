"""Project reference-current sensitivity onto clearance masks, then request tree terminals."""
from pathlib import Path
from collections import Counter,defaultdict
import numpy as np, json,math
from scipy.ndimage import gaussian_filter,maximum_filter

def weights(d,m,rf,policy):
    n=m['W'];pitch=m['pitch'];w=rf['risk']
    x=np.rint(((m['off'][0]+np.arange(n)*pitch)*1e6-rf['x'])/rf['step']).astype(int)
    y=np.rint(((m['off'][1]+np.arange(n)*pitch)*1e6-rf['y'])/rf['step']).astype(int)
    v=gaussian_filter(w,(0,2,2),mode='constant')
    idx=np.ix_(np.arange(2),np.clip(y,0,w.shape[1]-1),np.clip(x,0,w.shape[2]-1))
    # A via can erase copper and restrict the paths on both layers.
    narrow=maximum_filter(v,(1,9,9))[idx]
    through=maximum_filter(v.sum(0),21)[np.ix_(idx[1].ravel(),idx[2].ravel())]
    risk=np.concatenate([narrow,through[None]])
    np.rint(100*np.log1p(risk*1e5)).astype(np.int16).tofile(d/'risk.bin')
    (d/'ground').write_text(str(m['names'].index(policy['reference'])+1))

def branches(d,m,regions,policy,active=True):
    path=d/'branches';path.write_text('')
    g=policy['reference'];p=m['pins'].get(g,[])
    if not p or not active or not regions or len(regions[0]['grounds'])<2:return
    # Seek the ground hub with most monitored paths and a line of bypass taps.
    counts=Counter(t for pair in policy.get('monitor',[]) for t in pair)
    hub=max(range(len(p)),key=lambda i:counts[p[i][3]] if p[i][2]==3 else -1)
    if counts[p[hub][3]]<2:return
    targets={t for pair in policy['monitor']if p[hub][3]in pair for t in pair}
    caps=[i for i,q in enumerate(p)if q[3]in targets and q[3].upper().startswith('C') and q[2]==1]
    if not caps:return
    spacing=regions[0]['spacing'];pitch=m['pitch'];clusters=[]
    for axis in range(2):
        for c in caps:
            line=[i for i in caps if abs(p[i][axis]-p[c][axis])<2 and abs(p[i][1-axis]-p[c][1-axis])*pitch<10*spacing]
            if len(line)>=3:clusters.append((len(line),axis,line))
    requests=[(-1,hub)]
    if clusters:
        _,axis,line=max(clusters,key=lambda x:x[0])
        pin=min(line,key=lambda i:math.dist(p[hub][:2],p[i][:2]))
        requests.append((hub,pin))
    anchor=np.array(regions[0]['origin'])
    caps=[i for i in caps if i not in {j for j,_ in regions[0]['grounds']} and not any(i in q for q in requests)]
    near=min(caps or [hub],key=lambda i:math.dist(np.array(p[i][:2])*pitch+m['off'],anchor))
    if near not in [r[1]for r in requests]:requests.append((-1,near))
    with path.open('w') as f:
        for k,l in requests:
            delta=np.subtract(p[k][:2],p[l][:2])
            axis=int(abs(delta[1])>abs(delta[0]))
            # constrain a via to the target's side of the shared escape channel
            if k>=0 and clusters:axis=clusters[0][1]
            print(m['names'].index(g)+1,k,l,axis,1 if delta[axis]>=0 else -1,file=f)

