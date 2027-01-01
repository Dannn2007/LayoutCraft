"""Independent route witnesses: spatial checks and explicit edge connectivity, no C++ imports."""
import sys, json, subprocess
from pathlib import Path
from grid import profile,convert
def read(p): return json.loads(Path(p).read_text())


from scipy.spatial import cKDTree
import numpy as np,itertools,hashlib,csv
from collections import defaultdict
assert __debug__
pins=read('pins.json'); frame=read('frame.json'); W=frame['w']; N=W*frame['h']
names=['']+[a[0] for a in pins]
fixed=np.fromfile('fixed.bin',dtype=np.int16)
assert len(fixed)==3*N
pt=lambda u: (u%W,(u%N)//W)
def paths(d):
 out=defaultdict(list)
 for s in (d/'paths.txt').read_text().splitlines():
  i,*P=map(int,s.split())
  out[i].append(P)
 return out
def verify(i,P):
 adj=defaultdict(set); via=set();ends=[]
 for _,x,y,l in pins[i-1][1]:
  for j in range(2):
   if (1<<j)&l:ends.append(y*W+x+j*N)
  if l==3:
   a=y*W+x
   adj[a].add(a+N);adj[a+N].add(a)
 for p in P:
  for a,b in zip(p,p[1:]):
   assert 0<=a<2*N and 0<=b<2*N
   if a//N!=b//N:
    assert abs(a-b)==N and (a%N) not in via
    via.add(a%N)
   else:assert max(abs(x-y) for x,y in zip(pt(a),pt(b)))==1
   adj[a].add(b);adj[b].add(a)
 visited=set();q=ends[:1]
 while q:
  u=q.pop()
  if u not in visited:visited.add(u);q.extend(adj[u]-visited)
 assert set(ends)<=visited and set(adj)<=visited,(i,'disconnected')
 assert all(fixed[a] in (0,i) for a in visited) and all(fixed[a+2*N] in (0,i) for a in via)
 assert all(sum((x-y)**2 for x,y in zip(pt(a),pt(b)))>=256 for a,b in itertools.combinations(via,2))
 S=[[pt(a) for a in visited if a//N==l] for l in [0,1]]+[list(map(pt,via))]
 return [cKDTree(t) if t else None for t in S]
def clear(geometry):
 routes=geometry
 for i,j in itertools.combinations(routes,2):
  for l,h in itertools.product(range(3),repeat=2):
   if {l,h}=={0,1}:continue
   a,b=geometry[i][l],geometry[j][h]
   if a is None or b is None:continue
   radius=256 if l==h==2 else 122 if 2 in (l,h) else 47
   dist=min(a.query(b.data)[0])
   assert round(dist*dist)>radius,(i,j,l,h,dist)
 return True
def geometry(d):
 R=paths(d)
 for i in R:
  if names[i] in profile['top_only']:assert all(u<N for path in R[i] for u in path)
 return {i:verify(i,P) for i,P in R.items()}
def digest(d):
 R=paths(d)
 return hashlib.sha256(json.dumps(R,sort_keys=True).encode()).hexdigest()

def owners(geo):
    # Repaint independently of the C++ owner index.
    own=np.zeros(3*N,dtype=np.int64)
    offsets={r:np.array([dx+W*dy for dx in range(-16,17) for dy in range(-16,17)
                         if dx*dx+dy*dy<=r]) for r in (47,122,256)}
    for i,trees in geo.items():
        for l,tree in enumerate(trees):
            if tree is None:continue
            u=(tree.data[:,0]+W*tree.data[:,1]).astype(int)
            for a in range(3):
                if {a,l}=={0,1}:continue
                r=256 if a==l==2 else 122 if 2 in (a,l) else 47
                allsites=(a*N+u[:,None]+offsets[r]).ravel()
                own[allsites[(allsites>=0)&(allsites<3*N)]]|=1<<i
    return own

def check_trial(d):
    events=list(csv.DictReader((d/'events.csv').open()))
    from collections import Counter
    kinds=Counter(row["action"] for row in events)
    prev={};certs={}; checked=0
    for step in range(read(d/'engine.json')['committed']+1):
        c=d/('snap-'+str(step));c.mkdir(exist_ok=True)
        stage=d/(f'step-{step}.txt' if step else 'initial.txt')
        (c/'paths.txt').write_bytes(stage.read_bytes())
        geo=geometry(c);assert clear(geo)
        X=paths(c)
        if step:
            commit=next(e for e in events if int(e['step'])==step and e['action']=='commit')
            t=int(commit['target']);mask=int(commit['mask'])
            assert set(X)==set(prev)|{t} and t not in prev
            for i in prev:
                if X[i]!=prev[i]:
                    assert mask&(1<<i) and names[i] not in profile['protected']
        prev=X
        own=owners(geo)
        for e in events:
            if int(e['step'])!=step:continue
            t,x=int(e['target']),int(e['mask'])
            if e['action'] not in ('point','single','replay','reuse'):continue
            num=int(e['detail'])
            if e['action']!='reuse':
                f=d/f'cut-{num}.cert'
                a,b,*_=f.read_text().splitlines()
                assert a==f'slice {t} {x}'
                subprocess.run(['./audit',f],check=True,capture_output=True,timeout=50)
                certs[num]=(t,x,np.fromstring(b,dtype=int,sep=' '))
            old,q,K=certs[num]
            assert t==old and np.all(own[K]&~(q|x|(1<<t)))
            checked+=1
        convert(str(c))
    assert (d/'paths.txt').read_bytes()==stage.read_bytes()
    (d/'validation.json').write_text(json.dumps(dict(steps=step,certificates=len(certs),checked=checked,
        events=kinds), indent=2))

if __name__=='__main__':
    check_trial(Path(sys.argv[1]))
