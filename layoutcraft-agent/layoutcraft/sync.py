"""A two-lane frontier for planar pair escapes and a refill-aware return pass.

All proposals are alternatives to a complete routed board. The only authoritative
score is the one computed after a new refill and independent verification.
"""
from collections import defaultdict,Counter
from copy import deepcopy
from math import dist
from time import monotonic
import shapely as sh
from .project import MM
from .rulebook import heading,allowed_turn,OFFSET
from .router import Space,NoRoute
from .contacts import identify,measure
from .coupled import connected_gap
from .power_metrics import Metal
from .pdn_metrics import grounded
from .pdn import reference

def compact(v):
    return {s:{k:x for k,x in row.items() if k!='sections'} for s,row in v.items()}

def pair_losses(before,after):
    if before.keys()!=after.keys():return ["contact_set"]
    out=[]
    for ref,ports in before.items():
        nxt=after[ref]
        if set(ports)!={"A","B"} or set(nxt)!=set(ports):
            out.append(ref+":incomplete")
            continue
        for side,old in ports.items():
            new=nxt[side]
            for name in ("skew_mm","gap_mm","largest_connected_gap_mm","near_1mm_pct","covered_pct","unreached_returns"):
                x,y=old.get(name),new.get(name)
                if x is None or y is None or (y<x if name.endswith("_pct") else y>x):
                    out.append(ref+":"+side+":"+name)
            a,b=old.get("layer_changes",[]),new.get("layer_changes",[])
            if len(a)!=2 or len(b)!=2 or any(x<y for x,y in zip(a,b)):
                out.append(ref+":"+side+":layer_changes")
    return out

def score(ports):
    # Worst plug orientation first. Never take one contact from each orientation.
    return (max(t["skew_mm"] for t in ports.values()),sum(t["skew_mm"] for t in ports.values()),
            max(t["gap_mm"] for t in ports.values()),-min(t["near_1mm_pct"] for t in ports.values()))

def straight(points):
    result=[]
    for p in points:
        if result and p==result[-1]:continue
        if len(result)>1 and heading(result[-2],result[-1])==heading(result[-1],p):result.pop()
        result.append(p)
    return result

def segments(points):
    return list(zip(points,points[1:]))

def legal(space,points):
    incoming=None
    for a,b in segments(points):
        turn=heading(a,b)
        if not allowed_turn(incoming,turn) or not space.free(a,b):return False
        incoming=turn
    return True

def joint_step(spaces,paths,gap):
    """Advance both heads or neither, including opposite edges swept in this move."""
    if any(not legal(sp,p) for sp,p in zip(spaces,paths)):return False
    lines=[sh.LineString([sp.xy(pt) for pt in p]) for sp,p in zip(spaces,paths)]
    return lines[0].distance(lines[1])>gap

def clearance(spaces):
    return (sum(sp.width for sp in spaces)/2+1000+
        max(max(sp.policy["track_gap"],sp.policy["pair_gaps"].get(spaces[1-i].net,0))
            for i,sp in enumerate(spaces)))

def tracks(sp,points):
    return [[sp.net,u[2],list(sp.xy(u)),list(sp.xy(v)),sp.width] for u,v in segments(points)]

def planar_front(spaces,pins):
    for inward in (0,1,2):
        yield from advance(spaces,pins,inward)

def advance(spaces,pins,inward):
    """Paired breakout on a straight row of interleaved contacts.
    State at a station is (longitudinal position, both lateral positions).
    Bend and split positions use the same station for both polarities.
    """
    points=[tuple(next(iter(sp.terminals(q))) for q in side) for sp,side in zip(spaces,pins)]
    if len({q[2] for row in points for q in row})!=1:return
    z=points[0][0][2]
    axis=next((k for k in (0,1) if len({v[k] for row in points for v in row[:2]})==1),None)
    if axis is None:return
    base=points[0][0][axis]
    sign=1 if points[0][2][axis]>base else -1
    def node(u,v):
        return (base+sign*v,u,z) if axis==0 else (u,base+sign*v,z)
    target=[(t[1-axis],sign*(t[axis]-base)) for a,b,t in points]
    width=min(q[1] for q in target)
    if width<=4:return
    bounds=sorted((u[1-axis],i,j) for i,row in enumerate(points) for j,u in enumerate(row[:2]))
    if [x[1] for x in bounds[:2]]!=[x[1] for x in bounds[2:]]:return
    if len({u for u,i,j in bounds})!=4:return
    outer={i:u for u,i,j in [bounds[0],bounds[-1]]}
    inner={i:u for u,i,j in bounds[1:3]}
    toward=[1 if inner[i]>outer[i] else -1 for i in range(2)]
    for i in (0,1):
        outer[i]+=inward*toward[i]
        inner[i]-=inward*toward[i]
        if not all(q["copper"][z].covers(sh.Point(spaces[i].xy(node(u,0)))) for q,u in zip(pins[i],[inner[i],outer[i]])):return
    pitch=min(abs(outer[i]-inner[i]) for i in range(2))
    step=spaces[0].step
    gap=clearance(spaces)
    extent=max(max(abs(q["copper"][z].bounds[axis+k]-base*step) for k in (0,2))
               for row in pins for q in row[:2])
    reach=int((extent+max(s.width/2+s.policy["pad_gap"]+1000 for s in spaces))//step)+1
    if reach>=width or pitch<4:return
    # Mutually exclusive bridges to opposite sides of the pad row. Expand the
    # outgoing lane pair as a unit, testing mutual clearance before extending.
    slopes=sorted(set([0,1,2,3,pitch//4,pitch//3,pitch//2]))
    for near in (0,1):
        far=1-near
        for delta in slopes:
            for off in slopes:
                a=[off,off]
                a[near]=delta
                station=reach+max(a)
                touch=[outer[i]+a[i]*toward[i] for i in range(2)]
                starts=[straight([node(outer[i],0),node(outer[i],station-a[i]),node(touch[i],station)]) for i in range(2)]
                if not joint_step(spaces,starts,gap):continue
                change=[abs(u-touch[i]) for i,(u,v) in enumerate(target)]
                last=min(v-change[i] for i,(u,v) in enumerate(target))
                if last<=station:continue
                for fan in sorted({station+1,(last+station+1)//2,last}):
                    paths=[]
                    for i,(u,v) in enumerate(target):
                        paths.append(straight(starts[i]+[node(touch[i],fan),node(u,fan+change[i]),node(u,v)]))
                    if not joint_step(spaces,paths,gap):continue
                    for cut in sorted({1,2,3,4,5,6,7,8}):
                        u=inner[near]
                        h=toward[near]
                        bend=min(station-reach+4,abs(u-touch[near])//2,station-1)
                        branch=straight([node(u,0),node(u,station-bend),node(u-h*bend,station),
                                         node(touch[near],station)])
                        # A shallow arch around the opposing land. No right-angle bend.
                        u=inner[far]
                        h=toward[far]
                        side=straight([node(u,0),node(u,-reach+cut),node(u-h*cut,-reach),
                                       node(outer[far]+h*cut,-reach),node(outer[far],-reach+cut),node(outer[far],0)])
                        arms=[side,side]
                        arms[near]=branch
                        if not joint_step(spaces,arms,gap):continue
                        lines=[[sh.LineString([s.xy(pt) for pt in path]) for path in (paths[i],arms[i])]
                               for i,s in enumerate(spaces)]
                        if any(l[0].intersection(l[1]).geom_type!='Point' for l in lines):continue
                        if any(lines[i][0].distance(lines[1-i][1])<=gap for i in (0,1)):continue
                        trial=[tracks(spaces[i],paths[i])+tracks(spaces[i],arms[i]) for i in range(2)]
                        yield dict(near=near,entry=inward,offsets=a,station=station,fan=fan,cut=cut),trial

def footprint(lines):
    return sum(dist(t[2],t[3]) for t in lines)/MM

def leg_geometry(legs):
    pair=[sh.union_all([sh.LineString([a,b]) for _,z,a,b,w in leg]) for leg in legs]
    return 100*sum(g.intersection(pair[1-i].buffer(MM)).length for i,g in enumerate(pair))/sum(t.length for t in pair)

def frontier(d,p,wire,board,pads,port,chain,end):
    """Collapse joint geometry into per-orientation path lengths before committing copper."""
    first=chain[0]
    nets=[q[0] for q in first]
    keep=[t for t in wire['tracks'] if t[0] not in nets]
    base=[[t for t in wire['tracks'] if t[0]==n] for n in nets]
    if any(v[0] in nets for v in wire['vias']) or any(len(d["nets"][n])!=3 for n in nets):return
    if any(not leg for leg in base) or len({t[1] for leg in base for t in leg})!=1:return
    bypad={(q["ref"],q["pin"]):q for q in pads}
    pins=[[bypad[port,s+str(6+i)] for s in 'AB']+[bypad[t[2]]] for i,t in enumerate(first)]
    if any(len(q['copper'])!=1 for row in pins for q in row):return
    pitch=wire['routing']['grid_nm']
    spaces=[Space(d,p,n,pads,keep,wire['vias'],pitch) for n in nets]
    if any(t[4]!=spaces[i].width for i,q in enumerate(base) for t in q):return
    lengths=list(map(footprint,base))
    initial=measure(board,d,port,chain)
    orig=compact(initial)
    log=dict(port=port,nets=nets,before=orig,valid=0,choices=[],rejected=Counter(),adopted=False)
    remaining=[[sum(t[j]['length_mm'] for t in initial[s]['sections'][1:]) for j in (0,1)] for s in 'AB']
    # Shortest paths in the proposal graph are measured separately at *both*
    # contacts. A node inside a pad is a valid tap. No alternate plug swap.
    original=[t for t in board["tracks"] if t["net"] not in {d['net_aliases'].get(n,n) for n in nets}]
    names=['F.Cu','B.Cu']
    from .contacts import path
    aliases=d['net_aliases']
    def project(legs):
        new=[dict(net=aliases.get(n,n),layer=names[z],a=[v+OFFSET for v in a],b=[v+OFFSET for v in b],
                width=w,length=dist(a,b),arc=False) for leg in legs for n,z,a,b,w in leg]
        return dict(board,tracks=original+new)
    previous=leg_geometry(base)
    seen=set()
    possible=[]
    for params,legs in planar_front(spaces,pins):
        if monotonic()>end:break
        ident=str(legs)
        if ident in seen:continue
        seen.add(ident)
        log["valid"]+=1
        totals=list(map(footprint,legs))
        reason=None
        if any(round(a,5)>round(b,5) for a,b in zip(totals,lengths)):reason="leg_length"
        elif abs(totals[0]-totals[1])>abs(lengths[0]-lengths[1])+1e-6:reason="leg_skew"
        elif leg_geometry(legs)<previous-1e-6:reason="near"
        if reason:
            log["rejected"][reason]+=1
            continue
        proposed=project(legs)
        near_metal=Metal(dict(proposed,planes=[],vias=[],pads=[q for q in board["pads"] if q["ref"] in
            {port,first[0][2][0]}],tracks=proposed["tracks"][len(original):]),aliases)
        skew=[]
        for slot,s in enumerate("AB"):
            spans=[remaining[slot][i]+path(near_metal,n,(port,s+str(i+6)),first[i][2])["length_mm"] for i,n in enumerate(nets)]
            skew.append(abs(spans[0]-spans[1]))
        if any(round(x,5)>orig[s]['skew_mm']+1e-5 for s,x in zip('AB',skew)):
            log['rejected']['contact_skew']+=1
            continue
        possible.append(((max(skew),sum(skew),sum(totals)),params,legs))
    for key,params,legs in sorted(possible,key=lambda v:v[0])[:18]:
        if monotonic()>=end:break
        measures=compact(measure(project(legs),d,port,chain))
        why=pair_losses({port:orig},{port:measures})
        log['choices'].append(dict(state=params,after=measures,losses=why))
        if why or score(measures)>=score(orig):continue
        from .router import split_taps
        log.update(adopted=True,selected=len(log["choices"])-1)
        wire['tracks']=keep+split_taps(legs[0]+legs[1])
        break
    log["rejected"]=dict(log["rejected"])
    return log

