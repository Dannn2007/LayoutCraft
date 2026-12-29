"""Measure both Type-C USB 2.0 contact pairs separately on a read-back board.

Evaluate one signal chain at a time. A short stub or the other contact on a
reversible plug must never replace a selected pad. No delay or impedance claim.
"""
import json, sys
from pathlib import Path
import heapq
from collections import defaultdict
from math import dist
import shapely as sh
from .power_metrics import Metal,MM,polygon
from .project import sha
from .pdn_metrics import grounded
from .pdn import reference
from .coupled import connected_gap,bundles

def path(m,n,start,end):
    graph=defaultdict(dict)
    pts=defaultdict(set)
    for z in m.faces:
        for t in m.tracks[n,z]:
            assert not t["arc"]
            pts[z].update((tuple(t["a"]),tuple(t["b"])))
    for at,zs in m.drills[n]:
        for z in zs:pts[z].add(tuple(at))
        for z in zs:
            for w in zs:
                if w!=z:graph[z,*at][w,*at]=0
    # A straight run may cross a pad without ending in it. Split only the
    # measured centreline, at a point actually inside this pad on this layer.
    # Keep existing taps when present so old endpoint measurements are stable.
    for z in m.faces:
        for pad,poly in m.pads[n,z]:
            if (pad['ref'],pad['pin']) not in (start,end):continue
            shape=polygon(poly)
            if any(shape.covers(sh.Point(pt)) for pt in pts[z]):continue
            centre=sh.Point(pad["at"])
            for t in m.tracks[n,z]:
                line=sh.LineString([t['a'],t['b']])
                if not line.length:continue
                tap=line.interpolate(line.project(centre))
                if shape.contains(tap) and line.covers(tap):
                    pts[z].add((tap.x,tap.y))
    for z in m.faces:
        for t in m.tracks[n,z]:
            a,b=t['a'],t['b']
            line=sh.LineString([a,b])
            nodes=sorted((pt for pt in pts[z] if line.covers(sh.Point(pt))),key=lambda q:dist(a,q))
            for u,v in zip(nodes,nodes[1:]):
                graph[z,*u][z,*v]=graph[z,*v][z,*u]=dist(u,v)
    def pins(term):
        return {(z,*pt) for z in m.faces for pad,poly in m.pads[n,z]
                if (pad['ref'],pad['pin'])==term for pt in pts[z] if polygon(poly).covers(sh.Point(pt))}
    queue=[(0,0,[pt]) for pt in sorted(pins(start))]
    endpts=pins(end)
    seen=set()
    while queue:
        length,count,route=heapq.heappop(queue)
        now=route[-1]
        if now in seen:continue
        seen.add(now)
        if now in endpts:
            return dict(net=n,trace=route,start=start,end=end,length_mm=round(length/MM,6),transitions=count)
        for other,w in graph[now].items():
            if other not in seen:heapq.heappush(queue,(length+w,count+(now[0]!=other[0]),route+[other]))
    raise ValueError(f"Cannot trace {n} from {start} to {end} on the read-back geometry")

def identify(d):
    """Recognise complete A6/B6, A7/B7 pairs and follow paired nets through common parts."""
    for group in bundles(d):
        a,b=group[0]
        contacts={r for r,k in d["nets"][a] if k=="A6"}&{r for r,k in d["nets"][b] if k=="A7"}
        for r in sorted(contacts):
            item=d["items"][r]
            if "usb" not in (item["fp"]+" "+item.get("value","")).lower():continue
            if any(item["pins"].get(s+str(i))!=net for s in "AB" for i,net in ((6,a),(7,b))):
                raise ValueError(f"{r} has an incomplete or ambiguous USB contact pair")
            current=r
            chain=[]
            for plus,minus in group:
                device_sets=[{ref for ref,pin in d['nets'][net]} for net in (plus,minus)]
                common=device_sets[0]&device_sets[1]
                if current not in common or len(common)!=2:raise ValueError(f"Ambiguous endpoints for {plus} and {minus}")
                other,=common-{current}
                def pin(net,ref):
                    pins=[pad for component,pad in d["nets"][net] if component==ref]
                    if len(pins)!=1:raise ValueError(f"Ambiguous signal pads on {ref} for {net}")
                    return (ref,pins[0])
                chain.append([(net,None if not chain else pin(net,current),pin(net,other)) for net in (plus,minus)])
                current=other
            yield r,chain

def measure(b,d,connector,chain):
    m=Metal(b,d["net_aliases"])
    n=reference(d)
    if not n or len(m.faces) not in (2,4):raise ValueError('No supported ground reference')
    grounds,_,missing=grounded(m,n,sorted(set(map(tuple,d["nets"][n]))))
    other={"F.Cu":"In1.Cu","B.Cu":"In2.Cu"} if len(m.faces)==4 else {"F.Cu":"B.Cu","B.Cu":"F.Cu"}
    result={}
    for side in ["A","B"]:
        sections=[[path(m,net,start or (connector,side+str(6+j)),end)
                   for j,(net,start,end) in enumerate(section)] for section in chain]
        uncovered=near=length=worst=0.
        for legs in sections:
            traces=[defaultdict(list),defaultdict(list)]
            for j,leg in enumerate(legs):
                for u,v in zip(leg['trace'],leg['trace'][1:]):
                    if u[0]==v[0]:traces[j][u[0]].append(sh.LineString([u[1:],v[1:]]))
            for j,leg in enumerate(legs):
                for z,lines in list(traces[j].items()):
                    if not lines:continue
                    if z not in other:raise ValueError('Cannot infer reference for an internal signal layer')
                    corridor=sh.union_all(traces[1-j][z]).buffer(MM)
                    voids=[line.difference(grounds[other[z]]) for line in lines]
                    worst=max(worst,connected_gap(voids))
                    uncovered+=sum(x.length for x in voids)
                    near+=sum(x.intersection(corridor).length for x in lines)
                    length+=sum(x.length for x in lines)
        if not length:raise ValueError('No centreline for the data path')
        total=[round(sum(t[j]["length_mm"] for t in sections),5) for j in (0,1)]
        result[side]=dict(mm=total,skew_mm=round(abs(total[0]-total[1]),5),
             layer_changes=[sum(t[j]["transitions"] for t in sections) for j in (0,1)],
             near_1mm_pct=round(near/length*100,3),covered_pct=round((1-uncovered/length)*100,3),
             gap_mm=round(uncovered/MM,5),largest_connected_gap_mm=worst,unreached_returns=missing,sections=sections)
    return result


def audit(b,d):
    results={}
    for ref,chain in identify(d):
        if ref in results:raise ValueError(f"Multiple differential chains on {ref}")
        readings=measure(b,d,ref,chain)
        results[ref]=dict(readings=readings,worst_skew_mm=max(q["skew_mm"] for q in readings.values()))
    return results

def main():
    import argparse
    from .rulebook import collect
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run",type=Path)
    p=cli.parse_args().run
    manifest=json.loads((p/'manifest.json').read_text())
    d=json.loads((p/'design.json').read_text())
    pcb=p/manifest['pcb']
    b=collect(pcb)
    if b['original']!=sha(pcb):raise ValueError("Read-back board changed")
    evidence=audit(b,d)
    print(json.dumps(dict(status="MEASURED" if evidence else "NO_MATCH",physical="UNVERIFIED",
                          pcb_sha256=b['original'],connectors=evidence),indent=2))
    return 0 if evidence else 2

if __name__=="__main__":sys.exit(main())
