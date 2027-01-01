"""Physical goals and per-net comparisons. Guard tolerances are search policy, not PI limits."""
from math import dist
from .geometry import transform,hull_area,rotate
from .project import MM
from . import terminal_access

def holes(d):
    return sorted(r for r,it in d["items"].items()
                  if it["fp"].lower().startswith("mountinghole:") and len(it["pads"])==1)

def ports(d):
    return sorted(r for r,it in d["items"].items() if it["fp"].lower().startswith("connector")
                  or terminal_access.is_terminal(it) or d["c"].get("roles",{}).get(r)=="port")

def reserve(d,size,poses,insert):
    """Reserve the supports before electronics. Obey fixed poses and keepouts first."""
    refs=holes(d)
    if not 2<=len(refs)<=4:return True
    w,h=size
    corners=[(0,0),(w,h),(w,0),(0,h)]
    def occupied():
        return [poses[r][:2] for r in refs if r in poses]
    for r in refs:
        if r in poses or r in d["c"]["sides"]:continue
        used=occupied()
        a,b=max(corners,key=lambda p:min((dist(p,q) for q in used),default=0))
        if not insert(r,a,b,0):return False
    return True

def mechanical(d,p):
    poses=p['poses']
    w,h=p["size"]
    centers={}
    for r in holes(d):
        x,y,a=poses[r]
        q=d['items'][r]['pads'][0]
        u,v=rotate(q['x'],q['y'],a)
        centers[r]=[x+u,y+v]
    pts=list(centers.values())
    span=[round((max(t)-min(t))/MM,4) for t in zip(*pts)]
    support=round(100*hull_area([tuple(t) for t in pts])/(w*h/MM**2),4) if len(pts)>=3 else None
    edges={}
    for r in ports(d):
        x,y,u,v=transform(d["items"][r]["bbox"],poses[r])
        gaps=dict(left=x,top=y,right=w-u,bottom=h-v)
        face=terminal_access.facing(d['items'][r],poses[r][2]) or d['c']['sides'].get(r,min(gaps,key=gaps.get))
        edges[r]=dict(side=face,gap_mm=round(gaps[face]/MM,4),
                      extra_mm=round(max(0,gaps[face]-d["c"]["edge"])/MM,4))
    locked=any(r in d['c'][key] for key in ('fixed','sides') for r in centers)
    return dict(centers_nm=centers,span_mm=span,support_pct=support,ports=edges,
        excess_mm=round(sum(x["extra_mm"] for x in edges.values()),4),
        # Free four-post proposals must surround the centre with one post in each quadrant.
        clustered=len(pts)==4 and not locked and
              (len({(x<w/2,y<h/2) for x,y in pts})!=4 or support<25))

def important(d):
    g=d['joint']['groups']
    main=set(d['c']['critical']+g['clock']+g['sense']+g['diff'])
    main.update(x["inner"] for x in d.get("fanout_order",{}).get("channels",[]))
    secondary=set(g['analog'])
    for row in d.get('paths',[]):
        if row["kind"]!="decouple":secondary.update(row["nets"])
    for n in d['nets']:
        if any(t in n.upper() for t in ('XTAL','OSC_IN','OSC_OUT')):main.add(n)
    exclude=set(g['logic']+g['ground']+g['supply'])
    return {n:('primary' if n in main else 'functional') for n in sorted((main|secondary)-exclude)
            if len(d['nets'][n])>1}

def damage(current,other):
    """No aggregate may mask an individual protected net in an incumbent challenge."""
    out=[]
    for net,a in current.items():
        b=other.get(net)
        if b is None or b['tier']!=a['tier'] or (a['length_mm'] and not b['length_mm']):
            out.append(net+':missing')
            continue
        strict=a["tier"]=="primary"
        for k,tol in (("gap_mm",.10 if strict else .35),
                      ("longest_segment_gap_mm",.10 if strict else .30),
                      ("length_mm",.20 if strict else max(.5,.08*a['length_mm'])),("vias",0)):
            if b[k]-a[k]>tol+1e-7:out.append(net+':'+k)
        if a["covered_pct"] is not None and (b["covered_pct"] is None or
                a["covered_pct"]-b["covered_pct"]>(2 if strict else 5)):
            out.append(net+':coverage')
    return out

def risk(m):
    def loss(t):
        return (t["gap_mm"]+1.4*t["longest_segment_gap_mm"]+.2*t["length_mm"]+
                 1.8*t["vias"]+.035*(100-(t["covered_pct"] or 0)))
    nets=m.get("pdn",{}).get("critical",{})
    return round(sum(loss(x)*(3 if x['tier']=='primary' else .65) for x in nets.values()),5)

def compare(a,b):
    """Compare two verified placements under the same predeclared policy."""
    from .topology import regression
    pa,pb=a.get("pdn"),b.get("pdn")
    if not pa or not pb or "critical" not in pa or "critical" not in pb:return ["unmeasured"]
    blockers=damage(pa["critical"],pb["critical"])
    if pb["unreached_returns"]:blockers.append("ground")
    for key in regression(a,b):
        if key in ("pair","parallel","phase_sheet","unresolved","sheet") or key.startswith(("loop:","return_diff","return_sense","return_clock","supply_neck")):
            blockers.append(key)
    if pa.get("reference_method"):
        from .parity import regressions
        blockers.extend(regressions(a,b))
    ca,cb=a["power_copper"],b["power_copper"]
    loops={x["pin"]:x["projected_mm"] for x in cb['loops']}
    for row in ca['loops']:
        if loops.get(row['pin'],float("inf"))>row['projected_mm']+.2:blockers.append("bypass:"+row["pin"])
    if pb['signals']['gap_mm']>pa['signals']['gap_mm']+.5:blockers.append('signal_gap')
    if pb['functional']['gap_mm']>pa['functional']['gap_mm']+.2:blockers.append('functional_gap')
    if a['layers']!=b['layers']:blockers.append("stack")
    if b['area_mm2']>a['area_mm2']*1.05:blockers.append('outline')
    if b['total']['vias']>a['total']['vias']:blockers.append('via_count')
    ma,mb=a['mechanical'],b['mechanical']
    if mb['clustered'] or (ma['support_pct'] or 0)>(mb['support_pct'] or 0)+2: blockers.append('supports')
    for r,x in ma['ports'].items():
        if r not in mb['ports'] or mb['ports'][r]['extra_mm']>x['extra_mm']+.25:blockers.append("access:"+r)
    return sorted(set(blockers))

def cost(m):
    pd=m['pdn']
    return round(risk(m)+pd['signals']['gap_mm']*.5+.5*pd['functional']['gap_mm']+
        m['power_copper']['loop_total_mm']+.5*(pd['worst_squares'] or 0)+2*m['total']['vias']+
        .08*m['total']['mm']+.015*m['area_mm2']+2*m['mechanical']['excess_mm'],5)

