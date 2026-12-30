from pathlib import Path
import hashlib,csv,json,collections,itertools,time,random,sys
X=Path(__file__).resolve().parent
U=X.parent/'LC-kernel-audit'
def read(p):return json.loads(p.read_text())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def bank(d):
 f=(d/'bank.txt').open()
 n,part,v=map(int,f.readline().split());assert not part
 C=[];A=[]
 for i in range(n):
  j,k,a=map(int,f.readline().split());assert i+1==j
  A.append(a);C.append([list(map(int,f.readline().split())) for _ in range(k)])
 assert v==2*sum(a>=0 for a in A)
 for i,a in enumerate(A):
  assert a<len(C[i])
  for j,b in enumerate(A):
   if i!=j and a>=0 and b>=0: assert not C[i][a][j]>>b&1
 return C,A
def dump(name,r):
 with (X/name).open('w') as fp:
  w=csv.DictWriter(fp,fieldnames=r[0]);w.writeheader();w.writerows(r)
if __name__=='__main__':
 details=[]
 for d in sorted((U/'joint').glob('p*')):
  C,A=bank(d);bad=A.count(-1);n=len(C);m=sum(map(len,C))
  c=collections.Counter()
  for i,p in enumerate(C):
   for k,row in enumerate(p):
    b=sum(x>=0 and row[j]>>x&1 for j,x in enumerate(A) if i!=j);c[b]+=1
  details.append(dict(id=d.name,n=n,options=m,shortfall=bad,max_options=max(map(len,C)),zero=c[0],one=c[1],two=c[2],threeplus=m-c[0]-c[1]-c[2],sha=sha(d/'bank.txt')))
 dump('banks.csv',details)
 for full in (True,False):
  t=[a for a in details if (a['shortfall']==0)==full]
  print('banks',len(t),'cases',len(set(x['id'].split('-')[0] for x in t)),{k:sum(a[k] for a in t) for k in ('options','zero','one','two','threeplus')},max(a['max_options'] for a in t))
  if not full:print([x['id'] for x in t])
