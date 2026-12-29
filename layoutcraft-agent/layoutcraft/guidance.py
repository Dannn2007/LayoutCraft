"""Electrical placement terms and bounded, non-writing routes for candidate selection."""
from collections import defaultdict
from math import dist
from time import monotonic
from .project import MM,digest
from .geometry import rotate,transform,overlap
from . import router

PROMPT="""
Inspect local_routes before picking a layout. Each measured entry used the native router on the
listed subset only, without a board write or a copper fill. Prefer a successful sample when other
electrical evidence is comparable. Treat a failed escape as a reason to reposition that bank.
Missing trials are unknown. Compare like-for-like nets only. A local success is no whole-board guarantee.
Reference taps are unflooded. After a late failure check recovery, a lower-load tested alternative.
Use the live failure, paired paths and bypass estimates before accepting the suggestion."""

def allowed(c,poses,r,x,y):
    for a,b,m in c["limits"]:
        other=b if a==r else a if b==r else None
        if other in poses and (poses[other][0]-x)**2+(poses[other][1]-y)**2>m*m:return False
    return True

class Corridors:
    """Place passives around exits and existing critical pin-to-pin spans."""
    def __init__(self,d):
        self.d=d
        g=d["joint"]["groups"]
        self.quiet=set(g["clock"]+g["diff"]+g["analog"]+g["sense"]+d["c"]["critical"])
        self.quiet.update(t["inner"] for t in d.get("fanout_order",{}).get("channels",[]))
        self.hot=set(g["phase"]+g["pump"])
        self.power=set(g["supply"])
        self.nodes=defaultdict(list)
        self.reservations=[]
        self.rejected=0
        self.penalized=0
    def place(self,r,pos):
        item=self.d["items"][r]
        for pad in item["pads"]:
            net=item["pins"].get(pad["pin"])
            if not net:continue
            i,j=rotate(pad["x"],pad["y"],pos[2])
            x,y=pos[0]+i,pos[1]+j
            policy=self.d["policy"][net]
            gap=policy["width"]//2+policy["pad_gap"]
            if len(item['pins'])>=16 and not pad["through"] and len(self.d["nets"][net])>=2:
                l,t,u,b=transform(pad["bbox"],pos)
                if abs(u-l-b+t)>=100000:
                    if u-l>b-t:dx,dy=(1 if i>0 else -1),0
                    else:dx,dy=0,(1 if j>0 else -1)
                    run=max(u-l,b-t)//2+gap+self.d['c'].get('via_nm',[router.VIA])[0]
                    self.reservations.append((net,[min(x,x+run*dx)-gap,min(y,y+run*dy)-gap,
                        max(x,x+run*dx)+gap,max(y,y+run*dy)+gap],"exit"))
            if net in self.quiet|self.power|self.hot and self.nodes[net]:
                a,b=min(self.nodes[net],key=lambda t:dist(t,(x,y)))
                # Use three small sections so diagonal routes do not reserve the entire rectangle.
                for k in range(3):
                    l,u=sorted((a+(x-a)*k//3,a+(x-a)*(k+1)//3))
                    t,v=sorted((b+(y-b)*k//3,b+(y-b)*(k+1)//3))
                    self.reservations.append((net,[l-gap,t-gap,u+gap,v+gap],
                        "quiet" if net in self.quiet else "hot" if net in self.hot else "supply"))
            self.nodes[net].append((x,y))
    def penalty(self,nets,rect):
        total=0
        for n,box,kind in self.reservations:
            if n in nets or not overlap(rect,box):continue
            if (kind=="quiet" and self.hot&nets) or (kind=="hot" and self.quiet&nets):total+=16
            elif kind=="exit":total+=8
            elif kind=="supply":total+=1
            else:total+=4
        if total:self.penalized+=1
        return total*MM

def screened(d,plan,seed,relations,check):
    from .compact import pack
    dense=any(len(t["pins"])>=24 for t in d["items"].values())
    for style,turn in ([(1,0),(1,90),(1,180),(1,270),(2,90),(2,270)] if dense else [(0,0),(1,90),(2,270)]):
        check()
        q=pack(d,plan,seed["size"],style,True,turn=turn,bindings=relations,
               perimeter=dense and bool(d["joint"]["pairs"]),guided=True)
        if q:yield q

def sample(d):
    """Same sample for every pose on one scheme. Never split a polarity or its paired inner leg."""
    from .coupled import bundles
    g=d["joint"]["groups"]
    goals=[]
    paired=set()
    cap=12
    for bundle in bundles(d):
        keys=list(dict.fromkeys(n for pair in bundle for n in pair))
        paired.update(keys)
        if len(goals)+len(keys)<=cap and not set(keys)&set(d["c"]["planes"]):goals.extend(keys)
    for n in d["c"]["critical"]+g["clock"]+g["sense"]+g["analog"]+g["phase"]+d["route_first"]+g["supply"]:
        if len(goals)>=cap-1:break
        if n in paired or n in goals or n in d["c"]["planes"]:continue
        if 2<=len(d["nets"].get(n,[]))<=24:goals.append(n)
    # Include a dense, two-ended escape even if no special class was inferred.
    for n in sorted(d["nets"],key=lambda n:(-max((len(d["items"][r]["pins"]) for r,k in d["nets"][n]),default=0),n)):
        if len(goals)>=cap:break
        if n not in paired and n not in goals and n not in d["c"]["planes"] and 2<=len(d["nets"][n])<=4:
            goals.append(n)
            if len(goals)>=3:break
    return goals

def pilot(d,p,report,goals,deadline):
    """Run in scratch memory. The real route recomputes every edge with the full netlist."""
    from .power import prepare
    from .topology import length,open_signals
    if report["verdict"]!="pass" or report["mode"]!="strict" or report["state_hash"]!=digest(p):
        raise ValueError("Trial needs a current passing preflight")
    r=dict(id=p["id"],preflight=report["report_hash"],nets=list(goals),scope="native_subset",fill=False)
    if not goals:return dict(r,status="UNKNOWN",reason="no local nets")
    from .coupled import bundles
    if (len(goals)>12 or len(goals)!=len(set(goals)) or not set(goals)<=set(d["nets"])
            or set(goals)&set(d["c"]["planes"])):raise ValueError("Invalid trial nets")
    for bundle in bundles(d):
        pair={n for leg in bundle for n in leg}
        if pair.intersection(goals) and not pair.issubset(goals):raise ValueError("Split differential sample")
    from .pdn import reference
    ref=reference(d) if d["c"]["planes"] else None
    taps=[ref] if ref and ref in d["c"]["planes"] and len(d["nets"][ref])<=64 else []
    skip=set(d["nets"])-set(goals)-set(taps)
    if monotonic()>=deadline:return dict(r,status="UNKNOWN",reason="local budget")
    step=router.routing_step(d,p)
    context=dict(d,access_probe=True,launch_mode=4 if step==50000 else 0)
    if step==50000 and d.get("joint_search_version")==27:context["launch_mode"]=6
    try:
        wire=router._route(context,p,report,report["state_version"],p["search"]["style"],deadline,step,skip=skip)
        bad=open_signals(prepare(d,p),wire,goals,d['c'].get('via_nm',[router.VIA])[0])
        if bad:return dict(r,status="BLOCKED",net=bad[0],reason="physical islands",completed=len(goals)-len(bad))
        paths={n:dict(mm=length([t for t in wire["tracks"] if t[0]==n]),
                   vias=sum(k==n for k,_ in wire["vias"])) for n in goals}
        copper={k:wire[k] for k in ("tracks","vias")}
        if monotonic()>deadline:raise TimeoutError("local budget")
        repairs=wire["routing"]["local_repairs"]
        restored=[x["target"] for x in repairs if x.get("committed") or any(t["committed"] for t in x.get("trials",[]))]
        if "bank" in wire["routing"]:
            r.update(bank_reserved=wire["routing"]["bank"]["reserved"],spine=wire["routing"]["spine"])
        return dict(r,status="ROUTED",completed=len(goals),reference_taps=taps,repaired=restored,
            by_net=paths,mm=length(wire["tracks"]),
            vias=len(wire["vias"]),grid_nm=step,copper=copper,copper_hash=digest(copper))
    except router.NoRoute as e:
        return dict(r,status="BLOCKED",net=e.net,reason=str(e),completed=len(set(goals)&set(getattr(e,"progress",{}).get("order",[]))))
    except TimeoutError:
        return dict(r,status="UNKNOWN",reason="local budget")

def observation(row):
    return {k:v for k,v in row.items() if k not in ("copper","preflight","copper_hash")}

def recovery(record,ids,last):
    if not last or last["status"]!="NO_ROUTE":return None
    outcomes=record["local_routes"]
    available=[x for x in record["options"] if x["id"] in ids and x["id"] in outcomes
               and outcomes[x["id"]]["status"]=="ROUTED"]
    if not available:return None
    alt=min(available,key=lambda x:(x["metrics"]["load"],x["metrics"]["score"],x["id"]))
    return dict(id=alt["id"],load=alt["metrics"]["load"],blocked_net=last.get("net"),
        basis="lowest projected peak load among untried successful samples; check other objectives")

def compare(ranked,trials):
    """Rank only measured proposals against one another. Keep untested layouts available."""
    def key(t):
        s=trials[t["id"]]
        return (s["status"]!="ROUTED",s["status"]=="BLOCKED",-s.get("completed",0),
                t["metrics"]["score"]+s.get("mm",0)*.4+2*s.get("vias",0),t["id"])
    order=iter(sorted((t for t in ranked if t["id"] in trials),key=key))
    return [next(order) if t["id"] in trials else t for t in ranked]

def probe_options(d,ranked,choices,kernel,check,*,deadline=None,recorded=None):
    if d["router"]["name"]!="native":return ranked,{}
    tested={}
    goals=sample(d)
    if deadline is not None:deadline=min(deadline,monotonic()+18)
    eligible=[r for r in ranked if r["preflight"]=="pass"]
    if not eligible:return ranked,{}
    selected=eligible[:2]
    light=min(eligible,key=lambda s:(s["metrics"]["load"],s["metrics"]["score"],s["id"]))
    if light not in selected:selected.append(light)
    guided=next((r for r in eligible if choices[r["id"]]["search"].get("corridors") and r not in selected),None)
    if guided:selected.append(guided)
    if d.get("placement_version")==25:
        regular=[r for r in eligible if "coordination" not in choices[r["id"]]["search"]]
        special=[r for r in eligible if r not in regular]
        if regular and special:
            low=min(regular,key=lambda r:(r["metrics"]["load"],r["metrics"]["score"],r["id"]))
            def priority(r):
                coord=choices[r["id"]]["search"]["coordination"]
                if d.get("exploration_version")==26:
                    return (coord["kind"]!="expand",r["metrics"]["score"]+60*r["metrics"]["load"],r["id"])
                return (-len(set(m["role"] for m in coord["moves"].values())),coord["after"]["score"],r["id"])
            selected=[]
            # Route a low-pressure control and the best complete group before other samples.
            paired=sorted(special,key=priority)[:2]
            for r in [low,paired[0],regular[0],*paired[1:],guided,*regular]:
                if r and r not in selected:selected.append(r)
                if len(selected)>=4:break
    if d.get("joint_search_version")==27:
        spaced=[r for r in eligible if choices[r["id"]]["search"].get("fan_space")]
        spaced.sort(key=lambda r:(r["metrics"]["all_crossings"],r["metrics"]["wire"],r["id"]))
        if spaced:
            head=spaced[:2]
            selected=(head+[r for r in selected if r not in head])[:4]
    for r in eligible:
        if len(selected)>=4:break
        if r not in selected:selected.append(r)
    for r in selected:
        check()
        i=r["id"]
        p=choices[i]
        report=kernel.pre_route(p,version=1)
        prior=(recorded or {}).get(i)
        if prior and prior.get("status")=="UNKNOWN" and prior.get("reason")=="local budget":
            tested[i]=dict(id=i,preflight=report["report_hash"],nets=goals,scope="native_subset",
                           fill=False,status="UNKNOWN",reason="local budget")
            continue
        end=monotonic()+20 if deadline is None else min(deadline,monotonic()+6)
        tested[i]=pilot(d,p,report,goals,end)
    return compare(ranked,tested),tested

