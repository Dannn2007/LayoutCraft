"""Generate bounded changes to an already verified placement. Final decisions require a refill."""
from collections import Counter,defaultdict
from copy import deepcopy
from math import dist
from time import monotonic
import shapely as sh
from . import pdn,power,router,contacts
from .project import MM
from .rulebook import heading,allowed_turn,OFFSET
from .topology import length

def spans(a,b):
    """Shortest octilinear bridges with a movable diagonal section."""
    dx,dy=b[0]-a[0],b[1]-a[1]
    length=min(abs(dx),abs(dy))
    diagonal=(length*(1 if dx>=0 else -1),length*(1 if dy>=0 else -1))
    axis=(dx-diagonal[0],dy-diagonal[1])
    for slot in (0,1,2,3,4):
        x,y=[v*slot//4 for v in axis]
        c=(a[0]+x,a[1]+y)
        e=(c[0]+diagonal[0],c[1]+diagonal[1])
        yield list(dict.fromkeys([a,c,e,b]))

def bevels(old):
    """Pull diagonal corners tighter and move parallel doglegs without leaving 45-degree routing."""
    path=old.coords
    def sign(x):return (x>0)-(x<0)
    p=[tuple(int(y) for y in x) for x in path]
    if len(p)==4:
        a,b,c,e=p
        if (b[0]==a[0] or b[1]==a[1]) and (e[0]==c[0] or e[1]==c[1]) and abs(b[0]-c[0])==abs(b[1]-c[1]):
            for k in range(1,33):
                u=tuple(x-sign(x-y)*k*25000 for x,y in zip(b,a))
                v=tuple(x-sign(x-y)*k*25000 for x,y in zip(c,e))
                if heading(u,v)==heading(b,c) and heading(a,u)==heading(a,b) and heading(v,e)==heading(c,e):
                    yield [a,u,v,e]
    if len(p)==6:
        a,b,c,e,f,g=p
        i=0 if a[1]==b[1] else 1
        j=1-i
        if a[j]!=b[j] or c[j]!=e[j] or f[i]!=g[i]:return
        if not (abs(b[0]-c[0])==abs(b[1]-c[1]) and abs(e[0]-f[0])==abs(e[1]-f[1])):return
        for k in range(1,13):
            shift=sign(b[j]-c[j])*k*25000
            u,v,h,l=map(list,[b,c,e,f])
            u[i]-=sign(c[i]-b[i])*abs(shift)
            v[j]+=shift
            h[j]+=shift
            l[j]+=shift
            yield [a,tuple(u),tuple(v),tuple(h),tuple(l),g]

def recenter(old):
    """Slide an offset escape between plated pads, keeping both outside points fixed."""
    if len(old.coords)!=6:return
    p=[tuple(map(int,pt)) for pt in old.coords]
    for path in (p,p[::-1]):
        a,b,c,e,f,g=path
        i=0 if a[1]==b[1] else 1
        j=1-i
        if a[j]!=b[j] or c[j]!=e[j] or f[i]!=g[i]:continue
        u,v=1 if b[i]>a[i] else -1,1 if b[j]>c[j] else -1
        if not ((c[i]-b[i])*u==(b[j]-c[j])*v>0 and (f[i]-e[i])*u==(f[j]-e[j])*v>0
                and (g[j]-f[j])*v>0 and (e[i]-c[i])*u>0):continue
        for size in (25000,50000,75000,100000,150000,200000):
            for left in (0,1,2):
                for right in (0,1,2):
                    # Expand the flat section as it approaches the edge of a round land.
                    q=[list(t) for t in path]
                    q[1][i]+=u*size*(1-left)
                    q[2][i]-=u*size*left
                    q[2][j]+=v*size
                    q[3][i]+=u*size*right
                    q[3][j]+=v*size
                    q[4][j]+=v*size*(1-right)
                    if any(heading(x,y)!=heading(s,t) for x,y,s,t in zip(path,path[1:],q,q[1:])):continue
                    yield list(map(tuple,q if path==p else q[::-1]))

def trim(d,p,w,pads,n,deadline):
    """Only replace unbranched spans. Keep the wire passing through all taps and pads."""
    all_lines=w['tracks']
    rows=[t for t in all_lines if t[0]==n]
    if not rows or len({(t[1],t[4]) for t in rows})!=1 or any(k==n for k,_ in w['vias']):return
    z,width=rows[0][1],rows[0][4]
    other=[t for t in all_lines if t[0]!=n]
    sp=router.Space(d,p,n,pads,other,w['vias'],1,reserve_width=width)
    if sp.width!=width:return
    taps=defaultdict(list)
    for i,(_,_,a,b,_) in enumerate(rows):
        taps[tuple(a)].append((i,tuple(b)))
        taps[tuple(b)].append((i,tuple(a)))
    shapes=[q['copper'][z] for q in pads if q['net']==n and z in q['copper']]
    def pinned(pt):return any(shape.covers(sh.Point(pt)) for shape in shapes)
    seen=set()
    for start in sorted(taps):
        for first,second in taps[start]:
            points=[start,second]
            removed=[first]
            for _ in range(8):
                if monotonic()>deadline:return
                edges=taps[points[-1]]
                if len(edges)!=2 or pinned(points[-1]):break
                i,pt=next(v for v in edges if v[0]!=removed[-1])
                if pt in points:break
                points.append(pt)
                removed.append(i)
                if start>pt:continue
                old=sh.LineString(points)
                if any(old.intersects(h) and not any(h.covers(sh.Point(u)) for u in (start,pt)) for h in shapes):continue
                extra=recenter(old) if d.get("placement_version")==25 else ()
                for path in (*spans(start,pt),*bevels(old),*extra):
                    key=tuple(path)
                    if key in seen:continue
                    seen.add(key)
                    line=sh.LineString(path)
                    if line.length>=old.length-10000:continue
                    steps=list(zip(path,path[1:]))
                    turns=[heading(a,b) for a,b in steps]
                    if not all(allowed_turn(u,v) for u,v in zip([None]+turns,turns)):continue
                    if any(not allowed_turn(heading(x,end),heading(end,y))
                           for end,y in [(start,path[1]),(pt,path[-2])]
                           for k,x in taps[end] if k not in removed):continue
                    if any(not sp.free((*a,z),(*b,z)) for a,b in steps):continue
                    remaining=[r for j,r in enumerate(rows) if j not in removed]
                    if any(not line.intersection(sh.LineString(r[2:4])).difference(sh.MultiPoint([start,pt])).is_empty
                           for r in remaining):continue
                    lines=remaining+[[n,z,list(a),list(b),width] for a,b in steps]
                    yield round((old.length-line.length)/MM,6),other+lines

def balance(d,p,w,b,deadline):
    """Measure each contact including inner legs. Shorten only the longer path."""
    from .integrity import plug_losses,read_ports
    before=read_ports(d,b)
    ports=before["orientations"]
    if before["unknown"] or not ports:return
    pads=power.prepare(d,p)
    changes=[]
    for ref,chain in contacts.identify(d):
        readings=ports[ref]
        for sign in (0,1):
            diff=[q['mm'][sign]-q['mm'][1-sign] for q in readings.values()]
            if min(diff)<=0:continue
            for section in chain:
                n=section[sign][0]
                for gain,lines in trim(d,p,w,pads,n,deadline):
                    if gain<=2*min(diff):changes.append((max(abs(x-gain) for x in diff),n,gain,lines))
    best=None
    def score(data):return sorted((q['skew_mm'] for v in data.values() for q in v.values()),reverse=True)
    low=score(ports)
    for _,n,gain,lines in sorted(changes,key=lambda c:c[:3])[:20]:
        if monotonic()>deadline:break
        label=d['net_aliases'].get(n,n)
        actual=[t for t in b['tracks'] if t['net']!=label]
        actual.extend(dict(net=label,layer=['F.Cu','B.Cu'][z],width=width,arc=False,
            a=[x+OFFSET for x in a],b=[x+OFFSET for x in c],length=dist(a,c)) for k,z,a,c,width in lines if k==n)
        trial=read_ports(d,dict(b,tracks=actual))
        nxt=trial["orientations"]
        if trial["unknown"] or plug_losses(ports,nxt) or score(nxt)>=low:continue
        low=score(nxt)
        best=deepcopy(w)
        best["tracks"]=lines
        best["routing"]["balance"]=dict(net=n,saved_mm=gain,skew_before=score(ports),skew_after=low)
    return best

def join_straight(tracks,vias,pads,allowed):
    """Remove only degree-two collinear splits on edited nets. Preserve all taps."""
    drills={(n,tuple(at)) for n,at in vias}
    edits=[]
    while True:
        neighbours=defaultdict(list)
        for index,(n,z,a,b,width) in enumerate(tracks):
            if n not in allowed:continue
            for pt,end in ((a,b),(b,a)):neighbours[n,z,tuple(pt)].append((index,end,width))
        for (n,z,at),rows in neighbours.items():
            if len(rows)!=2 or (n,at) in drills:continue
            (i,a,w),(j,b,v)=rows
            h=heading(a,at)
            if w!=v or h is None or h!=heading(at,b):continue
            pt=sh.Point(at)
            if any(q["net"]==n and z in q["copper"] and q["copper"][z].covers(pt) for q in pads):continue
            if any(k not in (i,j) and t[0]==n and t[1]==z and sh.LineString(t[2:4]).covers(pt)
                   for k,t in enumerate(tracks)):continue
            tracks[i]=[n,z,a,b,w]
            tracks.pop(j)
            edits.append(dict(net=n,layer=z,point=list(at)))
            break
        else:return edits

def reference_slide(d,p,w,board,deadline):
    """Slide a signal escape off voids in measured reference copper. Keep all taps and layers."""
    from .power_metrics import Metal
    from .pdn_metrics import grounded
    from .protection import important
    from shapely.affinity import translate
    n=pdn.reference(d)
    if not n or d["c"]["layers"]!=4 or d["c"]["planes"]!=[n,n]:return
    m=Metal(board,d["net_aliases"])
    ground,_,missing=grounded(m,n,sorted(set(map(tuple,d["nets"][n]))))
    if missing:return
    planes=[translate(ground[face],-OFFSET,-OFFSET) for face in ("In1.Cu","In2.Cu")]
    pp=power.prepare(d,p)
    trial=deepcopy(w)
    lines=trial["tracks"]
    group=d["joint"]["groups"]
    avoid=set(important(d))|{n}|set(group["supply"]+group["logic"]+group["ground"]+group["phase"])
    proposals=[]
    for net in sorted(set(r[0] for r in lines)-avoid):
        rows=[(k,t) for k,t in enumerate(lines) if t[0]==net]
        if len(rows)<2 or len({r[4] for _,r in rows})!=1:continue
        endpoints=defaultdict(list)
        for k,(_,z,a,b,width) in rows:
            endpoints[z,tuple(a)].append((k,tuple(b)))
            endpoints[z,tuple(b)].append((k,tuple(a)))
        pinned={tuple(pt) for k,pt in w["vias"] if k==net}
        for (z,b),edges in sorted(endpoints.items()):
            if len(edges)!=2 or b in pinned:continue
            if any(q["net"]==net and z in q["copper"] and q["copper"][z].covers(sh.Point(b)) for q in pp):continue
            (i,a),(j,c)=edges
            if a==c:continue
            path=sh.LineString([a,b,c])
            void=path.difference(planes[z]).length
            if void>=50000:proposals.append((-void,net,z,i,j,a,b,c))
    moves=[]
    touched=set()
    for neg,net,z,i,j,a,b,c in sorted(proposals)[:48]:
        if monotonic()>=deadline or len(moves)>=8:break
        if net in touched:continue
        width=lines[i][4]
        sp=router.Space(d,p,net,pp,[t for t in lines if t and t[0]!=net],w["vias"],1,reserve_width=width)
        other=[sh.LineString(t[2:4]) for k,t in enumerate(lines) if t and k not in (i,j) and t[:2] in ([net,z],(net,z))]
        if any(r.covers(sh.Point(b)) for r in other):continue
        old=sh.LineString([a,b,c])
        best=None
        for path in spans(a,c):
            if len(path)<2:continue
            route=sh.LineString(path)
            if route.length>old.length+.1:continue
            void=route.difference(planes[z]).length
            if void+25000>=-neg or void/route.length>=-neg/old.length:continue
            steps=list(zip(path,path[1:]))
            headings=[heading(x,y) for x,y in steps]
            if not all(allowed_turn(u,v) for u,v in zip([None]+headings,headings)):continue
            if any(not allowed_turn(heading(x,end),heading(end,y))
                   for end,y in [(a,path[1]),(c,path[-2])] for k,t in enumerate(lines)
                   if t and k not in (i,j) and t[0]==net and t[1]==z
                   for at,x in (t[2:4],t[2:4][::-1]) if tuple(at)==end):continue
            if any(not sp.free((*x,z),(*y,z)) for x,y in steps):continue
            if any(not route.intersection(r).difference(sh.MultiPoint([a,c])).is_empty for r in other):continue
            if any(q["net"]==net and z in q["copper"] and old.intersects(q["copper"][z]) and
                   not any(q["copper"][z].covers(sh.Point(x)) for x in (a,c)) for q in pp):continue
            if any(old.covers(sh.Point(pt)) and pt not in (a,c) for kt,loc in w["vias"]
                   if kt==net for pt in [tuple(loc)]):continue
            if best is None or void<best[0]:best=(void,steps)
        if best:
            void,steps=best
            touched.add(net)
            moves.append(dict(net=net,projected_gap_saved_mm=round((-neg-void)/MM,6)))
            # Leave indices stable until every independent net has been considered.
            lines[i]=lines[j]=None
            lines.extend([[net,z,list(x),list(y),width] for x,y in steps])
    if not moves:return
    trial["tracks"]=[t for t in lines if t is not None]
    trial["routing"]["reference_joins"]=join_straight(trial["tracks"],trial["vias"],pp,touched)
    trial["routing"]["reference_slide"]=moves
    return trial

def ground_link(d,p,wire,metric,deadline):
    """Replace a long two-layer return tree with a short local branch and verified ground fills."""
    from .electrical import assignments
    n=pdn.reference(d)
    rec=wire['routing'].get('power',{})
    if (not n or d['c']['planes'] or rec.get("mode")!="shield" or rec.get("stitches")
            or n in d["c"]["critical"] or d["c"]["thermal"].get(n)):return
    jobs=[q for q in assignments(d,p['poses']) if q["returns"]]
    if not jobs:return
    pp=power.prepare(d,p)
    pins={q["ref"]+"."+q["pin"]:q for q in pp if q['net']==n}
    tracks=[t for t in wire["tracks"] if t[0]!=n]
    vias=[v for v in wire["vias"] if v[0]!=n]
    old=length(wire["tracks"])-length(tracks)
    if old<1:return
    measured={q["pin"]:q["return_mm"] for q in metric["power_copper"]["loops"]}
    pairs=[]
    for job in jobs:
        for ret in job["returns"]:
            pair=[ret,job["ground"]]
            if all(t in pins for t in pair):
                a,b=[pins[t] for t in pair]
                direct=dist((a['x'],a['y']),(b['x'],b['y']))/MM
                pairs.append((measured.get(job["source"],1e5)-direct,pair))
    for _,pair in sorted(pairs,reverse=True)[:3]:
        if monotonic()>deadline:return
        sp=router.Space(d,p,n,pp,tracks,vias,50000)
        sp.cache={}
        sp.stats=Counter()
        sp.wave=True
        sp.via_price=50
        sp.routed=set()
        try:ts,holes=router.route_one(sp,[pins[k] for k in pair],False,0,deadline,0)
        except (router.NoRoute,TimeoutError):continue
        if len(vias)+len(holes)>len(wire["vias"]) or length(ts)>old:continue
        result=deepcopy(wire)
        result.update(tracks=tracks+ts,vias=vias+holes)
        move=result['routing']['power']
        move.update(final_vias=len(result['vias']),eliminated=move["initial_vias"]+len(move["pairs"])-len(result["vias"]),
                    return_link=dict(ends=pair,original_mm=round(old,5),replacement_mm=length(ts)))
        return result

def guarded_halo(d,p,wire,base):
    """Expand only where no opposing signal needs that front copper as its reference."""
    ground=set(d["joint"]["groups"]["ground"])
    rails=set(d["power"]["supply"])
    signals=[sh.LineString([a,b]) for n,z,a,b,w in wire['tracks'] if z==1 and n not in ground|rails]
    # Include all ground contacts, even when a proposed branch moves away.
    signals.extend(sh.Point(q['x'],q['y']) for q in power.prepare(d,p) if q["net"] in ground)
    signals.extend(sh.LineString([a,b]) for n,z,a,b,w in wire['tracks'] if n in ground)
    bank=sh.union_all(signals).buffer(1250000,quad_segs=3)
    edge=d['c']['edge']+5000
    window=sh.box(edge,edge,p['size'][0]-edge,p['size'][1]-edge)
    out=deepcopy(base)
    for zone in out:
        if zone['net'] not in rails or zone['layer']!="F.Cu":continue
        old=sh.Polygon(zone['outline'])
        growth=old.buffer(300000,quad_segs=2).intersection(window).difference(bank)
        geo=old
        for piece in sh.get_parts(growth):
            if not piece.intersects(old):continue
            candidate=geo.union(piece)
            if candidate.geom_type=="Polygon" and not candidate.interiors:geo=candidate
        poly=geo.simplify(2500)
        if any(poly.distance(sh.box(*q))<zone["clearance"] for q in d["c"]["keepouts"]):continue
        if any(t['layer']==zone['layer'] and t['net']!=zone['net'] and
            poly.distance(sh.Polygon(t['outline']))<zone['clearance'] for t in base):continue
        outline=[[round(x),round(y)] for x,y in poly.exterior.coords[:-1]]
        if len(outline)>=3 and sh.Polygon(outline).is_valid:zone['outline']=outline
    return out

def refresh(d,p,w,mode=None):
    from .project import digest
    r=w['routing']
    if "power" not in r:
        r['power']=dict(pairs=[],removed=[],initial_vias=len(w['vias']),final_vias=len(w['vias']),
                        eliminated=0,before=digest(w),mode="local")
    move=r['power']
    if mode:move["mode"]=mode
    w['local_zones']=pdn.outlines(d,p,w,move.get("mode","local"))
    move["zone_count"]=len(w["local_zones"])
    return w

def throat(d,p,w):
    """Split only narrow power lines. Widen their clear sections without moving the route."""
    from .objectives import widen,WIDTH_MM
    supply=set(d["power"]["supply"])
    wire=deepcopy(w)
    rebuilt=[]
    spans=[]
    count=0
    for n,z,a,b,width in wire['tracks']:
        cuts=1
        if n in supply and width<WIDTH_MM["supply"]*MM:
            cuts=min(24,max(1,int(dist(a,b)/600000)))
        pos=len(rebuilt)
        if cuts>1:
            count+=1
            points=[a]
            for k in range(1,cuts):
                points.append([x+(1 if y>=x else -1)*(abs(y-x)*k//cuts) for x,y in zip(a,b)])
            points.append(b)
            rebuilt.extend([n,z,x,y,width] for x,y in zip(points,points[1:]))
        else:rebuilt.append([n,z,a,b,width])
        spans.append((pos,cuts,width))
    if not count:return
    wire["tracks"]=rebuilt
    widen(d,p,wire)
    accepted=[]
    changes=Counter()
    for i,k,initial in spans:
        block=[]
        for t in rebuilt[i:i+k]:
            if t[0] not in supply or k==1:t[4]=initial
            if t[4]>initial:changes[t[0]]+=1
            if block and block[-1][4]==t[4]:block[-1][3]=t[3]
            else:block.append(t)
        accepted.extend(block)
    if not changes:return
    wire["tracks"]=accepted
    wire["routing"]["growth"]=deepcopy(w["routing"].get("growth",{}))
    wire["routing"]["throat"]=dict(segments=dict(changes))
    return wire

def alternatives(d,p,source,board,metric,deadline):
    """Local modifications only. Never relax a policy to make an alternate pass."""
    base=source
    if metric['pin_evidence']['orientations'] and monotonic()<deadline:
        trial=balance(dict(d,placement_version=None),p,source,board,min(deadline,monotonic()+4))
        if trial:
            base=trial
            yield "matched",deepcopy(trial)
    if monotonic()>deadline:return
    if d['c']['planes']:
        if not source.get('local_zones') and d['power']['supply']:
            # Same signal tree. Recover a pour even if a parallel-via treatment was vetoed.
            trial=refresh(d,p,deepcopy(base))
            if trial['local_zones']:
                yield "supply",trial
                base=trial
        if source.get('local_zones') and not source["routing"]["power"]["pairs"]:
            yield "spread",refresh(d,p,deepcopy(base),"spread")
        widened=throat(d,p,base)
        if d.get("placement_version")==25 and monotonic()<deadline:
            matched=balance(d,p,source,board,min(deadline,monotonic()+4)) if metric["pin_evidence"]["orientations"] else None
            sliding=reference_slide(d,p,matched or base,board,min(deadline,monotonic()+4))
            if sliding or matched:
                mode="spread" if source.get("local_zones") and not source["routing"]["power"]["pairs"] else None
                yield "escape_return",refresh(d,p,sliding or matched,mode)
        if widened:yield "throat",refresh(d,p,widened)
    elif source['routing'].get("power",{}).get("mode")=="shield":
        trial=ground_link(d,p,base,metric,min(deadline,monotonic()+5))
        if trial:
            yield "return",refresh(d,p,trial)
        # Try narrowing the pour halo near opposing signals, then spreading supply.
        if not source['routing']['power'].get("stitches"):
            linked=trial or base
            if trial and metric['pdn']['feeds']:
                yield "linked",refresh(d,p,deepcopy(linked),"protected")
            yield "relief",refresh(d,p,deepcopy(linked),"selective")
            widened=throat(d,p,linked)
            if widened:yield "throat",refresh(d,p,widened,"protected" if metric['pdn']['feeds'] else "selective")
            yield "spread",refresh(d,p,deepcopy(base),"spread")

