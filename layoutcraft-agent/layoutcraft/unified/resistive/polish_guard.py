# Octilinear shortcuts via dynamic programming, fixed ports, protected copper.
from collections import defaultdict
import sys,json,math
from pathlib import Path
from layoutcraft.patch_maze import shape
import shapely as sh
src,dst=map(Path,sys.argv[1:3]);dst.mkdir(parents=True,exist_ok=True)
b=json.load(open(src/'board.json'))
frozen={x['id']for x in json.load(open(Path(sys.argv[3])/'board.json'))['tracks']}
names=sorted({x['net'] for x in b['tracks'] if x['id'] not in frozen})
dels=[];adds=[];notes=[]
def seg(k):return sh.LineString([k['a'],k['b']])
def pt(a):return sh.Point(a)
def dist(a,b):return math.dist(a,b)
def alt(a,b):
 x,y=a;u,v=b;dx=u-x;dy=v-y
 if not dx or not dy or abs(dx)==abs(dy):yield [a,b];return
 l=min(abs(dx),abs(dy));r=l if dx>0 else -l;s=l if dy>0 else -l
 yield [a,(x+r,y+s),b]
 yield [a,(u-r,v-s),b]
def score(p):
 value=0
 for j,(a,c) in enumerate(zip(p,p[1:])):
  d=dist(a,c)
  if d==0:return 1e18
  value+=d+180000+max(0,180000-d)*.7
  if j:
   t=p[j-1];cos=((a[0]-t[0])*(c[0]-a[0])+(a[1]-t[1])*(c[1]-a[1]))/dist(a,t)/d
   if cos<.65:value+=450000
 return value
def estimate(p):return sum(map(dist,p,p[1:]))
for n in names:
 for layer in ['B.Cu','F.Cu']:
  ts=[x for x in b['tracks']if x['layer']==layer and x['net']==n and x['id'] not in frozen and not x['locked'] and not x['arc']]
  if not ts:continue
  adj=defaultdict(list);vias=set();obstacles=[];pads=[]
  for j,x in enumerate(ts):
   for k in ('a','b'):adj[tuple(x[k])].append(j)
  for x in b['pads']:
   if x['drill'][0]>0 and x['net']!=n:obstacles.append(pt(x['at']).buffer(max(x['drill'])/2+335000,quad_segs=48))
   if not x['shapes'].get(layer):continue
   g=shape(x['shapes'][layer])
   if x['net']==n:pads.append(g)
   else:obstacles.append(g.buffer(134000))
  for x in b['vias']:
   if x['net']==n:vias.add(tuple(x['at']))
   else:obstacles.append(pt(x['at']).buffer(max(x['width']/2+134000,x['drill']/2+334000)))
  for x in b['tracks']+adds:
   if x['layer']==layer and x['net']!=n:obstacles.append(seg(x).buffer(x['width']/2+133000))
  for x in b['keepouts']:
   if x['layer']==layer and x['tracks']:obstacles.append(shape(x['polygons']))
  for x in b['planes']:
   if x['layer']==layer and x['net'] not in (sys.argv[4],n):obstacles.append(shape(x['polygons']).buffer(132000))
  index=sh.STRtree(obstacles);border=shape(b['outline']).buffer(-351000)
  anchors={a for a,ls in adj.items() if len(ls)!=2 or a in vias}
  # Anchor the most central vertex of EVERY contacted pad, including
  # mid-chain taps. A trace may pass through a pad without ending there.
  for g in pads:
   contacts=[a for a in adj if g.contains(pt(a))]
   if contacts:anchors.add(min(contacts,key=lambda a:pt(a).distance(g.centroid)))
   for x in ts:
    if seg(x).intersects(g) and not any(tuple(x[k]) in contacts for k in ('a','b')):
     anchors.update([tuple(x['a']),tuple(x['b'])])
  # Also preserve any tap landing on the interior of an existing trace.
  for j,x in enumerate(ts):
   if any(dist(x['a'],a)>1 and dist(x['b'],a)>1 and seg(x).distance(pt(a))<=1 for a in adj):
    anchors.update([tuple(x['a']),tuple(x['b'])])
  seen=set()
  for start in sorted(anchors):
   for j in adj[start]:
    if j in seen:continue
    path=[start];ids=[]
    while j not in seen:
     seen.add(j);ids.append(j);x=ts[j];z=tuple(x['b']) if tuple(x['a'])==path[-1]else tuple(x['a'])
     path.append(z)
     if z in anchors:break
     j=next(i for i in adj[z]if i!=j)
    if len(ids)<2 or path[0]==path[-1]:continue
    thick=max(ts[k]['width']for k in ids)
    def valid(p):
     if len(set(p))!=len(p):return False
     g=sh.LineString(p).buffer(thick/2,quad_segs=24)
     return border.covers(g) and len(index.query(g,predicate='intersects'))==0
    original=path[:]
    if len({ts[k]['width'] for k in ids})>1:continue
    best=[[start]]
    for h in range(1,len(path)):
     q=best[-1]+[path[h]];cost=score(q)
     for i in range(max(0,h-45),h-1):
      for shortcut in alt(path[i],path[h]):
       cand=best[i][:-1]+shortcut
       if len(cand)>h+1 or score(cand)>=cost-100 or estimate(cand)>estimate(path[:h+1])+1:continue
       if valid(shortcut):
        q=cand;cost=score(q)
     best.append(q)
    path=best[-1]
    # Move a bend off its original vertex if that eliminates a tiny staircase.
    # Anchors are immutable. Every replacement is octilinear and no longer.
    def directions(u,v):
        return tuple((q>p)-(q<p) for p,q in zip(u,v))
    def teeth(p):
        dirs=[directions(u,v) for u,v in zip(p,p[1:])]
        def cross(a,b):return a[0]*b[1]-a[1]*b[0]
        return [i for i in range(1,len(p)-2) if dist(p[i],p[i+1])<230001 and
                cross(dirs[i-1],dirs[i])*cross(dirs[i],dirs[i+1])<0]
    def extended(p):
        # Events on the initial tangent. The suffix uses one bend at most.
        x,y=p[0];u,v=directions(p[0],p[1])
        extent=max(abs(p[1][0]-x),abs(p[1][1]-y))
        lengths={extent+j*step for step in (25000,68500) for j in range(-6,7)}
        for q in p[1:]:
            for a,c in [(1,0),(0,1),(1,1),(1,-1)]:
                den=a*u+c*v
                if den:lengths.add(round((a*(q[0]-x)+c*(q[1]-y))/den))
        for length in sorted(lengths):
            if length<40000:continue
            start=(x+u*length,y+v*length)
            if start==p[-1]:continue
            for tail in alt(start,p[-1]):
                yield p[:1]+tail
    for _ in range(5):
        teeth0=teeth(path)
        if not teeth0:break
        rank=(len(teeth0),score(path))
        improved=None
        for v in teeth0:
            for l in range(max(0,v-3),v):
                for h in range(v+2,min(len(path),l+7)):
                    section=path[l:h+1];L=estimate(section)
                    for rev in [False,True]:
                        trial=section[::-1] if rev else section
                        for option in extended(trial):
                            if rev:option=option[::-1]
                            if len(option)>len(section)or estimate(option)>L+1:continue
                            cand=path[:l]+option+path[h+1:]
                            val=score(cand)
                            if val>rank[1]+1 or val<0:continue
                            order=(len(teeth(cand)),val)
                            if order>=rank or not valid(option)or not sh.LineString(cand).is_simple:continue
                            if any(sh.LineString(path).distance(pt(a))<1 and sh.LineString(cand).distance(pt(a))>=1 for a in vias):continue
                            rank=order;improved=cand
        if improved is None:break
        path=improved
    if path==original or not sh.LineString(path).is_simple or score(path)>=score(original):continue
    if any(sh.LineString(original).intersects(g) and not sh.LineString(path).intersects(g) for g in pads):continue
    if any(sh.LineString(original).distance(pt(a))<1 and sh.LineString(path).distance(pt(a))>=1 for a in vias):continue
    if len(path)>=len(original) and estimate(original)-estimate(path)<5000 and len(teeth(path))>=len(teeth(original)):continue
    dels.extend(ts[j]['id']for j in ids)
    adds.extend(dict(a=a,b=c,width=thick,layer=layer,net=n)for a,c in zip(path,path[1:]))
    notes.append(dict(net=n,layer=layer,original=original,new=path,saved_mm=(estimate(original)-estimate(path))/1e6))
print(dst,len(dels),len(adds),round(sum(x['saved_mm']for x in notes),3))
(dst/'edit.json').write_text(json.dumps(dict(source=str(src),remove=dels,add=adds,chains=notes),indent=1))

