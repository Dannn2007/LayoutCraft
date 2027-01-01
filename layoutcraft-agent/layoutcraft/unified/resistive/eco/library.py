"""Original copper reuse. One option per net. A fallback tree is always retained."""
from collections import defaultdict, Counter
from .geometry import *
from .conflict import Index, bounds
from ..quality import kinks

def cost(t):
    return int(round(t.get('length',1000000)))

def group(rows):
    by=defaultdict(list)
    for t in rows:by[t['net']].append(t)
    return by

def canonical(ts):return tuple(sorted(key(t) for t in ts))

def ground_runs(b,old,n,idx):
    """Keep only grounded paths whose endpoints have real copper support on this board."""
    same=[t for t in items(b) if t['net']==n]
    planes={z:sh.union_all([shape(t['polygons']) for t in b['planes'] if t['layer']==z and t['net']==n])for z in b['layers']}
    pins={z:sh.union_all([shape(t['shapes'][z])for t in b['pads'] if z in t['shapes'] and t['net']==n]+
                        [geo(t).buffer(t['width']/2)for t in same if t.get('layer',z)==z])for z in b['layers']}
    for k in list(planes.values())+list(pins.values()):sh.prepare(k)
    legal=[];known=set(canonical(same))
    for t in old:
        if key(t) in known or next(idx.hits(t),None):continue
        if 'at'in t:
            if any(math.dist(v['at'],t['at'])<max(900000,(t['drill']+v['drill'])/2+500000) for v in b['vias']):continue
            if not all(planes[z].covers(geo(t))or pins[z].covers(geo(t))for z in planes):continue
            if any(pad['drill'][0] and math.dist(pad['at'],t['at'])<(max(pad['drill'])+t['drill'])/2+500000 for pad in b['pads']):continue
        legal.append(t)
    # Iterative leaf elimination. Exclude orphan cycles and branches without two supports.
    graph=defaultdict(list);anchors=set()
    for i,t in enumerate(legal):
        a,c=ends(t,b['layers'])
        for u,v in ((a,c),(c,a)):
            graph[u].append((i,v))
            pt=sh.Point(u[1:])
            if planes[u[0]].covers(pt) or pins[u[0]].covers(pt):anchors.add(u)
    use=set()
    for u in anchors:
        stack=[(u,(),{u})]
        while stack:
            a,path,seen=stack.pop()
            for i,v in graph[a]:
                if v in seen:continue
                if v in anchors:use.update(path+(i,))
                elif len(path)<24:stack.append((v,path+(i,),seen|{v}))
    return [legal[i]for i in sorted(use)]

def ends(t,layers):
    if 'at'in t:return tuple((z,*t['at'])for z in layers)
    return ((t['layer'],*t['a']),(t['layer'],*t['b']))

def links(n,z,a,c,w):
    if a==c:yield [];return
    dx,dy=c[0]-a[0],c[1]-a[1]
    step=min(abs(dx),abs(dy))
    if step==0 or abs(dx)==abs(dy):
        yield [track(n,z,a,c,w)];return
    x=step if dx>0 else -step;y=step if dy>0 else -step
    for v in [(a[0]+x,a[1]+y),(c[0]-x,c[1]-y)]:
        yield [track(n,z,a,v,w),track(n,z,v,c,w)]

def splices(b,old,warm,n,p,idx):
    """Substitute runs between two fixed anchors. No removal of branches or vias."""
    width=260000 if n in p['supply']else 130000
    known=set(canonical(warm))
    best=[]
    for z in b['layers']:
        before=[v for v in old if v.get('layer')==z and v['width']>=width and key(v)not in known and next(idx.hits(v),None)is None]
        if not before:continue
        current=[v for v in warm if v.get('layer')==z]
        if not current:continue
        pads=[shape(t['shapes'][z]) for t in b['pads'] if t['net']==n and z in t['shapes']]
        via={tuple(t['at'])for t in warm if 'at'in t}
        def graph(ts):
            adj=defaultdict(list)
            for i,t in enumerate(ts):
                a,c=tuple(t['a']),tuple(t['b'])
                adj[a].append((c,i));adj[c].append((a,i))
            return adj
        a=graph(before);c=graph(current)
        pad={u:next((i for i,g in enumerate(pads)if g.covers(sh.Point(u))),None)for u in set(a)|set(c)}
        anchor={u for u in c if len(c[u])!=2 or u in via or pad[u]is not None}
        # A connection that ends inside a segment also makes that segment immutable.
        stop=set()
        for i,t in enumerate(current):
            g=geo(t)
            if t['locked']or any(u not in (tuple(t['a']),tuple(t['b'])) and g.distance(sh.Point(u))<t['width']/2 for u in set(c)|via):stop.add(i)
            if any(sh.Point(t[k]).distance(geo(v))<=v['width']/2 for k in ('a','b')for v in current if t[k]not in (v['a'],v['b'])):stop.add(i)
        def walks(adj,begin,limit,wall,forbidden):
            stack=[(begin,[],{begin})]
            while stack:
                u,r,seen=stack.pop()
                for v,i in adj[u]:
                    if i in forbidden or v in seen:continue
                    yield v,r+[i]
                    if v not in wall and len(r)+1<limit:stack.append((v,r+[i],seen|{v}))
        starts=defaultdict(list)
        for u in a:
            for v in c:
                if pad[u]is not None and pad[u]==pad[v]:starts[v].append((u,[]));continue
                if math.dist(u,v)>1500000:continue
                for parts in links(n,z,v,u,width):
                    if all(next(idx.hits(t),None)is None for t in parts):
                        starts[v].append((u,parts))
        for u in sorted(c):
            if not starts[u]:continue
            for v,drop in walks(c,u,26,anchor,stop):
                if v<=u or not starts[v]:continue
                span=sum(current[i]['length']for i in drop)
                ends_at=defaultdict(list)
                for target,right in starts[v]:ends_at[target].append(right)
                for start,left in starts[u]:
                    for end,take in walks(a,start,18,set(),set()):
                        if end not in ends_at:continue
                        reuse=[before[i]for i in take]
                        benefit=sum(t['length']for t in reuse)
                        if benefit<450000:continue
                        for right in ends_at[end]:
                            new=left+reuse+right
                            extra=sum(t['length']for t in new)-span
                            if extra>min(1250000,span*.19+150000):continue
                            if len(new)>len(drop)+4 or any(t['length']<95000 for t in left+right):continue
                            # Require non-reversing joins when following the old directed subpath.
                            pts=[u]
                            for t in left:
                                pts.append(tuple(t['b']))
                            if not left:pts=[start]
                            for t in reuse:
                                pts.append(tuple(t['b'])if tuple(t['a'])==pts[-1]else tuple(t['a']))
                            for t in reversed(right):pts.append(tuple(t['a']))
                            if any((f[0]-e[0])*(h[0]-f[0])+(f[1]-e[1])*(h[1]-f[1])<0 for e,f,h in zip(pts,pts[1:],pts[2:])):continue
                            if not sh.LineString(pts).is_simple:continue
                            cut={key(current[i])for i in drop}
                            if any(key(t)in cut for t in old):continue
                            best.append((benefit-.25*extra-80000*(len(new)-len(drop)),cut,new))
    best.sort(key=lambda x:(-x[0],canonical(x[2])))
    return best

def make(o,b,p,splits,dangling,extras=()):
    original=group(items(o));start=group(items(b));idx=Index(items(b))
    extra=[group(items(t))for t in extras]
    options=[];groups=[];seen=set()
    static=Space(rebuild(b,[]),p)
    initial=set(canonical(items(b)))|set(canonical(items(o)))
    clearance_cache={}
    def legal(t):
        if 'at'in t or key(t)in initial:return True
        if key(t) not in clearance_cache:
            clearance_cache[key(t)]=static.width(t['net'],t['layer'],geo(t))>=t['width']
        return clearance_cache[key(t)]
    for n in sorted(start):
        warm=start[n];old=original[n]
        choices=[];known=set(canonical(old))
        immutable={key(t)for t in warm if t['locked'] or t['net']in p['preserve']}
        def put(ts,label):
            k=canonical(ts)
            if not ts or k in seen or not immutable.issubset(k) or len(set(k))!=len(k):return
            if n in p['same_face'] and any(v.get('layer')!='F.Cu'for v in ts):return
            if n in p['supply']and any(v['width']<260000 for v in ts):return
            if label!='witness' and kinks(rebuild(b,ts),o,p)['clusters']:return
            if label in ('splice','combined'):
                if not all(legal(v)for v in ts):return
                if n in p['same_face'] and sum(cost(t) for t in ts)>max(sum(cost(t)for t in old),sum(cost(t)for t in warm)):return
            choices.append(len(options));seen.add(k)
            options.append(dict(net=n,label=label,rows=ts,credit=sum(cost(t)for t in ts if key(t)in known)))
        put(warm,'witness')
        if not choices:raise ValueError('Invalid witness '+n)
        if n not in p['preserve']:
            if n not in splits and n not in dangling:put(old,'original')
            for i,ext in enumerate(extra):put(ext[n],'alternative-'+str(i))
            if n==p['reference']:
                runs=ground_runs(b,old,n,idx)
                put(warm+runs,'supported')
                put(warm+[t for t in runs if 'a'in t],'supported-tracks')
            else:
                proposals=splices(b,old,warm,n,p,idx)
                combo=warm.copy();added=set()
                for score,cut,new in proposals:
                    if score<=0:continue
                    if len(choices)<9:put([v for v in warm if key(v)not in cut]+new,'splice')
                    if cut.issubset(set(canonical(combo))) and not added.intersection(canonical(new)):
                        combo=[v for v in combo if key(v)not in cut]+new
                        added.update(canonical(new))
                put(combo,'combined')
        groups.append(choices)
    return options,groups

