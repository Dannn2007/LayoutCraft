"""Accelerated octilinear search. The conservative raster is a search aid.
Space.free and Space.via check continuous geometry again before accepting."""
from heapq import heappop,heappush
from math import ceil
from time import monotonic
from .rulebook import DIRECTIONS
from .router import NoRoute

def raster(space):
    import numpy as np
    import shapely as sh
    step=space.step
    width,height=(n//step+1 for n in space.size)
    if width*height>2_000_000:raise NoRoute("Grid search limit",space.net)
    masks=np.zeros((3,height,width),dtype='uint8')
    cache=space.cache
    for face,index in enumerate([*space.lines,space.holes]):
        mask=masks[face]
        edge=ceil((space.policy["track_edge"]+(space.radius if face==2 else space.width/2))/step)
        mask[:edge,:]=mask[-edge:,:]=mask[:,:edge]=mask[:,-edge:]=1
        for shape,margin,owner in index.rows:
            # Include enough distance for the half diagonal chord between nodes.
            clearance=margin+(10000 if face!=2 else 500)
            key=(shape,clearance,step)
            if key not in cache:
                obj=shape.buffer(clearance,quad_segs=24)
                x,y,u,v=obj.bounds
                i,j,k,l=max(0,int(x//step)),max(0,int(y//step)),min(width,int(u//step)+1),min(height,int(v//step)+1)
                if i>=k or j>=l:continue
                sh.prepare(obj)
                occupied=sh.intersects_xy(obj,np.arange(i,k)*step,np.arange(j,l)[:,None]*step)
                cache[key]=i,j,k,l,occupied
            i,j,k,l,occupied=cache[key]
            mask[j:l,i:k]|=occupied
    penalty=None
    if space.partner:
        costs=np.full((2,height,width),5,dtype='uint8')
        for face,line in space.partner:
            corridor=line.buffer(900000)
            x,y,u,v=corridor.bounds
            i,j,k,l=max(0,int(x//step)),max(0,int(y//step)),min(width,int(u//step)+1),min(height,int(v//step)+1)
            near=sh.intersects_xy(corridor,np.arange(i,k)*step,np.arange(j,l)[:,None]*step)
            costs[face,j:l,i:k][near]=0
        penalty=costs.tobytes()
    if getattr(space,"shadows",None):
        from shapely import LineString
        costs=np.zeros((2,height,width),dtype="uint8") if not penalty else np.frombuffer(
            penalty,dtype="uint8").reshape(2,height,width).copy()
        for face,a,b,w in space.shadows:
            corridor=LineString([a,b]).buffer((space.width+w)/2+space.policy["track_gap"])
            x,y,u,v=corridor.bounds
            i,j,k,l=max(0,int(x//step)),max(0,int(y//step)),min(width,int(u//step)+1),min(height,int(v//step)+1)
            if i>=k or j>=l:continue
            near=sh.intersects_xy(corridor,np.arange(i,k)*step,np.arange(j,l)[:,None]*step)
            costs[face,j:l,i:k][near]=12
        penalty=costs.tobytes()
    if getattr(space,"voids",None):
        costs=np.zeros((2,height,width),dtype="uint8") if not penalty else np.frombuffer(
            penalty,dtype="uint8").reshape(2,height,width).copy()
        for obstacle,margin in space.voids:
            obj=obstacle.buffer(margin)
            x,y,u,v=obj.bounds
            i,j,k,l=max(0,int(x//step)),max(0,int(y//step)),min(width,int(u//step)+1),min(height,int(v//step)+1)
            if i>=k or j>=l:continue
            mask=sh.intersects_xy(obj,np.arange(i,k)*step,np.arange(j,l)[:,None]*step)
            local=costs[:,j:l,i:k]
            local[:,mask]=np.maximum(local[:,mask],12)
        penalty=costs.tobytes()
    return width,height,masks.tobytes(),penalty

def path(space,starts,goals,deadline,attempt):
    if not hasattr(space,"masks"):space.masks=raster(space)
    w,h,mask,penalty=space.masks
    area=w*h
    offsets=[dx+dy*w for dx,dy in DIRECTIONS]
    moves=[[(i,offsets[i],(14 if i%2 else 10)+(0 if i==a or a==8 else 7))
             for i in (range(8) if a==8 else ((a-1)%8,a,(a+1)%8))] for a in range(9)]
    def idx(t):return t[0]+w*t[1]+area*t[2]
    def unpack(i):return i%w,(i%area)//w,i//area
    dest={idx(g) for g in goals}
    # Octile bounds to nearest target with a change-of-layer price.
    gx=[(t[0],t[1],t[2]) for t in goals]
    wrong=space.avoid_vias
    via_cost=getattr(space,"grid_via_price",630 if wrong else (300,230,390)[attempt%3])
    heuristic={}
    def estimate(i):
        if i not in heuristic:
            x,y,z=unpack(i)
            val=10**10
            for a,b,c in gx:
                u,v=abs(a-x),abs(b-y)
                if u<v:u,v=v,u
                cost=10*u+4*v+(via_cost if c!=z else 0)
                if val>cost:val=cost
            heuristic[i]=val*12//10
        return heuristic[i]
    heap=[]
    parent={}
    scores={}
    start={idx(t) for t in starts}
    for i in sorted(start):
        key=i*9+8
        scores[key]=0
        heappush(heap,(estimate(i),0,key))
    count=0
    via_possible=space.policy["via_allowed"] and len(space.faces)==2
    while heap:
        _,g,key=heappop(heap)
        if g!=scores[key]:continue
        count+=1
        if not count%1024:
            if monotonic()>deadline:raise TimeoutError("Joint routing budget")
            if count>64000:raise NoRoute("Heading search exhausted",space.net)
        i,head=divmod(key,9)
        if i in dest:
            result=[unpack(i)]
            while key in parent:
                key=parent[key]
                result.append(unpack(key//9))
            return result[::-1]
        for turn,delta,cost in moves[head]:
            nxt=i+delta
            if mask[nxt] or nxt in start:continue
            k=nxt*9+turn
            price=g+cost+(penalty[nxt] if penalty else 0)
            if price>=scores.get(k,10**10):continue
            scores[k]=price
            parent[k]=key
            heappush(heap,(price+estimate(nxt),price,k))
        if via_possible and (head!=8 or key not in parent) and not mask[2*area+i%area]:
            nxt=i+area if i<area else i-area
            k=nxt*9+8
            price=g+via_cost
            if (not mask[nxt] and price<scores.get(k,10**10) and (not space.new_vias or space.via(unpack(i)))):
                scores[k]=price
                parent[k]=key
                heappush(heap,(price+estimate(nxt),price,k))
    raise NoRoute("No path in contracted grid",space.net)

