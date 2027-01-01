"""Minimise total endpoint motion under supporting-plane copper spacing constraints.
All optimisation coordinates are in micrometres. Preserve locked copper & angles."""
import json,sys,math,os
from pathlib import Path
from collections import defaultdict
import shapely as sh
from shapely.ops import nearest_points
from layoutcraft.patch_maze import shape
from scipy.sparse import coo_matrix
from scipy.optimize import linprog
import numpy as np
src,dst=map(Path,sys.argv[1:3]);dst.mkdir(parents=True,exist_ok=True)
b=json.load(open(src/'board.json'));pre=json.load(open(Path(sys.argv[3])/'board.json'))
fixed={o['id']for o in pre['tracks']+pre['vias']}
frozen={tuple(t['at'])for t in b['vias']}
nodes={};eq=[];ineq=[];points=[];cost=[]
def var(p):
 k=tuple(p)
 if k not in nodes:
  j=len(nodes);nodes[k]=j*2;points.append(p)
  cost.extend([1.,1.])
 return nodes[k]
def diff(a,b,x,y):
 return [(a,x),(a+1,y),(b,-x),(b+1,-y)]
def add(z,net,g,r,key=None):
 allitems[z].append((net,g,r,key))
allitems={z:[]for z in b['layers']};bylayer=defaultdict(list)
for t in b['tracks']:
 z=t['layer'];a=var(t['a']);c=var(t['b']);bylayer[z,t['net']].extend([a,c])
 g=sh.LineString([t['a'],t['b']]);add(z,t['net'],g,t['width']/2,t)
 if t['id'] in fixed or t['locked']:
  frozen.update((tuple(t['a']),tuple(t['b'])));continue
 dx,dy=np.subtract(t['a'],t['b'])/g.length
 eq.append((diff(a,c,-dy,dx),0))
for t in b['vias']:
 for z in t['layers']:add(z,t['net'],sh.Point(t['at']),max(t['width']/2,t['drill']/2+200000))
for p in b['pads']:
 for z,h in p['shapes'].items():
  if not h:continue
  add(z,p['net'],shape(h),1000)
  if p['drill'][0]:add(z,p['net'],sh.Point(p['at']),max(p['drill'])/2+200000)
for t in b['planes']:
 if t['net']!=sys.argv[4]:add(t['layer'],t['net'],shape(t['polygons']),0)
for t in b['keepouts']:
 if t['tracks']:add(t['layer'],'!',shape(t['polygons']),-130000)
for z in b['layers']:add(z,'~',shape(b['outline']).boundary,220000)
def projection(t,p,nx,ny):
 if not t:return []
 g=sh.LineString([t['a'],t['b']]);r=g.project(p,normalized=True)
 a=var(t['a']);c=var(t['b'])
 return [(a,nx*(1-r)),(a+1,ny*(1-r)),(c,nx*r),(c+1,ny*r)]
for z,items in allitems.items():
 tree=sh.STRtree([x[1]for x in items])
 for j,(n,g,r,t)in enumerate(items):
  if not t:continue
  for h in tree.query(g,predicate='dwithin',distance=1250000):
   m,q,u,s=items[h]
   if t and s and h<=j:continue
   if m==n:
    if s and s!=t:
     for e in ('a','b'):
      if s[e]!=t['a'] and s[e]!=t['b'] and g.distance(sh.Point(s[e]))<1:
       frozen.update((tuple(s[e]),tuple(t['a']),tuple(t['b'])))
      if t[e]!=s['a'] and t[e]!=s['b'] and q.distance(sh.Point(t[e]))<1:
       frozen.update((tuple(t[e]),tuple(s['a']),tuple(s['b'])))
    continue
   need=r+u+130000;d=g.distance(q)
   if d>need+40000 or d<need-8500 or not d:continue
   p,v=nearest_points(g,q);x=(v.x-p.x)/d;y=(v.y-p.y)/d
   margin=380 if d<need else min(240,d-need)
   ineq.append((projection(t,p,x,y)+projection(s,v,-x,-y),(d-need-margin)/1000))
   # Preserve parallel runs over the entire projected overlap.
   if s:
    for item,barrier,T,S in [(g,q,t,s),(q,g,s,t)]:
     for e in ('a','b'):
      p=sh.Point(T[e]);D=barrier.distance(p)
      if abs(D-d)>2:continue
      v=nearest_points(p,barrier)[1];x=(v.x-p.x)/D;y=(v.y-p.y)/D
      ineq.append((projection(T,p,x,y)+projection(S,v,-x,-y),(D-need-margin)/1000))
N=len(cost)
for i in range(N):
 for k in [-1,1]:ineq.append(([(i,k),(N+i,-1)],0))
def mat(rows):
 a=[];c=[];v=[];rhs=[]
 for j,(terms,B)in enumerate(rows):
  for i,f in terms:a.append(j);c.append(i);v.append(f)
  rhs.append(B)
 return coo_matrix((v,(a,c)),shape=(len(rhs),2*N)).tocsr(),rhs
A,B=mat(ineq);C,D=mat(eq)
bounds=[(0,0)if tuple(points[i//2])in frozen else(-9,9)for i in range(N)]+[(0,10)]*N
res=linprog([0.]*N+cost,A_ub=A,b_ub=B,A_eq=C,b_eq=D,bounds=bounds,method='highs')
print(res.message,flush=True)
if not res.success:sys.exit(2)
dxy=np.rint(1000*res.x[:N].reshape(-1,2)).astype(int)
def move(p):return (np.asarray(p)+dxy[var(p)//2]).tolist()
rem=[];additions=[]
for t in b['tracks']:
 a,c=[move(t[k])for k in ('a','b')]
 if a==t['a'] and c==t['b']:continue
 assert t['id']not in fixed
 rem.append(t['id']);additions.append(dict(a=a,b=c,net=t['net'],width=t['width'],layer=t['layer']))
print('changed',len(rem),'max motion nm',np.linalg.norm(dxy,axis=1).max())
(dst/'edit.json').write_text(json.dumps(dict(source=str(src),remove=rem,add=additions),indent=1))

