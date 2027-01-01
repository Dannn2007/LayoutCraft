"""Eight-direction, heading-aware multi-source search for two outer copper layers."""
from heapq import heappop, heappush
from math import dist, ceil, floor
from time import monotonic
from collections import Counter, defaultdict
from shapely import Point, LineString, box, STRtree
from .geometry import pads, rotate
from .project import digest
from .rulebook import (GRID, VIA, DRILL, FACES, DIRECTIONS, allowed_turn, heading,
                       reject_step, signature)
from pcb_rules.topology import polygon

class NoRoute(Exception):
    def __init__(self,reason,net=None):
        self.net=net
        super().__init__((net+" " if net else "")+reason)

def pad_geometry(q,pose):
    x,y,angle=pose
    def transform(point):
        dx,dy=rotate(*point,angle)
        return (x+dx,y+dy)
    if (q.get("paste_only") and not q["pin"] and not q["net"] and not q.get("shapes")
            and not q["through"] and not q["plated"]):
        return {}
    if not q.get("shapes"):
        raise ValueError("Footprint copper shape unavailable for "+q["ref"])
    result={}
    for face,rows in q["shapes"].items():
        shape=polygon([[[transform(v) for v in ring] for ring in poly] for poly in rows])
        if shape.is_empty or not shape.is_valid: raise ValueError("Invalid pad "+q["ref"]+"."+q["pin"])
        result[int(face)]=shape
    return result

def npth_margin(pad,pad_gap):
    # KiCad's default copper-to-hole clearance also applies to mechanical holes.
    if pad.get("through") and not pad.get("plated"):
        return max(pad_gap,250000)
    return pad_gap

class Index:
    """Shape distances use the full centreline plus the radii of both conductors."""
    def __init__(self,records,hits):
        self.rows=records
        self.tree=STRtree([row[0] for row in records])
        self.margin=max((row[1] for row in records),default=0)
        self.hits=hits

    def free(self,geom):
        for i in self.tree.query(geom,predicate="dwithin",distance=self.margin):
            shape,min_dist,owner=self.rows[i]
            if geom.distance(shape)<=min_dist:
                if owner:self.hits[owner]+=1
                return False
        return True

def part_areas(d,cand):
    from .geometry import transform
    for r,it in d.get("items",{}).items():
        for area in it.get('rule_areas',[]):
            yield r,area,box(*transform(area['box'],cand['poses'][r]))

class Space:
    def __init__(self,d,cand,net,allpads,tracks,vias,step,*,reserve_width=0):
        self.net=net
        self.share=bool(d.get("joint") and cand.get("search",{}).get("method")=="pin_banks")
        self.partner=[]
        if self.share:
            pairs=d["joint"]["pairs"]
            if d.get("electrical_version") and any(x["inner"]==net for x in d.get("fanout_order",{}).get("channels",[])):
                from .electrical import channel_pairs
                pairs=channel_pairs(d)
            for pair in pairs:
                if net not in pair["+"]+pair["-"]:continue
                others=pair["-" if net in pair["+"] else "+"]
                self.partner.extend((z,LineString([a,b])) for n,z,a,b,width in tracks if n in others)
        self.step=step
        self.size=cand["size"]
        self.policy=p=d["policy"][net]
        self.width=max(p["width"],reserve_width)
        self.outline=box(0,0,*self.size)
        self.faces={z for z,face in enumerate(FACES) if p["layers"] is None or face in p["layers"]}
        if not self.faces:raise NoRoute("no authorized signal layer",net)
        self.hits=Counter()
        intents=d.get("circuit_policy",{})
        self.avoid_vias=net in intents.get("same_layer",[])
        partners={b if net==a else a for a,b in intents.get("separate",[]) if net in (a,b)}
        self.aggressors=[(z,LineString([a,b]),(width+self.width)/2)
                          for n,z,a,b,width in tracks if n in partners]
        target=d.get('repair_target',{})
        if target.get('fix')=='reserve' and net not in d['joint']['groups']['ground']:
            self.aggressors.extend((1-z,LineString([a,b]),(width+self.width)/2)
                                    for n,z,a,b,width in tracks if n==target['net'])
        self.penalties={}
        self.edges={}
        self.sites={}
        self.new_vias=[]
        line=[[],[]]
        holes=[]
        diameter,drill=d["c"].get("via_nm",[VIA,DRILL])
        self.radius=radius=diameter//2
        from .mcu_rules import regions
        for ref,rect in regions(d,cand):
            holes.append((box(*rect),diameter/2,"MCU-BODY-NO-VIA:"+ref))
        rad=self.width/2
        # Reserve 1 um beyond the contractual distance for shape tessellation.
        gap=p["track_gap"]+1000
        for i,rect in enumerate(d["c"]["keepouts"]):
            region=box(*rect)
            for rows in line:rows.append((region,rad+gap,"keepout:"+str(i)))
            holes.append((region,radius+gap,"keepout:"+str(i)))
        for r,area,region in part_areas(d,cand):
            if area["tracks"]:
                for z in area["faces"]:line[z].append((region,rad+gap,"keepout:"+r))
            if area["vias"]:holes.append((region,radius+gap,"keepout:"+r))
        self.contact_counts=Counter()
        for pad in allpads:
            if pad["net"]==net and pad.get("pin") and pad.get("copper"):
                self.contact_counts[pad.get("ref"),pad["pin"]]+=1
            margin=npth_margin(pad,p["pad_gap"])+1000
            for z,shape in pad["copper"].items():
                if pad["net"]!=net:line[z].append((shape,rad+margin,"pad:"+pad["ref"]))
                # Unless a dedicated pad-stack technology is implemented, never drill a pad.
                holes.append((shape,radius+margin,"pad:"+pad["ref"]))
        for other,z,a,b,width in tracks:
            path=LineString([a,b])
            clear=max(gap,p["pair_gaps"].get(other,0)+1000)
            line[z].append((path,rad+width/2+clear,other))
            holes.append((path,radius+width/2+clear,other))
        self.via_spacing=max(diameter+gap,drill+p["hole_gap"]+1000)
        for other,at in vias:
            pt=Point(at)
            for rows in line:rows.append((pt,rad+radius+gap,other))
            holes.append((pt,self.via_spacing,other))
        self.lines=[Index(rows,self.hits) for rows in line]
        self.holes=Index(holes,self.hits)

    def proximity(self,node):
        # Smooth soft penalty only. No PCB spacing limit is inferred.
        if not self.aggressors:return 0
        if node not in self.penalties:
            point=Point(self.xy(node))
            nearest=min((point.distance(line)-r for z,line,r in self.aggressors if z==node[2]),default=float("inf"))
            self.penalties[node]=int(12/(1+max(0,nearest)/max(1,self.policy["track_gap"])))
        return self.penalties[node]

    def xy(self,node):
        return (node[0]*self.step,node[1]*self.step)

    def inside(self,node,radius):
        x,y=self.xy(node)
        w,h=self.size
        return min(x,y,w-x,h-y)>=self.policy["track_edge"]+radius

    def free(self,a,b):
        if b[2] not in self.faces or a[2]!=b[2]:return False
        key=(a,b) if a<=b else (b,a)
        if key not in self.edges:
            self.edges[key]=(self.inside(a,self.width/2) and self.inside(b,self.width/2)
                             and self.lines[b[2]].free(LineString([self.xy(a),self.xy(b)])))
        return self.edges[key]

    def via(self,node):
        if not self.policy["via_allowed"] or not self.inside(node,self.radius):return False
        at=self.xy(node)
        if at not in self.sites:self.sites[at]=self.holes.free(Point(at))
        return self.sites[at] and all(dist(at,b)>self.via_spacing for b in self.new_vias)

    def available(self):
        maximum=self.policy["max_vias"]
        return None if maximum is None else maximum-len(self.new_vias)

    def terminals(self,q):
        # Only snap to grid points covered by this physical pad.
        center=(round(q["x"]/self.step),round(q["y"]/self.step))
        nodes=set()
        for z,shape in q["copper"].items():
            if z not in self.faces or (z and not q["plated"] and 0 in q["copper"]):continue
            for dx,dy in ((0,0),(1,0),(0,1),(-1,0),(0,-1),(1,1),(-1,1),(-1,-1),(1,-1)):
                node=(center[0]+dx,center[1]+dy,z)
                pos=Point(self.xy(node))
                if shape.covers(pos) and self.inside(node,self.width/2) and self.lines[z].free(pos):
                    nodes.add(node)
                    break
        # A long split land may be clear only outside its central 3x3 window.
        # Test that physical land, never substitute a sibling pad or join pins by name.
        multi=self.contact_counts[q["ref"],q["pin"]]>1
        inspected=0
        if not nodes and multi:
            for z,shape in q["copper"].items():
                if z not in self.faces or (z and not q["plated"] and 0 in q["copper"]):
                    continue
                a,b,x,y=shape.bounds
                for i in range(ceil(a/self.step),floor(x/self.step)+1):
                    for j in range(ceil(b/self.step),floor(y/self.step)+1):
                        node=i,j,z
                        pos=Point(self.xy(node))
                        if not shape.covers(pos):
                            continue
                        inspected+=1
                        if self.inside(node,self.width/2) and self.lines[z].free(pos):
                            nodes.add(node)
        if not nodes:
            err=NoRoute("obstructed pad "+q["ref"]+"."+q["pin"],self.net)
            if multi:
                err.contact_check=dict(pin=q["ref"]+"."+q["pin"],xy_nm=[q["x"],q["y"]],
                                       contacts=self.contact_counts[q["ref"],q["pin"]],
                                       step_nm=self.step,grid_points=inspected,width_nm=self.width,
                                       scope="This contact under current obstacles only. Not proof of footprint infeasibility.")
            raise err
        return nodes

def octile(x,y,goals):
    def distance_to(u,v):
        a,b=abs(x-u),abs(y-v)
        return 10*max(a,b)+4*min(a,b)
    return min(distance_to(u,v) for u,v in goals)

def search(space,tree,goals,deadline,allow_via=True,attempt=0,escape=False):
    """The incoming direction is part of the A* state. A via resets it.
    In plane escape mode the first reachable drillable point is the destination.
    """
    nodes={n[:2] for n in goals}
    estimate={} 
    def h(a):
        if escape:return 0
        xy=a[:2]
        if xy not in estimate:estimate[xy]=octile(*xy,nodes)
        return estimate[xy]
    heap=[]
    scores={}
    parent={}
    cap=space.available()
    if escape and (not space.policy["via_allowed"] or cap==0):
        raise NoRoute("plane via forbidden by contract",space.net)
    for pos in sorted(tree):
        key=(*pos,-1,0)
        scores[key]=0
        heappush(heap,(h(pos),0,key))
    visited=0
    while heap:
        if visited%256==0 and monotonic()>deadline:raise TimeoutError("Routing time budget")
        visited+=1
        _,cost,key=heappop(heap)
        if cost!=scores[key]:continue
        x,y,z,inc,used=key
        a=key[:3]
        if (space.via(a) if escape else a in goals):
            path=[a]
            while key in parent:
                key=parent[key]
                path.append(key[:3])
            return path[::-1]
        def offer(b,direction,num,increment):
            if b in tree: return
            state=(*b,direction,num)
            price=cost+increment+(space.proximity(b) if getattr(space,"aggressors",None) else 0)
            if price<scores.get(state,10**18):
                scores[state]=price
                parent[state]=key
                heappush(heap,(price+h(b),price,state))
        for i,(dx,dy) in enumerate(DIRECTIONS):
            if not allowed_turn(None if inc==-1 else inc,i):continue
            b=(x+dx,y+dy,z)
            if b in tree or not space.free(a,b):continue
            bend=inc!=-1 and inc!=i
            wrong=(z==0 and not dx) or (z==1 and not dy)
            offer(b,i,used,(14 if dx and dy else 10)+int(wrong)+(6+attempt*3)*bend)
        if (allow_via and len(space.faces)==2 and (cap is None or used<cap)
                and space.via(a) and (inc!=-1 or key not in parent)):
            offer((x,y,1-z),-1,used+1 if cap is not None else 0,155+30*attempt+int(getattr(space,"avoid_vias",False))*350)
    raise NoRoute("no legal path in the current grid and layer domain",space.net)

def simplify(space,path):
    """Merge collinear edges and remove avoidable bends using collision-checked chords."""
    if len(path)<3:return path
    pts=[path[0]]
    for a,b,c in zip(path,path[1:],path[2:]):
        if a[2]==b[2]==c[2] and heading(a,b)==heading(b,c):continue
        pts.append(b)
    pts.append(path[-1])
    i=0
    while i<len(pts)-2:
        for j in range(min(i+6,len(pts)-1),i+1,-1):
            a,b=pts[i],pts[j]
            if any(q[2]!=a[2] for q in pts[i+1:j+1]):continue
            direction=heading(a,b)
            if direction is None:continue
            if i and pts[i-1][2]==a[2] and not allowed_turn(heading(pts[i-1],a),direction):continue
            if j+1<len(pts) and pts[j+1][2]==b[2] and not allowed_turn(direction,heading(b,pts[j+1])):continue
            if space.free(a,b):
                pts[i+1:j]=[]
                break
        i+=1
    return pts

def bevel(tracks,vias,allowed,maximum=500000,tolerance_nm=0):
    """Replace true orthogonal two-segment bends by two 45° turns.
    Preserve T branches and via centres. Every candidate still needs physical DRC.
    """
    from collections import defaultdict
    from shapely import LineString, Point
    junctions=defaultdict(list)
    holes={(n,tuple(at)) for n,at in vias}
    for t in tracks:
        if t[0] not in allowed:continue
        for k in (2,3):junctions[t[0],t[1],tuple(t[k])].append((t,k))
    changes=[]
    for (net,z,pt),ends in sorted(junctions.items()):
        if len(ends)!=2 or (net,pt) in holes:continue
        (a,i),(b,j)=ends
        if a is b or a[4]!=b[4]:continue
        x,y=pt
        u,v=a[5-i][0]-x,a[5-i][1]-y
        s,t=b[5-j][0]-x,b[5-j][1]-y
        # Quantized DSN endpoints may differ by a single resolution unit.
        # Compare the two nominal octants. Never relax the postflight angle.
        if any(a and b and abs(abs(a)-abs(b))>tolerance_nm for a,b in ((u,v),(s,t))):continue
        def sign(x):return (x>0)-(x<0)
        dot=sign(u)*sign(s)+sign(v)*sign(t)
        if dot<0 or (dot and not tolerance_nm):continue
        if any(line is not a and line is not b and line[:2]==[net,z] and
               LineString(line[2:4]).covers(Point(pt)) for line in tracks):continue
        cut=min(maximum,max(abs(u),abs(v))//2,max(abs(s),abs(t))//2)//100*100
        if cut<=0:
            # Adjacent DSN vertices can be one 100 nm unit apart. Keep integer
            # endpoints and sufficient room for a second cut on the far end.
            cut=min(maximum,max(abs(u),abs(v))//2,max(abs(s),abs(t))//2)
        if cut<=0:continue
        # Reintersect the ideal octilinear rays before trimming. Otherwise
        # cutting a short nearly diagonal segment amplifies rounding error.
        ux,uy,sx,sy=map(sign,(u,v,s,t))
        det=ux*sy-uy*sx
        if not det:continue
        px,py=a[5-i]
        qx,qy=b[5-j]
        num=(qx-px)*sy-(qy-py)*sx
        if num%det:continue
        cx,cy=px+ux*(num//det),py+uy*(num//det)
        if max(abs(cx-x),abs(cy-y))>tolerance_nm:continue
        if min(max(abs(px-cx),abs(py-cy)),max(abs(qx-cx),abs(qy-cy)))<=cut:continue
        if dot==0:
            a[i],b[j]=[cx+cut*ux,cy+cut*uy],[cx+cut*sx,cy+cut*sy]
            tracks.append([net,z,a[i],b[j],a[4]])
        else:
            # A 45 degree interior angle needs two intermediate headings.
            if ux and uy:
                a,b,i,j=b,a,j,i
                ux,uy,sx,sy=sx,sy,ux,uy
            h=cut//3
            if not h:continue
            a[i]=[cx+3*h*ux,cy+3*h*uy]
            b[j]=[cx+2*h*sx,cy+2*h*sy]
            mid=[cx+h*(ux+sx),cy+h*(uy+sy)]
            tracks.extend(([net,z,a[i],mid,a[4]],[net,z,mid,b[j],a[4]]))
        changes.append(dict(net=net,layer=FACES[z],at_nm=pt,cut_nm=cut))
    return changes

def route_one(space,group,plane,thermal,deadline,attempt):
    net=space.net
    tracks=[]
    seeded=getattr(space,"plane_seed",None)
    if plane and seeded and not thermal:
        from .review_planes import islands
        tracks,points,covered=islands(space,group,seeded)
        space.new_vias.extend(points)
        group=[q for i,q in enumerate(group) if i not in covered or q["plated"]]
        space.stats["seeded_plane_contacts"]+=len(points)
    if plane:
        plated=[q for q in group if q["plated"]]
        # Back-side thermal lands can already reach an internal plane via
        # plated holes of the same pad. Require actual overlap on that face.
        group=[q for q in group if not q["plated"] and not any(
            q["ref"]==h["ref"] and q["pin"]==h["pin"] and any(
                z in h["copper"] and s.intersects(h["copper"][z]) for z,s in q["copper"].items())
            for h in plated)]
    groups=[]
    for pad in group:
        try:
            groups.append(space.terminals(pad))
        except NoRoute as exc:
            exc.blocked_pad=[pad["ref"],pad["pin"]]
            raise
    if not plane and getattr(space,"wave",False):
        # A composite exposed pad may include top/bottom lands and several
        # plated holes. Only union actual same-face copper overlaps.
        from .ripup import contacts
        groups=contacts(group,groups)
    if getattr(space,"launch",None):
        r,k,t,hole=space.launch
        q=next(q for q in group if (q["ref"],q["pin"])==(r,k))
        if len(groups)!=len(group):raise NoRoute("Composite launch pad",net)
        x,y=hole[1]
        at=(x//space.step,y//space.step,0)
        start=tuple(v//space.step for v in t[2])+(0,)
        if (start not in groups[group.index(q)] or 1 not in space.faces or space.available()==0
                or not space.free(start,at) or not space.via(at)):
            raise NoRoute("Stale escape corridor",net)
        space.new_vias.append((x,y))
        tracks.append(t)
        groups[group.index(q)]={(*at[:2],1)}
    def drill(node):
        if not space.via(node) or space.available()==0:raise NoRoute("via location or count",net)
        space.new_vias.append(space.xy(node))
    def emit(path):
        points=simplify(space,path)
        used=set(points)
        inc=None
        for a,b in zip(points,points[1:]):
            if a[2]!=b[2]:
                drill(a)
                inc=None
                continue
            start,end=space.xy(a),space.xy(b)
            rejected=reject_step(start,end,inc,FACES[a[2]],space.width,space.policy,space.outline,[])
            if rejected or not space.free(a,b):raise NoRoute("path readback "+str(rejected),net)
            inc=heading(a,b)
            dx,dy=DIRECTIONS[inc]
            for i in range(1,max(abs(a[0]-b[0]),abs(a[1]-b[1]))):
                used.add((a[0]+i*dx,a[1]+i*dy,a[2]))
            tracks.append([net,a[2],list(start),list(end),space.width])
        return used
    if plane:
        ends=[((x//space.step,y//space.step,0),0) for x,y in space.new_vias]
        if space.share:
            for hole in plated:
                try:ends.extend((node,0) for node in space.terminals(hole) if node[2]==0)
                except NoRoute:pass
        waiting=[]
        for q,starts in zip(group,groups):
            if q["plated"]:continue
            shared=False
            if space.share and not thermal:
                for start in sorted(starts):
                    for tip,budget in sorted(ends,key=lambda t:dist(start,t[0])):
                        if tip[2]!=start[2]:continue
                        length=dist(start,tip)*space.step
                        if length+budget>space.plane_reach:continue
                        x,y,z=start
                        dx,dy=tip[0]-x,tip[1]-y
                        r=min(abs(dx),abs(dy))
                        a,b=r*((dx>0)-(dx<0)),r*((dy>0)-(dy<0))
                        for mid in ((x+a,y+b,z),(tip[0]-a,tip[1]-b,z)):
                            line=list(dict.fromkeys([start,mid,tip]))
                            if not all(space.free(i,j) for i,j in zip(line,line[1:])):continue
                            seg=LineString([space.xy(node) for node in line]) if len(line)>1 else None
                            if seg is not None and any(seg.intersection(LineString(t[2:4])).length>0 for t in tracks):continue
                            emit(line)
                            shared=True
                            break
                        if shared:break
                    if shared:break
            if shared:continue
            try:
                path=search(space,starts,set(),deadline,False,attempt,True)
            except NoRoute as exc:
                exc.blocked_pad=[q["ref"],q["pin"]]
                exc.earlier_plane_vias=len(space.new_vias)
                if space.share and not thermal and getattr(space,"retry_shared",False):
                    waiting.append((starts,exc))
                    continue
                raise
            emit(path)
            drill(path[-1])
            if space.share:
                ends.extend([(path[-1],0),(path[0],dist(path[0],path[-1])*space.step)])
        # Retry a trapped pad after the other same-net plane contacts exist.
        # Only terminate at a real plated pad or already drilled via. Restrict
        # the entire detour, not just its straight-line span.
        for starts,failure in waiting:
            goals={tip for tip,used in ends if used==0 and any(
                tip[2]==s[2] and dist(s,tip)*space.step<=space.plane_reach for s in starts)}
            if not goals:raise failure
            try:
                path=search(space,starts,goals,deadline,False,attempt)
            except NoRoute:
                raise failure
            if sum(dist(a,b)*space.step for a,b in zip(path,path[1:]))>space.plane_reach:
                raise failure
            if len(path)>1:
                seg=LineString([space.xy(node) for node in path])
                if any(t[1]==path[0][2] and seg.intersection(LineString(t[2:4])).length>0 for t in tracks):
                    raise failure
                emit(path)
            space.stats["shared_plane_recoveries"]+=1
        if len(space.new_vias)<thermal:raise NoRoute("PLANE-THERMAL-VIAS",net)
    else:
        tree=set(groups.pop(0 if getattr(space,"main_first",False) else attempt%len(groups)))
        first=True
        while groups:
            if getattr(space,'deferred',False):
                space.connected=(tracks.copy(),[[net,list(at)] for at in space.new_vias],len(groups))
            goals=groups[0] if first and getattr(space,"main_first",False) else set.union(*groups)
            first=False
            if getattr(space,"wave",False) and not space.aggressors:
                from .wave import path as wave_path
                path=wave_path(space,tree,goals,deadline,attempt)
            elif space.share and space.step<=100000 and not space.aggressors:
                from .grid import path as fast_path
                path=fast_path(space,goals,tree,deadline,attempt)[::-1] if len(groups)==1 and len(tree)>1 else fast_path(space,tree,goals,deadline,attempt)
            else:path=search(space,tree,goals,deadline,attempt=attempt)
            hit=next(i for i,g in enumerate(groups) if path[-1] in g)
            tree.update(groups.pop(hit))
            tree.update(emit(path))
    return tracks,[[net,list(at)] for at in space.new_vias]

def split_taps(tracks):
    """Represent a branch on the interior of a same-net segment as an explicit KiCad junction."""
    ends=defaultdict(set)
    for n,z,a,b,w in tracks:
        ends[n,z].update([tuple(a),tuple(b)])
    out=[]
    for n,z,a,b,w in tracks:
        dx,dy=b[0]-a[0],b[1]-a[1]
        along=dx*dx+dy*dy
        taps=[]
        for x,y in ends[n,z]:
            u,v=x-a[0],y-a[1]
            t=u*dx+v*dy
            if 0<t<along and u*dy==v*dx:taps.append((t,[x,y]))
        seq=[a,*[pt for _,pt in sorted(taps)],b]
        out.extend([n,z,p,q,w] for p,q in zip(seq,seq[1:]))
    return out

def require_report(d,cand,report,version):
    if (report.get("mode")!="strict" or report["verdict"]!="pass" or report["state_hash"]!=digest(cand)
            or version!=report["state_version"] or report.get("rule_signature")!=signature(d)
            or report.get("circuit_hash")!=digest(d.get("circuit_policy"))
            or report.get("route_first",[])!=d.get("route_first",[])
            or report.get("contract_hash")!=digest(d["c"])
            or report["report_hash"]!=digest({k:v for k,v in report.items() if k!="report_hash"})):
        raise ValueError("Stale or failed pre-route report")

def _route(d,cand,report,version,attempt,deadline,step=GRID,priority=(),skip=(),urgent=(),*,resume=None,negotiate=False,reuse=None):
    require_report(d,cand,report,version)
    c=d["c"]
    groups=defaultdict(list)
    allpads=list(pads(d,cand["poses"]))
    for q in allpads:
        q["copper"]=pad_geometry(q,cand["poses"][q["ref"]])
        if q["net"]:groups[q["net"]].append(q)
    through_majority=(bool(c["planes"]) and d.get("fabrication_version") and
                      sum(q["plated"] for q in allpads)>=.8*len(allpads))
    pin_bank=d.get("access_version")==23 and any(len(it["pins"])>=16 and
        it["fp"].startswith(("Package_QFP:","Package_DFN_QFN:")) for it in d["items"].values())
    dense=bool(d.get("regional") and step<=100000 and (len(allpads)>=100 or pin_bank))
    stats=Counter()
    exits=[]
    # A continuation starts with physical obstacles, never soft reservations
    # guessed for the original empty board.
    if resume is None and d.get("joint") and step<=100000:
        for pad in allpads:
            r,n=pad["ref"],pad["net"]
            if not n or pad["through"] or len(d["nets"][n])<2:continue
            pins=d["items"][r]["pins"]
            narrow=(d.get("decision_policy") and d.get("auto_fanout",{}).get("trigger")==r and len(pins)<16)
            fan=dense and len(pins)>=16 and len(pad["pin"]) and d['items'][r]['fp'].startswith(('Package_QFP:','Package_DFN_QFN:'))
            if not narrow and not fan and (len(pins)<16 or not set(pins.values())&set(d["joint"]["groups"]["phase"])):continue
            x,y=pad["x"],pad["y"]
            u,v=cand["poses"][r][:2]
            if (narrow or fan) and (x,y)==(u,v):continue
            a,b,f,g=pad["bbox"]
            dx,dy=((1 if x>u else -1),0) if f-a>g-b else (0,(1 if y>v else -1))
            if fan and abs((f-a)-(g-b))<100000:continue
            reach=max(f-a,g-b)//2+(480000 if fan else 780000)
            if d.get('launch_mode') in (4,5) and fan:reach+=650000
            exits.append([n,0,[x,y],[x+dx*reach,y+dy*reach],d["policy"][n]["width"]])
    bundles=[]
    pair_nets=set()
    joint=d.get("joint_version")
    if joint:
        from .coupled import bundles as channels_of
        bundles=[v for v in channels_of(d) if not any(n in skip or n in c["planes"] for pair in v for n in pair)]
        pair_nets={n for pairs in bundles for pair in pairs for n in pair}
    bank={}
    bank_log={}
    advanced=d.get("joint_search_version")==27
    adaptive=d.get('access_version')==23 and dense
    if dense:
        from . import pdn,ripup,topology
        protected=topology.protect(d)|set(priority)
        bank_exclude=protected
        if d.get("electrical_version"):
            # A reserved pad launch is useful even for protected inner legs.
            # Do not permit later rip-up of those already routed legs.
            channels={q["inner"] for q in d.get("fanout_order",{}).get("channels",[])}
            bank_exclude=protected-(channels-set(priority)-set(c["critical"])-set(c["widths"]))
        protected=protected|pair_nets
        if resume is not None:
            protected.update(resume)
        elif adaptive:
            from . import egress
            from .protection import important
            protected.update(important(d))
            if advanced and d.get("launch_mode",0)>=6:
                from .banks import grouped
                bank,bank_log=grouped(d,cand,allpads,step,protected,() if d.get("access_probe") else skip,
                                      exits,d["launch_mode"],deadline)
            elif d.get("launch_mode")==3:
                bank=ripup.escape_bank(d,cand,allpads,step,bank_exclude|pair_nets,skip,exits)
            else:
                bank=egress.reserve(d,cand,allpads,step,protected,() if d.get("access_probe") else skip,
                                    exits,d.get("launch_mode",0),deadline)
        else:bank=ripup.escape_bank(d,cand,allpads,step,bank_exclude|pair_nets,skip,exits)
    def rank(n):
        length=cand["nets"].get(n,{}).get("mst_mm",0)
        key=(len(groups[n]),length) if attempt==0 else (-len(groups[n]),length) if attempt==1 else (-length,0)
        front=d.get("route_first",[])
        if bank:
            key=(n in bank,length)
            if adaptive:
                style=d.get("access_order",0)
                topo=cand["topology"]["nets"].get(n,{})
                if style==1:key=(n in bank,-length)
                if style==2:key=(n in bank,-topo.get("crossings",0),length)
                if style==3:key=(n in bank,topo.get("crossings",0),length)
        return (n not in c["critical"],n not in priority,front.index(n) if n in front else len(front),urgent.index(n) if n in urgent else len(urgent),*key,n)
    done=dict(resume or {})
    frozen=set(done)
    stalled={}
    cache={}
    repairs=[]
    preferred={}
    quiet=set()
    if d.get("electrical_version"):
        from .electrical import width_preferences
        if not d.get("relax_reservation"):preferred=width_preferences(d,allpads)
        quiet=(set(d["joint"]["groups"]["analog"]+d["joint"]["groups"]["sense"])
               -set(d["power"]["supply"]+d["joint"]["groups"]["ground"]))
        quiet.update(row["inner"] for row in d.get("fanout_order",{}).get("channels",[]))
    if joint:
        from .protection import important
        watch=set(important(d))|pair_nets
    def draw(n,probe=None,reserve=True,*,paired_with=None,planar=False,pressure=None,release=False):
        if monotonic()>deadline:raise TimeoutError("Routing time budget")
        reserved=[t for t in exits if t[0]!=n and t[0] not in done and t[0] not in bank]
        seeds=[x for k,x in bank.items() if k!=n and k not in done]
        if release:
            # A soft reservation is not copper. Retain every completed route and all real obstacles.
            reserved=[t for t in exits if t[0]!=n and t[0] not in done]
            seeds=[]
        reserved.extend(x[2] for x in seeds)
        space=Space(d,cand,n,allpads,reserved+[t for ts,_ in done.values() for t in ts],
                    [x[3] for x in seeds]+[v for _,vs in done.values() for v in vs],step,
                    reserve_width=preferred.get(n,0) if reserve and probe is None else 0)
        if joint and not d.get("relax_reservation"):
            if n in watch and c["layers"]==4:
                space.voids=[(q["copper"][0],c["clearance"]+20000) for q in allpads
                    if q["through"] and 0 in q["copper"] and q["net"] not in c["planes"]]
                space.voids.extend((Point(at),space.radius+c["clearance"]+20000)
                        for k in done for _,at in done[k][1] if k not in c["planes"])
            if n not in watch and n not in c["planes"] and c["layers"]==4 and not probe:
                shadows=[(LineString([a,b]),space.radius+c["clearance"]+20000,k)
                           for k in done if k in watch for _,z,a,b,w in done[k][0]]
                if shadows:space.holes=Index(space.holes.rows+shadows,space.hits)
        if probe is not None:
            eligible,history_cost=probe
            full=space
            full.negotiate_vias=bool(joint)
            full.cache=cache
            fixed=[done[x] for x in done if x not in eligible]
            space=Space(d,cand,n,allpads,reserved+[t for ts,_ in fixed for t in ts],
                        [x[3] for x in seeds]+[v for _,vs in fixed for v in vs],step)
            space.cache=cache
            ripup.price(space,full,history_cost)
        space.cache=cache
        if d.get("fabrication_version") and c["layers"]==2:
            # Keep the copper adjacent to a critical trace available for the
            # later ground pour. It is a soft cost, never an assumed connection.
            guards=set(d["joint"]["groups"]["diff"]+d["joint"]["groups"]["clock"]+d["joint"]["groups"]["sense"])
            if joint:guards.update(watch)
            if guards and n not in guards and n not in d["joint"]["groups"]["ground"]:
                space.shadows=[(1-z,a,b,w) for key in done if key in guards for _,z,a,b,w in done[key][0]]
        space.wave=dense and n not in d["joint"]["groups"]["clock"]+d["joint"]["groups"]["diff"]
        if through_majority:
            # Dense through-hole boards can cross faces at existing plated pins.
            # Penalize optional layer changes but allow a necessary escape.
            space.via_price=max(630,round(1600*100000/step))
            stats["via_price"]=space.via_price
        if n in quiet:
            space.via_price=max(getattr(space,"via_price",0),round(650*100000/step))
            space.avoid_vias=True
            space.grid_via_price=space.via_price
        if pressure and n in pressure and space.wave:
            egress.corridor(space,pressure[n])
        space.launch=bank.get(n)
        space.deferred=n in deferred
        space.stats=stats
        space.retry_shared=negotiate and resume is not None
        if reuse and n in reuse["by_net"] and n in c["planes"] and not probe:
            space.plane_seed=reuse["by_net"][n]
        space.routed=set(done)
        # Bound the total excursion to an existing thermal hole or plane via.
        space.plane_reach=4_000_000
        if space.share and cand["search"]["style"]==2:space.plane_reach=5_200_000
        if d.get("fabrication_version") and n in c["planes"] and urgent:
            space.plane_reach=1_600_000
        if d.get("joint") and n in d["joint"]["groups"]["diff"]+d["joint"]["groups"]["clock"]:
            space.avoid_vias=True
        try:
            group=groups[n]
            link=next((row for row in d.get("circuit_policy",{}).get("links",[]) if row["net"]==n),None)
            if paired_with:
                from .coupled import endpoints
                group,space.main_first=endpoints(group,groups[paired_with])
                space.avoid_vias=True
                space.wave=True
                space.via_price=1900
                space.partner=[(z,LineString([a,b])) for _,z,a,b,w in done.get(paired_with,([],[]))[0]]
                if planar:space.policy=dict(space.policy,via_allowed=False)
            elif link:
                order=link["pads"]
                group=sorted(group,key=lambda q:order.index(k) if (k:=q["ref"]+"."+q["pin"]) in order else len(order))
            try:
                result=route_one(space,group,n in c["planes"],c["thermal"].get(n,0),deadline,attempt)
            except NoRoute:
                if getattr(space,"plane_seed",None):
                    # A bad seed may trap another contact. Roll back the whole plane before retrying.
                    space.plane_seed=None
                    space.new_vias.clear()
                    stats["plane_seed_rollbacks"]+=1
                    result=route_one(space,group,True,c["thermal"].get(n,0),deadline,attempt)
                else:
                    if not space.launch:raise
                    space.launch=None
                    space.new_vias.clear()
                    result=route_one(space,group,False,0,deadline,attempt)
                    stats["released"]+=1
            if probe is not None:
                if pressure is not None:return egress.conflicts(full,result,eligible,pressure)
                return ripup.conflicts(full,result,eligible)
            done[n]=result
        except NoRoute as exc:
            if adaptive and not release and seeds and not paired_with and not probe:
                stats["reservation_rechecks"]+=1
                try:
                    draw(n,reserve=reserve,pressure=pressure,release=True)
                    stats["reservation_yields"]+=1
                    return
                except NoRoute as inner:
                    space.hits.update(getattr(inner,"obstacles",{}))
            if reserve and n in preferred and probe is None:
                stats["width_fallbacks"]+=1
                return draw(n,reserve=False,pressure=pressure,release=release)
            if hasattr(space,"connected"):exc.connected=space.connected
            exc.obstacles=space.hits
            raise
    pending=sorted((n for n in groups if n not in frozen),key=rank)
    if quiet and not d.get("relax_reservation"):
        pending.sort(key=lambda n:0 if n in priority or n in c["critical"] else 1 if n in quiet else 2)
    deferred=[]
    if dense:
        stats["reserved_escapes"]=len(bank)
        # Exposed thermal islands have only a few viable escapes. Join their
        # supply trees before occupying the surrounding corridors.
        thermal_nets={q['net'] for q in allpads if q["plated"] and q['net']
                      and any(t["pin"]==q["pin"] and not t['plated'] and t["ref"]==q["ref"] for t in allpads)}
        pending.sort(key=lambda n:(n not in c['critical'] and n not in priority,n not in thermal_nets,
                                  n in d['joint']['groups']['ground']))
        ref=pdn.reference(d)
        if ref and ref in pending and ref in c["planes"] and d.get("fabrication_version"):
            pending.remove(ref)
            # Sensitive pin banks go first. Reserve ground before other
            # fanouts and supply trees occupy the drillable regions.
            ahead=set(d.get("fanout_order",{}).get("sequence",[]))|set(c["critical"])|set(priority)
            if adaptive and d.get("access_order")==3:ahead.update(d["joint"]["groups"]["supply"])
            pending.insert(sum(n in ahead for n in pending),ref)
            stats["reserved_reference_pads"]=len(groups[ref])
        elif ref and ref in pending and ref not in priority:
            pending.remove(ref)
            pending.append(ref)
            deferred.append(ref)
    if resume is not None and priority:
        # The caller owns the order of independent repair nets. Coupled
        # channels still commit atomically before ordinary nets.
        rank_requested={n:i for i,n in enumerate(priority)}
        pending.sort(key=lambda n:rank_requested.get(n,len(priority)))
    rails=[]
    if advanced and dense and bank_log:
        from .banks import prewire
        rails=prewire(d,pending,groups,d.get("access_order",0))
        protected.update(rails)
    spine={}
    def progress(n):
        record=dict(**(dict(bank=bank_log,spine=spine) if bank_log else {}),target=n,completed=len(done),order=list(done),deferred=deferred,local_repairs=repairs,stats=dict(stats))
        if resume is not None:
            record.update(retained=sorted(frozen),stalled=stalled)
        if d.get("review_evidence"):
            # Provisional obstacles only. Never an accepted board.
            record["partial_copper"]=dict(tracks=[t for ts,_ in done.values() for t in ts],
                                          vias=[v for _,vs in done.values() for v in vs])
        return record
    pair_log=[]
    if bundles:
        from .coupled import paired
        for pairs in bundles:
            legs={n for pair in pairs for n in pair}
            if legs<=frozen:continue
            if legs&frozen:raise ValueError("Split frozen differential channel")
            try:
                pair_log.append(paired(pairs,draw,done,deadline))
            except (NoRoute,TimeoutError) as exc:
                if resume is not None:
                    exc.net=getattr(exc,"net",None) or pairs[0][0]
                    exc.progress=progress(exc.net)
                raise
        pending=[n for n in pending if n not in pair_nets]
    tail=[]
    if rails:
        from .banks import seal
        boundary=max((i+1 for i,n in enumerate(pending) if n in rails and n not in deferred and n not in skip),default=0)
        pending,tail=pending[:boundary],pending[boundary:]
    history=Counter()
    while pending or tail:
        if not pending:
            spine=seal(done,rails)
            pending,tail=tail,[]
        net=pending.pop(0)
        if net in skip or (len(groups[net])<2 and net not in c["planes"]):continue
        try:draw(net)
        except TimeoutError as exc:
            exc.net=net
            exc.progress=progress(net)
            raise
        except NoRoute as first:
            if resume is not None:
                # Try independent outstanding nets even if the first one fails.
                # No automatic rip-up of either the old or newly routed copper.
                hits=dict(Counter(getattr(first,"obstacles",{})).most_common(12))
                stalled[net]=dict(reason=str(first).removeprefix(net+" "),hits=hits)
                if hasattr(first,"blocked_pad"):
                    stalled[net]["blocked_pad"]=first.blocked_pad
                    stalled[net]["earlier_plane_vias"]=getattr(first,"earlier_plane_vias",0)
                repairs.append(dict(target=net,blockers=hits,protected=sorted(frozen.intersection(hits))))
                continue
            if d.get("access_probe") and (not adaptive or len(repairs)>=4):
                first.progress=progress(net)
                raise
            if dense:
                try:
                    limit=5 if d.get("access_probe") else 20
                    if adaptive and egress.negotiate(net,done,protected,draw,repairs,deadline,limit):continue
                    if ripup.repair(net,first,done,protected,draw,repairs,deadline):continue
                    if bank and not adaptive and ripup.negotiate(net,done,protected,draw,repairs[-1],deadline):continue
                except TimeoutError as exc:
                    exc.net=net
                    exc.progress=progress(net)
                    raise
                if net in deferred and not pending and hasattr(first,'connected'):
                    ts,vs,gaps=first.connected
                    done[net]=ts,vs
                    stats['requires_fill']=gaps
                    break
                first.progress=progress(net)
                raise
            if d.get("joint") and step<=100000 and len(repairs)<16:
                history[net]+=1
                fixed=set(d["route_first"])|pair_nets
                saved=list(done)
                start=next((i for i,x in enumerate(saved) if x not in fixed),len(saved))
                back=history[net]
                ix=max(0,start-((back-1)*4)) if net not in fixed else max(0,len(saved)-4*back)
                ix=max(ix,max((i+1 for i,n in enumerate(saved) if n in pair_nets),default=0))
                if ix<len(saved) and back<=4:
                    pending=[net,*saved[ix:],*pending]
                    for x in saved[ix:]:del done[x]
                    repairs.append(dict(target=net,reordered=saved[ix:],reason=str(first)))
                    continue
            hits=getattr(first,"obstacles",{})
            blockers=sorted((n for n in hits if n in done and n not in pair_nets),key=lambda n:(n in c["critical"],-hits[n],n))
            for blocked in blockers[:2]:
                saved=done.copy()
                del done[blocked]
                try:
                    draw(net)
                    draw(blocked)
                except NoRoute:
                    done=saved
                    continue
                repairs.append(dict(target=net,ripped=blocked,preserved=sorted(set(saved)-{blocked})))
                break
            else:raise first
    if stalled and negotiate and resume is not None and dense:
        # Work only inside the explicitly open set. Each retry is transactional.
        # A failed exchange must not replace one completed net with another.
        from . import egress
        locked=frozen | pair_nets
        for net in list(stalled):
            if monotonic()>=deadline:break
            exc=NoRoute(stalled[net]["reason"],net)
            exc.obstacles=stalled[net]["hits"]
            saved=done.copy()
            offset=len(repairs)
            try:
                local_end=min(deadline,monotonic()+max(1.,(deadline-monotonic())/len(stalled)))
                fixed=ripup.repair(net,exc,done,locked,draw,repairs,local_end)
                # Retry a real conflict at a different location, rather than
                # permuting identical routes indefinitely. Discard probe copper.
                if not fixed and net not in c["planes"] and set(done)-locked-set(c["planes"]):
                    fixed=egress.negotiate(net,done,locked|set(c["planes"]),draw,repairs,local_end,limit=6)
                if fixed:
                    if set(done)!=set(saved)|{net} or any(saved[k]!=done[k] for k in locked if k in saved):
                        raise ValueError("Repair changed frozen routing or lost a completed net")
                    del stalled[net]
            except TimeoutError:
                if done!=saved:raise ValueError("Incomplete negotiation rollback")
                stalled[net]["exchange_timeout"]=True
            if net in stalled:
                if done!=saved:raise ValueError("Failed exchange changed routing")
                stalled[net]["exchange_trials"]=sum(len(v.get("trials",[])) for v in repairs[offset:])
                stalled[net]["probe_conflicts"]=[s for v in repairs[offset:] for s in v.get("chain",[])]
    if stalled:
        n=next(iter(stalled))
        exc=NoRoute(stalled[n]["reason"],n)
        exc.progress=progress(n)
        raise exc
    if rails:
        if not spine:spine=seal(done,rails)
        if spine["hash"]!=seal(done,list(spine["rails"]))["hash"]:
            raise NoRoute("Protected power tree modified")
    tracks=[t for ts,_ in done.values() for t in ts]
    vias=[v for _,vs in done.values() for v in vs]
    # At a pad, independently generated tree branches can still meet at 90°.
    # Preserve pad connectivity by limiting the cut to the immediate neighbourhood.
    tracks=([t for t in tracks if t[0] in frozen]+
            split_taps([t for t in tracks if t[0] not in frozen]))
    changes=bevel(tracks,vias,set(done)-frozen,maximum=200000)
    return dict(tracks=tracks,vias=vias,
                routing=dict(algorithm="octile-heading-a-star",grid_nm=step,attempt=attempt,
                             order=list(done),local_repairs=repairs,bevels=changes,
                             **(dict(bank=bank_log,spine=spine) if bank_log else {}),
                             **({"paired":pair_log} if pair_log else {}),
                             **(dict(wave=dict(stats),deferred=deferred) if dense else {})))


def routing_step(d,cand,step=100000):
    fine=(d.get("regional") and step==100000 and
          all(x<=100000000 for x in cand['size']) and
          any((i["fp"].startswith("Package_QFP:") and len(i["pins"])>=32) or
              (d.get("access_version")==23 and len(i["pins"])>=16 and
               i["fp"].startswith(("Package_QFP:","Package_DFN_QFN:"))) for i in d["items"].values()))
    return 50000 if fine else step

def escape_retries(d,cand):
    """Retry dense banks under the existing per-pose deadline. No new board writes."""
    common=[(4,0),(4,2),(3,0),(5,1)]
    if d.get("placement_version")!=25 or d.get("access_version")!=23:return common
    if d.get("joint_search_version")==27:
        return [(6,0),(4,0),(7,0),(8,0),(6,1),(9,2),(10,0),(6,2),(7,1),(8,2)]+common+[(3,2),(0,0),(1,2),(2,1)]
    linked=cand.get("search",{}).get("coordination",{}).get("kind")=="joint"
    advanced=d.get("exploration_version")==26
    if linked or advanced:common.extend([(5,1),(4,3),(5,2),(3,1),(4,1),(5,3)])
    if advanced:
        # Sweep bank parity, full reservations, and independent crossing orders.
        common.extend([(3,2),(5,0),(3,3),(0,0),(1,2),(2,1),(2,0),(0,3),(1,1),(4,0)])
    return common

def contested_order(prior,blocked,protected):
    """Order past failures by progress, then promote competing unprotected exits."""
    from collections import Counter
    ranked=sorted(reversed(prior),key=lambda t:-t["completed"])
    nets=[t["net"] for t in ranked if t.get("net") and t["net"] not in protected]
    counts=Counter()
    for r in blocked:
        if r.get("target") in nets:
            counts.update({k:v for k,v in (r.get("blockers") or {}).items() if k not in protected})
    return list(dict.fromkeys(nets+[k for k,_ in counts.most_common(4)]))

def route(d,cand,report,version,attempt,deadline,step=GRID,priority=(),skip=()):
    """Same placement, fixed deadline. Promote trapped nets only after local rollback."""
    if routing_step(d,cand,step)==step:
        try:
            raw=_route(d,cand,report,version,attempt,deadline,step,priority,skip)
        except NoRoute as exc:
            if not d.get("electrical_version") or monotonic()+1>=deadline:raise
            # Back out only the optional width reservation. Preserve the rule
            # signature, critical-net priority, actual contract and time cap.
            retry=_route(dict(d,relax_reservation=True),cand,report,version,attempt,deadline,step,priority,skip)
            retry["routing"]["width_retry"]=dict(net=exc.net,reason=str(exc))
            raw=retry
        if d.get("joint_version"):
            from .coupled import shortcuts
            raw=shortcuts(d,cand,raw,deadline)
        return raw
    prior=[]
    urgent=[]
    best=None
    schedules=escape_retries(d,cand)
    for retry in range(len(schedules) if d.get("electrical_version") else 3):
        try:
            context=d
            if d.get("access_version")==23:
                launch,order=schedules[retry]
                if retry>=4:
                    if monotonic()+1>=deadline:break
                    # Prioritize the last obstruction while retaining earlier blocked exits.
                    if d.get("exploration_version")==26 and retry>=6:
                        from .protection import important
                        frozen=set(important(d))|set(d["c"]["critical"])|set(d["c"]["planes"])|set(priority)
                        urgent=contested_order(prior,best[2].get("local_repairs") or [],frozen)
                        if retry%3==1:urgent=urgent[::-1]
                        if retry%3==2:urgent=urgent[:1]
                    else:urgent=list(dict.fromkeys(urgent[::-1]))
                context=dict(d,launch_mode=launch,access_order=order)
                if d.get("joint_search_version")==27:
                    tally=Counter(s["net"] for s in prior if s.get("net"))
                    repeat=[n for n,k in tally.most_common() if k>=2]
                    context["conflict_nets"]=list(dict.fromkeys(repeat+d.get("conflict_nets",[])))
                    if retry>=2:urgent=list(dict.fromkeys(context["conflict_nets"]+urgent))
                    elif retry==1:urgent=[]
            elif d.get("electrical_version") and retry:
                # A reserved pair can seal the whole GPIO bank. Generate a provisional
                # globally feasible route, then contest the pair as one transaction.
                context=dict(d,electrical_version=None,joint_version=None)
                if retry==1:urgent=[]
            raw=_route(context,cand,report,version,attempt,deadline,50000,priority,skip,urgent)
            if d.get("access_version")==23:raw["routing"].update(launch_mode=context["launch_mode"],access_order=context["access_order"])
            elif context is not d:raw["routing"]["launch_retry"]="standard-cost"
            if d.get("joint_version"):
                from .coupled import polish,shortcuts
                raw=shortcuts(d,cand,polish(d,cand,raw,deadline),deadline)
            raw["routing"]["restarts"]=prior
            return raw
        except (NoRoute,TimeoutError) as exc:
            info=getattr(exc,"progress",{})
            n=getattr(exc,"net",None)
            prior.append(dict(net=n,reason=str(exc),completed=info.get("completed",0),
                              attempts=len(info.get("local_repairs",[])),stats=info.get("stats")))
            if d.get("exploration_version")==26 and d.get("access_version")==23:
                prior[-1].update(launch=launch,order=order,urgent=list(urgent))
            if d.get("joint_search_version")==27:
                from .bottlenecks import blocking
                prior[-1].update(blocked=blocking(info,n),bank=info.get("bank",{}).get("hash"),
                                 spine=info.get("spine",{}).get("hash"))
            if best is None or prior[-1]["completed"]>best[0]:best=prior[-1]["completed"],exc,info
            if not n or (n in urgent and not d.get("joint_version")) or isinstance(exc,TimeoutError):break
            urgent.append(n)
    _,failure,info=best
    failure.progress=dict(info,restarts=prior)
    raise failure


def simplify_copper(tracks,vias,allowed):
    from collections import defaultdict
    import math
    points={(n,tuple(a)) for n,a in vias}
    edits=[]
    grouped=defaultdict(list)
    for i,(n,z,a,b,w) in enumerate(tracks):
        if n in allowed:grouped[n,z,w].append((i,LineString([a,b])))
    drop=set()
    for (n,z,w),rows in grouped.items():
        tree=STRtree([s for i,s in rows])
        for i,s in rows:
            for j in tree.query(s,predicate="covered_by"):
                other,line=rows[j]
                if line.length>s.length or (other<i and line.equals(s)):
                    edits.append(dict(kind="covered_segment",net=n,layer=z,segment=tracks[i][2:4]))
                    drop.add(i)
                    break
    tracks[:]=[t for i,t in enumerate(tracks) if i not in drop]
    def cross(p,q):return p[0]*q[1]-p[1]*q[0]
    def sub(a,b):return tuple(x-y for x,y in zip(a,b))
    def heading(u):return tuple((x>0)-(x<0) for x in u)
    for _ in range(len(tracks)):
        nodes=defaultdict(list)
        for i,(n,z,a,b,w) in enumerate(tracks):
            for p,v in ((a,b),(b,a)):nodes[n,z,tuple(p)].append((i,v,w))
        changed=False
        for (n,z,j),links in nodes.items():
            if n not in allowed or len(links)!=2 or (n,j) in points:continue
            (i,a,w),(k,b,v)=links
            if w!=v or i==k:continue
            if not cross(sub(a,j),sub(b,j)) and heading(sub(a,j))==heading(sub(j,b)):
                tracks[i]=[n,z,a,b,w]
                tracks.pop(k)
                edits.append(dict(kind="join_straight",net=n,layer=z,xy=j))
                changed=True
                break
            # Snap the last dog-leg to the via axis within one DSN rounding unit.
            if math.dist(j,b)<math.dist(j,a):i,k,a,b=k,i,b,a
            if (n,tuple(a)) not in points or math.dist(j,a)>100 or (n,tuple(b)) in points:continue
            others=nodes[n,z,tuple(b)]
            if len(others)!=2:continue
            if not any(rec[0]!=k for rec in others):continue
            t,c,width=next(rec for rec in others if rec[0]!=k)
            if width!=w:continue
            u,v=heading(sub(b,j)),heading(sub(b,c))
            denom=cross(u,v)
            if not denom or cross(sub(c,a),v)%denom:continue
            dist=cross(sub(c,a),v)//denom
            new=[a[o]+u[o]*dist for o in range(2)]
            if math.dist(new,b)>200 or dist<=0 or heading(sub(new,c))!=v:continue
            tracks[t]=[n,z,c,new,w]
            tracks[k]=[n,z,new,a,w]
            tracks.pop(i)
            edits.append(dict(kind="via_entry_quantization",net=n,layer=z,old=[b,j],new=new))
            changed=True
            break
        if not changed:break
    return edits
