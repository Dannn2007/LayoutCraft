"""Schematic-only topology search. Chords are proposals. Only validated copper counts."""
from collections import Counter,defaultdict
from copy import deepcopy
from math import dist
from time import monotonic
from .geometry import pads,mst,transform
from .project import MM,digest
from .rulebook import FACES
from . import router,grid

def protect(d):
    g=d["joint"]["groups"]
    inner=[q["inner"] for q in d.get("fanout_order",{}).get("channels",[])] if d.get("electrical_version") else []
    return set(inner+d["c"]["critical"]+d["c"]["planes"]+list(d["c"]["thermal"])+list(d["c"]["widths"])
               +d["power"]["protected"]+[n for k in g for n in g[k]]
               +d.get("circuit_policy",{}).get("same_layer",[]))

def crosses(a,b,c,d):
    def side(x,y,z):
        return (y[0]-x[0])*(z[1]-x[1])-(y[1]-x[1])*(z[0]-x[0])
    return side(a,b,c)*side(a,b,d)<0 and side(c,d,a)*side(c,d,b)<0

def exit_options(q,pose):
    """Two legal-looking escape axes for a side pad, verified later in continuous geometry."""
    x,y=q['x'],q['y']
    l,t,u,b=q['bbox']
    if q['plated']:return []
    if u-l>b-t:dx,dy=(1 if x>=pose[0] else -1),0
    elif u-l<b-t:dx,dy=0,(1 if y>=pose[1] else -1)
    else:return []
    reach=max(u-l,b-t)//2+500000
    return [[x+dx*s*reach,y+dy*s*reach] for s in (1,-1)]

def plan_layers(d,p):
    """Build a conflict graph on non-plane MST branches and choose preferred faces."""
    fixed=protect(d)
    groups=defaultdict(list)
    for q in pads(d,p['poses']):
        if q['net'] and q['net'] not in d["c"]["planes"]:groups[q['net']].append(q)
    segs=[]
    edges=Counter()
    escapes={}
    lengths=Counter()
    back=Counter()
    for n,g in sorted(groups.items()):
        points={(q['x'],q['y']):q for q in g}
        for a,b in mst(sorted(points)):
            segs.append((n,a,b))
            lengths[n]+=dist(a,b)
            for s,e in ((a,b),(b,a)):
                q=points[s]
                r=q["ref"]
                if len(d["items"][r]["pins"])<6:continue
                opts=exit_options(q,p["poses"][r])
                if not opts:continue
                i=min(range(len(opts)),key=lambda k:dist(opts[k],e)+k*.45*MM)
                back[n]+=i
                escapes.setdefault(n,{})[r+"."+q["pin"]]=dict(start=list(s),tip=opts[i],inward=bool(i))
    for i,(n,a,b) in enumerate(segs):
        for m,c,e in segs[:i]:
            if n!=m and crosses(a,b,c,e):edges[tuple(sorted((n,m)))]+=1
    conflict=defaultdict(Counter)
    for (a,b),w in edges.items():
        conflict[a][b]+=w
        conflict[b][a]+=w
    def eligible(n):
        pol=d["policy"][n]
        return (n not in fixed and (pol["layers"] is None or FACES[1] in pol["layers"]) and
                (pol["via_allowed"] or any(q["plated"] for q in groups[n])))
    # Greedy weighted cut: do not pay two transitions when a plated terminal will do.
    required={n for n in lengths if d["policy"][n]["layers"] is not None
              and FACES[0] not in d["policy"][n]["layers"]}
    bottom=set(required)
    for _ in range(3):
        for n in sorted(lengths,key=lambda n:(-sum(conflict[n].values()),n)):
            if n in required or not eligible(n):continue
            paid=min(2,sum(not q["plated"] for q in groups[n]))
            saving=sum(w*(-1 if m in bottom else 1) for m,w in conflict[n].items())
            if saving>paid*1.35:bottom.add(n)
            else:bottom.discard(n)
    both=sum(v for (a,b),v in edges.items() if (a in bottom)==(b in bottom))
    lanes={n:dict(layer="B.Cu" if n in bottom else "F.Cu",edges=dict(sorted(conflict[n].items())),
        crossings=sum(conflict[n].values()),mm=round(lengths[n]/MM,4),protected=n in fixed,
        exits=escapes.get(n,{}),plated=sum(q['plated'] for q in groups[n])) for n in sorted(lengths)}
    return dict(crossings=sum(edges.values()),residual=both,inward=sum(back.values()),
                back=sorted(bottom),nets=lanes)

def score(p):
    b,e=p["topology"],p["estimate"]
    return (2*p.get("mechanical",{}).get("excess_mm",0)+b["crossings"]*.85+b["residual"]*.85+2*len(b["back"])+1.25*b["inward"]+
            .12*e["total"]+.65*e["clock"]+.9*e["loop"]+.04*e["area"]+.5*e["analog"]+e["sense"])

def variants(d,plan,base,check):
    """Re-pack dependent crystals and filters after each controller rotation."""
    from .compact import pack,finish
    from .geometry import errors
    yield base
    for turn,shift in [(90,(0,0)),(180,(0,0)),(270,(0,0)),(0,(2,-2)),(0,(0,-3)),(0,(-2,-1))]:
        check()
        v=pack(d,plan,base['size'],base['search']['style'],base["search"]["decouple"],turn,shift)
        if v:yield v
    # Reorient small unconstrained parts around the footprint centre. No pin exchange.
    fixed=protect(d)
    movable=[]
    for r,it in sorted(d['items'].items()):
        if r in d['c']['fixed'] or r in d['c']['sides'] or len(it['pins'])!=2:continue
        ns=set(it['pins'].values())
        if not ns&fixed and it["fp"].lower().startswith(('resistor','fuse','capacitor')):movable.append(r)
    # Also try changing the ordering of a matched package pair on separate logic branches.
    # Only exchange placement origins. Pin assignments and package identities remain intact.
    for i,r in enumerate(movable):
        for s in movable[:i]:
            if d["items"][r]["fp"]!=d["items"][s]["fp"]:continue
            if dist(base["poses"][r][:2],base["poses"][s][:2])>8*MM:continue
            if not all(len(d["nets"][n])==2 for k in (r,s) for n in d["items"][k]["pins"].values()):continue
            v=deepcopy(base)
            v["poses"][r],v["poses"][s]=v["poses"][s],v["poses"][r]
            if errors(d,v):continue
            v["search"]["swap"]=[r,s]
            v=finish(d,plan,v,v["search"]["decouple"])
            if v and v["estimate"]["total"]<base["estimate"]["total"]+5:yield v
    v=deepcopy(base)
    for r in movable:
        check()
        x,y,a=v['poses'][r]
        l,t,u,b=transform(d['items'][r]['bbox'],v['poses'][r])
        l1,t1,u1,b1=transform(d['items'][r]['bbox'],[0,0,(a+180)%360])
        old=v['topology']
        def value(t):return t['crossings']*2+sum(z['mm'] for z in t['nets'].values())
        v['poses'][r]=[(l+u-l1-u1)//2,(t+b-t1-b1)//2,(a+180)%360]
        if not errors(d,v):
            new=plan_layers(d,v)
            if value(new)<value(old):
                v['topology']=new
                continue
        v['poses'][r]=[x,y,a]
    if v['poses']!=base['poses']:
        v['search']['flips']=[r for r in movable if v["poses"][r]!=base["poses"][r]]
        v=finish(d,plan,v,v['search']['decouple'])
        if v:yield v

def pool(d,plan,first,check):
    from .compact import pool as compact_pool
    bases=compact_pool(d,plan,check,limit=22)
    g=first["search"]
    base=next((q for q in bases if q["size"]==first["size"] and q["search"]["style"]==g["style"]
               and q["search"]["decouple"]),first)
    others=sorted((q for q in bases if q['id']!=base["id"] and q["search"]["decouple"]),key=score)
    choices={}
    if d.get("fabrication_version"):
        from .regional import shorten_indicator
        moved=shorten_indicator(d,plan,base)
        if moved:choices[moved["id"]]=moved
    choices[base["id"]]=base
    for parent in [base,*others[:2]]:
        for q in variants(d,plan,parent,check):
            if q is not parent:q["search"]["parent"]=parent["id"]
            choices.setdefault(q["id"],q)
    for q in bases:choices.setdefault(q["id"],q)
    return list(choices.values())[:31]

def next_layout(rest,best,last,history):
    """Charge actual via-heavy nets for expected crossings and poor exits in new placements."""
    source=best or last
    price=source.get('actual',{}).get('signals',{})
    tried=Counter(r['turn'] for r in history)
    def cost(p):
        lanes=p['topology']['nets']
        debt=sum(k*(lanes[n]['crossings']+.16*lanes[n]['mm']+
               sum(e['inward'] for e in lanes[n]['exits'].values())) for n,k in price.items() if n in lanes)
        return (score(p)+min(6,tried[p['search']['turn']])*4+.18*debt,p["id"])
    # Try the placement-only flips against their parent before changing the outline.
    local=[q for q in rest if q["search"].get("parent")==last["id"] and q["search"].get("flips")]
    active=[q for q in rest if q["size"]==history[0]["size"] and q["search"]["decouple"]
            and q["search"]["style"]==history[0]["attempt"] and (q["search"]["turn"] in (90,180,270) or q["search"].get("shift")==[0,-3])]
    nearby=[q for q in rest if q["size"]==history[0]["size"] and q["search"].get("swap")]
    rotate=[q for q in active if q["search"]["turn"] and not tried[q["search"]["turn"]]]
    pick=local or nearby or rotate or (active if len(history)<7 else []) or rest
    return min(pick,key=cost),dict(incumbent=source['id'],via_nets=price,turns=dict(tried))

def actual(d,w):
    count=Counter(n for n,at in w["vias"])
    plane=set(d["c"]["planes"])
    fixed=protect(d)-plane
    signals={n:k for n,k in sorted(count.items()) if n not in plane|fixed}
    return dict(total=sum(count.values()),signals=signals,plane=sum(count[n] for n in plane),
                protected=sum(count[n] for n in fixed),signal_vias=sum(signals.values()))

def length(ts):return round(sum(dist(a,b) for n,z,a,b,w in ts)/MM,5)

def surface(d,p,pp,net,wire,deadline,cache,bound,analog=False):
    """Try a whole front-side route. Price the first/last mm using the planned exit."""
    import numpy as np
    from scipy.ndimage import label
    lane=p["topology"]["nets"][net]
    group=[q for q in pp if q['net']==net]
    if not 2<=len(group)<=6:return
    if lane['protected'] and not (analog and net in d['joint']['groups']['analog']):return
    space=router.Space(d,p,net,pp,wire["tracks"],wire["vias"],100000)
    if 0 not in space.faces or space.aggressors:return
    space.cache=cache
    space.faces={0}
    space.share=True
    try:terminals=[next(iter(space.terminals(q))) for q in group]
    except router.NoRoute:return
    w,h,mask,_=grid.raster(space)
    m=np.frombuffer(mask,dtype='uint8',count=w*h).reshape(h,w)
    cc,_=label(m==0,np.ones((3,3)))
    ids={cc[y,x] for x,y,z in terminals}
    if len(ids)!=1 or 0 in ids:return
    costs=np.zeros((2,h,w),dtype='uint8')
    for exit in lane["exits"].values():
        x,y=[round(v/space.step) for v in exit['start']]
        dx,dy=[(u>v)-(u<v) for u,v in zip(exit['tip'],exit['start'])]
        # Charge detours against the chosen axis, never remove alternate legal exits.
        for k in range(1,12):
            u,v=x-dx*k,y-dy*k
            costs[0,max(0,v-2):v+3,max(0,u-2):u+3]=8
    space.masks=w,h,mask,costs.tobytes()
    try:
        ts,vs=router.route_one(space,group,False,0,deadline,0)
    except router.NoRoute:return
    if vs or not ts or length(ts)>bound:return
    ts=router.split_taps(ts)
    router.bevel(ts,[],{net},maximum=100000)
    return ts

def reserve(d,p,seed,deadline):
    """Fence selected one-face signal trunks before routing crossing partners."""
    from .power import prepare
    if not d.get("topology"):return d,seed
    pp=prepare(d,p)
    routed={}
    work=deepcopy(seed)
    cache={}
    lanes=p['topology']['nets']
    nets=[n for n,v in lanes.items() if n in d['router']['allow'] and not v['protected']
          and v['layer']=='F.Cu' and v['exits'] and len(d['nets'][n])==2]
    for n in sorted(nets,key=lambda n:(-len(lanes[n]['exits']),lanes[n]['crossings'],lanes[n]['mm'],n)):
        if monotonic()+4>deadline or len(routed)>=5 or len(routed)+1>=len(d['router']['allow']):break
        m=lanes[n]["mm"]
        ts=surface(d,p,pp,n,work,deadline,cache,min(1.31*m,m+4))
        if not ts:continue
        work['tracks'].extend(ts)
        routed[n]=dict(mm=length(ts),exit_plan=lanes[n]["exits"])
    work["routing"]["reserved"]=routed
    opts=d["router"]
    return dict(d,router=dict(opts,allow=sorted(set(opts["allow"])-set(routed)),
               protected=sorted(set(opts["protected"])|set(routed)))),work

def recover(d,p,w,pp,deadline):
    """Negotiated rip-up on a private copy, with a joint length budget and atomic adoption."""
    lanes=p['topology']['nets']
    candidates=actual(d,w)["signals"]
    log=[]
    cache={}
    for n,k in sorted(candidates.items(),key=lambda row:(lanes.get(row[0],{}).get('layer')!='F.Cu',-row[1],row[0])):
        if monotonic()+3>=deadline or n not in lanes:continue
        existing=[t for t in w['tracks'] if t[0]==n]
        if not existing:continue
        bound=min(length(existing)*1.12,length(existing)+2)
        free=dict(tracks=[t for t in w['tracks'] if t[0]!=n],vias=[v for v in w['vias'] if v[0]!=n])
        ts=surface(d,p,pp,n,free,deadline,cache,bound)
        other=None
        if not ts:
            # Only displace a short ordinary trace. All its terminals must reconnect without a via.
            movable={q for q in lanes if not lanes[q]['protected'] and q!=n and q not in candidates
                    and len(d['nets'][q])==2 and q in lanes[n]['edges']}
            for q in sorted(movable,key=lambda q:lanes[q]['mm'])[:2]:
                if monotonic()+3>=deadline:break
                blocked=[t for t in free['tracks'] if t[0]==q]
                rest=dict(tracks=[t for t in free['tracks'] if t[0]!=q],vias=free['vias'])
                target=surface(d,p,pp,n,rest,deadline,cache,bound)
                if not target:continue
                rest['tracks'].extend(target)
                alt=surface(d,p,pp,q,rest,deadline,cache,min(length(blocked)*1.10,length(blocked)+1.5))
                if not alt or length(target+alt)>length(existing+blocked)+2:continue
                other=q
                free,ts=rest,alt
                existing+=blocked
                break
        if not ts:continue
        free["tracks"].extend(ts)
        new=[t for t in free['tracks'] if t[0] in (n,other)]
        log.append(dict(action="planar_rebuild",net=n,displaced=other,before_mm=length(existing),
              length_mm=length(new),removed=[a for net,a in w['vias'] if net==n]))
        w.update(free)
    return log

def signal_cost(d,w):
    bynet=defaultdict(float)
    fixed=protect(d)
    for n,z,a,b,width in w["tracks"]:
        if n in fixed:bynet[n]+=dist(a,b)/MM
    for n,pt in w["vias"]:
        if n in bynet:bynet[n]+=6
    return {n:round(x,4) for n,x in bynet.items()}

def regression(prev,m):
    """Only trade ordinary holes against cost after retaining the reference's sensitive paths."""
    reasons=[]
    for k in ("analog","clock","diff","sense","pump","phase","supply"):
        old,new=prev["groups"][k],m["groups"][k]
        if new["vias"]>old["vias"] or new["mm"]>old["mm"]+.1:reasons.append(k)
        if k in ("supply","phase","sense") and old["min_mm"]:
            if (new["min_mm"] or 0)<old["min_mm"] or new["below_035_mm"]>old["below_035_mm"]+.1:
                reasons.append(k+"_neck")
    for a,b in zip(prev["pairs"],m["pairs"]):
        if b["skew_mm"]>a["skew_mm"]+.01 or (b["near_1mm_pct"] or 0)+.1<(a["near_1mm_pct"] or 0):
            reasons.append("pair")
    for key in prev["reference"]:
        if m["reference"][key]["uncovered_mm"]>prev["reference"][key]["uncovered_mm"]+.01:reasons.append("return_"+key)
    if "pdn" in prev:
        pa,pb=prev["pdn"],m["pdn"]
        if 'critical' in pa:
            from .protection import damage
            reasons.extend(damage(pa['critical'],pb.get('critical',{})))
        if pb["functional"]["gap_mm"]>pa["functional"]["gap_mm"]+.1:reasons.append("functional_gap")
        if pa["worst_squares"]!=None and (pb["worst_squares"]==None or pb["worst_squares"]>pa["worst_squares"]+.05):
            reasons.append("sheet")
    a,b=prev["power_copper"],m["power_copper"]
    if b["unresolved"]>a["unresolved"]:reasons.append("unresolved")
    if a["phase_total"] is not None and (b["phase_total"] is None or b["phase_total"]>a["phase_total"]+.05):
        reasons.append("phase_sheet")
    if sum(x["connected"] for x in b["bridges"])<sum(x["connected"] for x in a["bridges"]):reasons.append("parallel")
    paths={r["pin"]:r["projected_mm"] for r in b["loops"]}
    for r in a["loops"]:
        if paths.get(r["pin"],float("inf"))>r["projected_mm"]+.2:reasons.append("loop:"+r["pin"])
    return reasons

def legacy_select(rows):
    from .objectives import rank
    good=[r for r in rows if r["status"]=="PASS"]
    if not good:return None
    rank(good)
    ref=good[0]
    for r in good:
        r["reference_id"]=ref["id"]
        r["guard"]=regression(ref["metrics"],r["metrics"])
    valid=[r for r in good if not r["guard"]]
    # A reference can be Pareto-dominated only by an ineligible design. Rebuild the frontier.
    rank(valid)
    return min((r for r in valid if r["pareto"]),key=lambda r:(r["actual"]["total"],r["loss"],r["id"]))

# Trial cost unit, not an electrical or fab rule. Same tradeoff as choose_route.
POLICY = dict(name="electrical-reference-v1", via_mm=8, detour_factor=1.5)

def anchor(r):
    """Pick a measured electrical reference, independently of traversal order."""
    m=r["metrics"]
    c=m["power_copper"]
    g=m["groups"]
    x=m.get("pdn")
    from .protection import risk
    burden=(risk(m)+m.get('mechanical',{}).get('excess_mm',0)*2) if x and 'critical' in x else 0
    readiness=() if not x else (x["unreached_returns"],int(x["worst_squares"] is None and bool(x["feeds"])),
        round(burden+x["functional"]["gap_mm"]+.25*x["signals"]["gap_mm"]+.75*c["loop_total_mm"]+
              .20*(x["worst_squares"] or 0)+m["total"]["vias"]*1.5+.03*m["total"]["mm"],4))
    return (c["unresolved"],*readiness,sum(m["reference"][k]["uncovered_mm"] for k in ("diff","sense","clock","analog")),
            sum(g[k]["below_035_mm"] for k in ("supply","phase","sense")),
            -sum(x["connected"] for x in c["bridges"]),
            max((q["projected_mm"] for q in c["loops"]),default=0),
            sum(r["cost"][k] for k in ("loop","power","sense","analog","diff","clock")),r["id"])

def select(rows):
    from .objectives import rank
    good=[r for r in rows if r["status"]=="PASS"]
    if not good:return None
    if len({r["id"] for r in good})!=len(good):raise ValueError("Duplicate trial")
    rank(good)
    if good[0].get("regional"):
        # The first successful board is a protected incumbent, not an extra trial.
        from .protection import cost as protected_cost, compare as protect_compare
        best=good[0]
        for r in good:
            m=r["metrics"]
            r["reference_id"]=best["id"]
            r["guard"]=[] if r is best else protect_compare(best["metrics"],m)
            if r is not best and best["metrics"].get("pin_evidence",{}).get("joint_version"):
                from .coupled import guard
                r["guard"]=sorted(set(r["guard"]+guard(best["metrics"],m)))
            r["trade"]=protected_cost(m) if m.get("pdn") else r["cost"]["wire"]+POLICY["via_mm"]*r["cost"]["vias"]
            r["pareto"]=False
            if "integrity" in best["metrics"]:
                from .integrity import challenge,priority
                if r is not best:r["guard"]=sorted(set(r["guard"]+challenge(best["metrics"],m)))
                if not r["guard"] and (priority(m),r["trade"])<(priority(best["metrics"]),best["trade"]):best=r
            elif not r["guard"] and r["trade"]<best["trade"]:best=r
        best["pareto"]=True
        return best
    ref=min(good,key=anchor)
    for r in good:
        r["reference_id"]=ref["id"]
        r["guard"]=regression(ref["metrics"],r["metrics"])
        r["pareto"]=False
        r["loss"]=None
        r["trade"]=None
    valid=[r for r in good if not r["guard"]]
    rank(valid)
    for r in valid:
        cost=r["cost"]
        extra=sum(r.get("detours",{}).values())
        # Include actual signal detours as an objective, so a shorter but
        # badly meandering board cannot remove a useful alternative.
        cost["detour"]=round(extra,4)
        r["trade"]=round(cost["wire"]+POLICY["via_mm"]*cost["vias"]+
                         POLICY["detour_factor"]*extra,4)
    for r in valid:
        c=r["cost"]
        r["pareto"]=not any(q["cost"]!=c and all(q["cost"][k]<=c[k] for k in c) for q in valid)
    return min((r for r in valid if r["pareto"]),key=lambda r:(r["trade"],r["loss"],r["id"]))

def audit(run,m,d,book):
    import json
    from .project import sha
    for pos,r in enumerate(book["rows"],1):
        p=json.loads((run/(r['id']+'.json')).read_text())
        if (p["topology"]!=plan_layers(d,p) or digest(p['topology'])!=r['plan_hash']
             or r["turn"]!=p["search"]["turn"] or r["projected"]!={k:v for k,v in p["topology"].items() if k!="nets"}):
            raise ValueError("Topology map changed")
        if d.get("decision_policy"):
            pre=json.loads((run/f"pre-route-{pos}.json").read_text())
            if (pre["state_hash"]!=digest(p) or pre["report_hash"]!=r["pre_route_hash"] or
                pre["report_hash"]!=digest({k:v for k,v in pre.items() if k!="report_hash"}) or
                (r["status"]=="PASS" and pre["verdict"]!="pass")):raise ValueError("Trial input changed")
        if r['status']!='PASS':continue
        snap=json.loads((run/r["dir"]/"snapshot.json").read_text())
        wire=snap["copper"]
        if "incremental" in r or "incremental" in wire["routing"]:
            from .incremental import Problem,allowed_change,screen
            if d.get("incremental_version")!=31 or r["incremental"].get("selected")!=r["board_sha256"]:
                raise ValueError("Unbound local board")
            allowed_change(Problem(d,p),wire)
            proof=dict(status="PASS",rules=dict(joint=r["metrics"]))
            if not screen(d["workpiece"]["prior"],proof,d["quality_limits"])[0]:
                raise ValueError("Unverified local promotion")
        if d.get("decision_policy") and r.get("detours")!=excess(p,wire):
            raise ValueError("Signal detours changed")
        if (snap["candidate"]!=p or actual(d,wire)!=r["actual"] or len(wire["vias"])!=r["metrics"]["total"]["vias"]
             or r["routes"]!=wire["routing"].get("alternatives",[])):
            raise ValueError("Layer or via ledger changed")
        if r["routes"] and (choose_route(deepcopy(r["routes"]))!=wire["routing"]["source"] or
                            open_signals_for_board(d,p,wire)):raise ValueError("Topology link or route choice")
        for route in r["routes"]:
            if route["status"]!="ROUTED":continue
            f=run/route["source"]
            if (f.parent!=run or sha(f/"route.dsn")!=route["dsn"] or sha(f/"route.ses")!=route["ses"]):
                raise ValueError("Topology routing evidence changed")

def open_signals(pp,w,allowed,diameter):
    """Physical islands of an outer-layer signal. Never join projected crossings."""
    import shapely as sh
    geom=defaultdict(list)
    allowed=set(allowed)
    for q in pp:
        if q["net"] in allowed:
            if q["plated"]:geom[q["net"]].append(q["copper"])
            else:
                for z,obj in q["copper"].items():geom[q["net"]].append({z:obj})
    for n,z,a,b,width in w["tracks"]:
        if n in allowed:geom[n].append({z:sh.LineString([a,b]).buffer(width/2)})
    for n,pt in w["vias"]:
        if n in allowed:
            area=sh.Point(pt).buffer(diameter/2)
            geom[n].append({0:area,1:area})
    failed=[]
    for n in sorted(allowed):
        items=geom[n]
        if not items:
            failed.append(n)
            continue
        todo=set(range(1,len(items)))
        stack=[0]
        while stack:
            x=items[stack.pop()]
            for i in sorted(todo):
                y=items[i]
                if any(x[z].intersects(y[z]) for z in x.keys() & y.keys()):
                    stack.append(i)
                    todo.remove(i)
        if todo:failed.append(n)
    return failed

def excess(p,wire):
    mm=Counter()
    for n,z,a,b,width in wire['tracks']:mm[n]+=dist(a,b)/MM
    return {n:round(mm[n]-lane['mm'],4) for n,lane in p["topology"]["nets"].items()
            if not lane['protected'] and mm[n]>max(lane['mm']*1.45,lane['mm']+5)}

def choose_route(records):
    ok=[r for r in records if r["status"]=="ROUTED"]
    if not ok:return
    def rank(r):
        return (r['actual']['total']*8+r['mm']+1.5*sum(r['detours'].values())
                +5*sum(r['sensitive'].values()),r['source'])
    # Anchor on the shortest sensitive paths, independent of alternative trial order.
    ref=min(ok,key=lambda r:(sum(r['sensitive'].values()),r['mm'],r['source']))
    for r in ok:
        if r['sensitive'].keys()!=ref['sensitive'].keys() or any(
            x>ref['sensitive'][n]+.05 for n,x in r['sensitive'].items()):r["guard"]="sensitive_detour"
        elif r["mm"]>min(o["mm"] for o in ok)*1.035 and r!=ref:r["guard"]="total_detour"
        else:r.pop("guard",None)
    return min((r for r in ok if 'guard' not in r),key=rank)['source']

def open_signals_for_board(d,p,w):
    from .power import prepare
    return open_signals(prepare(d,p),w,d["router"]["allow"],d["c"].get("via_nm",[700000])[0])

def analog_seed(d,p,seed,deadline):
    """Keep short analog filter trees above the reference before negotiating digital channels."""
    from .power import prepare
    options=d['router']
    names=set(d['joint']['groups']['analog'])&set(options["allow"])
    if not names:return d,seed
    pp=prepare(d,p)
    ready={}
    work=deepcopy(seed)
    for n in sorted(names):
        v=p["topology"]["nets"].get(n)
        if not v or len(ready)+1>=len(options["allow"]):continue
        ts=surface(d,p,pp,n,work,deadline,{},min(1.3*v["mm"],v["mm"]+2),analog=True)
        if not ts:continue
        ready[n]=length(ts)
        work["tracks"].extend(ts)
    work["routing"]["analog_front"]=ready
    return dict(d,router=dict(options,allow=sorted(set(options["allow"])-set(ready)),
             protected=sorted(set(options["protected"])|set(ready)))),work

def plated_trunk(d,p,seed,deadline):
    """Route one highly contested multi-drop tree through its existing plated terminals."""
    from .power import prepare
    opts=d["router"]
    lanes=p["topology"]["nets"]
    nets=[n for n in opts["allow"] if n in lanes and not lanes[n]["protected"]
          and 3<=len(d["nets"][n])<=8 and lanes[n]["plated"] and lanes[n]["crossings"]]
    if not nets or len(opts["allow"])<=1:return d,seed
    pp=prepare(d,p)
    cache={}
    for n in sorted(nets,key=lambda n:(-lanes[n]["crossings"]/len(d["nets"][n]),n))[:2]:
        group=[q for q in pp if q['net']==n]
        group.sort(key=lambda q:(not q['plated'],q['ref'],q["pin"]))
        if monotonic()+6>=deadline:break
        sp=router.Space(d,p,n,pp,seed['tracks'],seed['vias'],100000)
        sp.cache=cache
        sp.avoid_vias=True
        if sp.aggressors:continue
        try:
            ts,vs=router.route_one(sp,group,False,0,deadline,0)
        except router.NoRoute:continue
        if vs or not ts or length(ts)>1.30*lanes[n]["mm"]:continue
        ts=router.split_taps(ts)
        router.bevel(ts,[],{n},maximum=100000)
        work=deepcopy(seed)
        work["tracks"].extend(ts)
        if open_signals(pp,work,[n],d["c"].get("via_nm",[700000])[0]):continue
        work["routing"]["plated_tree"]={n:dict(mm=length(ts),plated=lanes[n]["plated"],
                              layers=sorted({FACES[t[1]] for t in ts}))}
        return dict(d,router=dict(opts,allow=sorted(set(opts["allow"])-{n}),
                   protected=sorted(set(opts["protected"])|{n}))),work
    return d,seed
