"""Optional plane branch reuse. The model names planes, never board-specific pins or positions."""
from math import dist
from shapely import LineString,Point


def islands(space, group, source):
    """Keep whole valid pad-to-contact islands only; leave everything else to the ordinary search.

    A branch is provisional. It is not a frozen net and never counted on failure.
    No inference of inner-layer continuity. Native PCB refill and DRC remain mandatory.
    """
    net=space.net
    tracks=[t for t in source["tracks"] if t[0]==net]
    vias=[v for v in source["vias"] if v[0]==net]
    if not tracks or not vias:return [],[],set()
    pieces=[]; parents=[]; rejected=set()
    def root(i):
        while i!=parents[i]:
            parents[i]=parents[parents[i]]
            i=parents[i]
        return i
    def add(shapes,invalid=False):
        i=len(pieces)
        parents.append(i)
        for j,other in enumerate(pieces):
            if any(s.intersects(other[z]) for z,s in shapes.items() if z in other):
                parents[root(j)]=i
        if invalid:rejected.add(i)
        pieces.append(shapes)
    # Match only existing fixed-size conductors and nodes from this contract.
    def grid(pt,z):
        if any(v%space.step for v in pt):return None
        return (pt[0]//space.step,pt[1]//space.step,z)
    lines=[]
    for i,(_,z,a,b,width) in enumerate(tracks):
        x,y=grid(a,z),grid(b,z)
        line=LineString([a,b])
        invalid=not x or not y or width!=space.width or not space.free(x,y)
        for other_z,other in lines:
            if z==other_z and line.intersection(other).length>0:invalid=True
        lines.append((z,line))
        add({z:line.buffer(width/2,quad_segs=20)},invalid)
    nt=len(tracks)
    for _,pt in vias:
        node=grid(pt,0)
        annulus=Point(pt).buffer(space.radius,quad_segs=20).difference(Point(pt).buffer(source["drill"]/2,quad_segs=20))
        add({0:annulus,1:annulus},not node or not space.via(node))
    nv=len(vias)
    for q in group:
        add(q['copper'],q['ref'] in source["moved"])
    # Reject a component containing any free end (including a moved-away pad).
    for i,(_,z,a,b,width) in enumerate(tracks):
        for pt in [a,b]:
            if any(j!=i and z in shapes and shapes[z].covers(Point(pt)) for j,shapes in enumerate(pieces)):continue
            if any(dist(pt,v[1])<=space.radius for v in vias):continue
            rejected.add(i)
    holes={root(nt+i) for i in range(nv)}
    smd={root(nt+nv+i) for i,q in enumerate(group) if not q["plated"]}
    valid=(holes & smd)-{root(i) for i in rejected}
    old=[t for i,t in enumerate(tracks) if root(i) in valid]
    points=[tuple(v[1]) for i,v in enumerate(vias) if root(nt+i) in valid]
    if space.available() is not None and len(points)>space.available():return [],[],set()
    covered={i for i in range(len(group)) if root(nt+nv+i) in valid}
    return old,points,covered


def source_for(w,job,info,nets,trial):
    from .review_session import load
    f,r,d,p=w.state(job)
    if trial or not r.get('partial_map') or w.manifest.get('allow_project_trial'):
        raise ValueError("Reuse requires a strict partial parent")
    if not isinstance(nets,list) or len(nets)!=len(set(nets)) or set(nets)-(set(d["c"]["planes"]) & set(info["search"])):
        raise ValueError("List distinct released or open plane nets only")
    from .project import sha
    _,_,_,target=w.state(info["layout"])
    remaining=set(nets)
    found={}
    # Only sealed direct ancestors in this same physical contract. Never use sibling jobs.
    while remaining and job:
        f,r,contract,old=w.state(job)
        spec=load(f/"request.json")
        if d!=contract or not r.get("partial_map") or spec["payload"].get("trial"):break
        log=load(f/"failure.json")["progress"]
        wire=load(f/"partial.json")
        if wire!=log["partial_copper"] or len(log["order"])!=log["completed"]:
            raise ValueError("Unverified plane history")
        for n in sorted(remaining.intersection(log["order"])):
            moved={ref for ref,q in old['poses'].items() if target['poses'][ref]!=q}
            found[n]=dict(tracks=wire["tracks"],vias=wire["vias"],drill=d["c"]["via_nm"][1],
                          moved=moved,job=job,source=sha(f/"partial.json"))
            remaining.remove(n)
        if spec["kind"]!="resume":break
        if not 0<spec["parent"]<job:raise ValueError("Invalid repair ancestry")
        job=spec["parent"]
    return dict(nets=nets,by_net=found)
