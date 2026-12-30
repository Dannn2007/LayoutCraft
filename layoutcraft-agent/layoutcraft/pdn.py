"""Single-reference two-layer power planning. Every topology is checked after physical refill."""
from collections import defaultdict
from copy import deepcopy
from math import dist
import re
from .circuits import function
from .project import MM,digest

RAIL=r"(?:VDD[AD]?|VCC[AD]?|AVCC|AVDD|DVDD|PVDD|DVCC|V\+|VIN|VM|VMOT|VBAT)\d*"
PROMPT="""
Read engineering.paths. Cite a functional chain with actual pins and its competing path.
Optional field "tests" is a list of up to three {"id":"existing path id","prediction":"conditional claim",
"watch":"loop|gap|rail|vias|wire"}. The named path gets earlier escape planning.
The program tests each prediction's directional proxy on the SAME placement against routed copper.
gap = opposite-side signal length without grounded reference; loop = forward plus return geometry;
rail = worst connector-to-pin sheet proxy. Lower is better. Report uncertainty, never invent a current.
Do not reassign one capacitor independently to multiple supply pins."""

def return_pin(it,k):
    if function(it,k)=="V-" and it.get("pins",{}).get(k,"").rsplit("/",1)[-1].upper() in ("GND","GNDREF","0"):
        return any(function(it,j)=="V+" and n!=it["pins"][k] for j,n in it["pins"].items())
    return bool(re.fullmatch(r"(?:[APD]?GND|VSS|EP|EPAD)\d*",function(it,k)))

def analog_returns(d,net):
    """Evidence for the midpoint in dual-supply audio. No op-amp input becomes a power pin."""
    if not d.get('wave_version') or net.rsplit('/',1)[-1].upper()!='GND':return []
    sleeves=[]
    caps=[]
    rails=set()
    for r,k in d['nets'][net]:
        it=d['items'][r]
        if it['fp'].startswith("Connector_Audio:") and k.upper()=='S':sleeves.append((r,k))
        if not it['fp'].startswith("Capacitor") or len(it["pins"])!=2:continue
        for v in it["pins"].values():
            if re.fullmatch(r"[+-]\d+(?:\.\d+)?V",v):
                rails.add(v)
                caps.append((r,k))
    if len(sleeves)>=2 and any('+'+v[1:] in rails for v in rails if v.startswith('-')):
        return sorted(sleeves+caps)
    return []

def reference(d, *, for_pour=False):
    """Skip split or ambiguous domains and mechanically constrained windows."""
    c=d["c"]
    names=set(d["joint"]["groups"]["ground"])
    pins={n for it in d["items"].values() for k,n in it["pins"].items() if return_pin(it,k)}
    if len(names)!=1 or not pins<=names or c["keepouts"]:return None
    if c["layers"]!=2 or c["planes"]:
        if not (d.get('fabrication_version') and c["layers"]==4 and c["planes"]==[next(iter(names))]*2):return None
    net=next(iter(names))
    if not pins and not analog_returns(d,net):return None
    if net.rsplit("/",1)[-1].upper() not in ("GND","GNDREF","VSS","0"):return None
    pol=d["policy"][net]
    # Explicit trace widths and ordering constrain the routed tree, not a
    # supplemental fill. Never reorder or discard that tree to make a zone.
    separate = for_pour and d.get("reference_overlay") and c["layers"]==2
    if (net in c["thermal"] or (not separate and (net in c["critical"] or net in c["widths"])) or pol["pending"] or
        (pol["layers"] is not None and not {"F.Cu","B.Cu"}<=set(pol["layers"]))):return None
    return net

def paths(d,bundle):
    """Derive witnessed functions from schematic terminals, independent of A's priority."""
    it=d["items"]
    g=d["joint"]["groups"]
    out=[]
    def add(kind,pads,nets,cause,metric):
        nets=list(dict.fromkeys(nets))
        pads=sorted(set(pads))
        if not nets or not pads:return
        row=dict(kind=kind,pads=pads,nets=nets,cause=cause,metric=metric)
        row["id"]=kind+"-"+digest(row)[:8]
        if row not in out:out.append(row)
    for q in bundle["intents"]:
        keys=[n for n in q["first"] if n not in g["ground"]+g["supply"]]
        if keys:add(q["kind"],list(q["evidence"]),keys,q["basis"],"gap")
    for x in d["power"]["loops"]:
        dev=x["device"]
        pp=[dev+"."+x["pin"]]+[dev+"."+k for k in x["returns"]]
        pp.extend(c+"."+k for c,j,v in x["capacitors"] for k in (j,v))
        add("decouple",pp,[x["net"],x["ground"]],"供电脚经旁路电容到器件实际返回脚。测量两侧路径，核对多电源脚争用。","loop")
    for r,dev in sorted(it.items()):
        for k,n in sorted(dev["pins"].items()):
            f=function(dev,k)
            if f in ("+","IN+","IN-","-","VIN+","VIN-") and n not in g["ground"]+g["supply"]:
                for c,j in d["nets"][n]:
                    cap=it[c]
                    if not cap["fp"].lower().startswith("capacitor") or len(cap["pins"])!=2:continue
                    for z,m in cap["pins"].items():
                        if m in [n,*g["ground"],*g["supply"]]:continue
                        for s,u in d["nets"][m]:
                            if it[s]["fp"].lower().startswith("connector"):
                                add("ac_input",[s+"."+u,c+"."+z,c+"."+j,r+"."+k],[n,m],
                                    "接口经串联电容到输入脚，检查与输出的隔离和输入侧参考连续性。","gap")
    for n,ends in sorted(d["nets"].items()):
        if len(ends)<2:continue
        label=n.rsplit("/",1)[-1].upper()
        ps=[r+"."+k for r,k in ends]
        if label in ("SCK","SCLK","CLK","SCL") and any(it[r]["fp"].lower().startswith("connector") for r,k in ends):
            add("interface_clock",ps,[n],"接口时钟候选，核对相邻面参考铜及换层。频率和边沿未知。","gap")
        if any(it[r]["fp"].lower().startswith("jumper") for r,k in ends) and any(
            it[r]["fp"].lower().startswith("capacitor") for r,k in ends):
            add("coupled_control",ps,[n],"跳线接串联电容，预留引出以减少后续封堵，复核另一侧控制功能。","gap")
    return out

def tests(paths,rows):
    if not isinstance(rows,list) or len(rows)>3:raise ValueError("Expected 0..3 tests")
    selected=set()
    for t in rows:
        if (not isinstance(t,dict) or set(t)!={"id","prediction","watch"} or not isinstance(t["id"],str)
            or t["id"] not in {q["id"] for q in paths} or t["id"] in selected
            or t["watch"] not in ("loop","gap","rail","vias","wire")
            or not isinstance(t["prediction"],str) or not 1<=len(t["prediction"].strip())<=320):
            raise ValueError("Unbound functional test")
        selected.add(t["id"])
    return rows

def prioritize(d,plan,analysis):
    funcs=analysis["paths"]
    d["paths"]=funcs
    d["tests"]=tests(funcs,plan.get("tests",[]))
    index={p["id"]:p for p in funcs}
    g=d["joint"]["groups"]
    front=[n for p in funcs if p["kind"]=="coupled_control" for n in p["nets"]]
    front.extend(n for t in d["tests"] for n in index[t["id"]]["nets"] if n not in g["ground"])
    if d["circuit_policy"]["enabled"]:
        d["route_first"]=list(dict.fromkeys(d["c"]["critical"]+g["diff"]+g["sense"]+g["clock"]+front+d["route_first"]))

def outlines(d,p,wire,mode):
    from .power import pours
    pairs=wire["routing"]["power"]["pairs"]
    if mode in ("spread","protected","selective") and d.get("integrity_version")==24:
        if mode=="protected":
            from .steer import guarded_halo
            base=guarded_halo(d,p,wire,pours(d,p,wire,pairs))
        elif mode=="selective":
            critical={r["net"] for r in d["power"]["loops"]}
            base=[t for t in pours(d,p,wire,pairs) if t["net"] in critical]
            base.extend(t for t in pours(d,p,wire,pairs,halo=.70) if t["net"] not in critical)
            for i,t in enumerate(base):t["priority"]=1+i+(1000 if t["net"] in d["power"]["supply"] else 0)
        else:base=pours(d,p,wire,pairs,halo=1.75)
        mode="local" if d["c"]["planes"] else "shield"
    else:base=pours(d,p,wire,pairs)
    if mode=="local":return base
    n=reference(d,for_pour=True)
    if not n or mode not in ("shield","mesh"):raise ValueError("Ineligible reference pour")
    if mode=="shield" and not pairs:
        base=[t for t in base if t["layer"]=="F.Cu" or t["net"] in d["power"]["phase"]]
    w,h=p["size"]
    pol=d["policy"][n]
    e=max(d["c"]["edge"],pol["track_edge"])+5000
    if min(w,h)<=2*e:raise ValueError("No reference window")
    gap=max(d["c"]["clearance"],pol["pad_gap"],pol["track_gap"],pol["hole_gap"],
            *pol["pair_gaps"].values())+20000
    # Other copper areas have higher priority. Full connections are explicit in the KiCad bridge.
    for t in base:t["priority"]+=2
    return base+[dict(net=n,layer=z,priority=int(z=="B.Cu"),clearance=gap,minimum=max(200000,pol["width"]),
                      outline=[[e,e],[w-e,e],[w-e,h-e],[e,h-e]]) for z in ("F.Cu","B.Cu")]

def local_return(d,p,wire,n):
    """Keep a real pad-to-pad branch, preferably a short IC/cap return, never a dangling stub."""
    import heapq
    import shapely as sh
    from .power import prepare
    paths=defaultdict(list)
    def edge(a,b,cost,index):
        paths[a].append((b,cost,index))
        paths[b].append((a,cost,index))
    for i,(net,z,a,b,w) in enumerate(wire["tracks"]):
        if net==n:edge((z,*a),(z,*b),dist(a,b),i)
    for net,pt in wire["vias"]:
        if net==n:edge((0,*pt),(1,*pt),3*MM,-1)
    terminals=defaultdict(set)
    for t in prepare(d,p):
        if t["net"]!=n:continue
        for v in paths:
            if v[0] in t["copper"] and t["copper"][v[0]].covers(sh.Point(v[1:])):
                terminals[v].add(t["ref"])
    local={(q["device"],r) for q in d["power"]["loops"] for r,k,j in q["capacitors"]}
    best=None
    # Preserve a return tree for every matched supply pair before dropping
    # redundant traces. The refill and readback still have to prove reachability.
    selected={}
    if d.get("joint_version"):
        from .electrical import assignments
        for job in assignments(d,p["poses"]):
            if job["returns"]:
                selected[tuple(sorted((job["source"].rsplit(".",1)[0],job["cap"].rsplit(".",1)[0])))]=None
    if len(terminals)>200:return
    for source,refs in sorted(terminals.items()):
        queue=[(0,source,(),())]
        visited=set()
        while queue:
            length,node,route,holes=heapq.heappop(queue)
            if node in visited:continue
            visited.add(node)
            if node in terminals and terminals[node]-refs and route:
                priority=any((a,b) in local or (b,a) in local for a in refs for b in terminals[node])
                item=(length*(.45 if priority else 1),route,holes)
                if best is None or item<best:best=item
                if not selected:continue
                for a in refs:
                    for b in terminals[node]:
                        key=tuple(sorted((a,b)))
                        if key in selected and (selected[key] is None or item<selected[key]):selected[key]=item
            for other,cost,index in paths[node]:
                if other not in visited:
                    heapq.heappush(queue,(length+cost,other,route+(index,) if index>=0 else route,
                                          holes+(node[1:],) if index<0 else holes))
    if best:
        if selected:
            tree=[best]+[v for v in selected.values() if v]
            best=(0,{i for _,route,_ in tree for i in route},{h for _,_,holes in tree for h in holes})
        wire["tracks"]=[t for i,t in enumerate(wire["tracks"]) if t[0]!=n or i in best[1]]
        wire["vias"]=[v for v in wire["vias"] if v[0]!=n or tuple(v[1]) in best[2]]

def variants(d,p,raw,modified):
    n=reference(d,for_pour=True) if d.get("pdn_version") else None
    if n is None or n in d["c"]["planes"]:return [("local",modified),("traces",raw)]
    choices=[]
    constrained = n in d["c"]["widths"] or n in d["c"]["critical"]
    for mode in (("mesh",) if constrained else ("shield","mesh")):
        trial=deepcopy(modified)
        m=trial["routing"]["power"]
        if mode=="shield":
            # Only accept omission after native refill, independent connectivity and return checks.
            local_return(d,p,trial,n)
        trial["local_zones"]=outlines(d,p,trial,mode)
        m.update(mode=mode,zone_count=len(trial["local_zones"]),final_vias=len(trial["vias"]),
                 eliminated=m["initial_vias"]+len(m["pairs"])-len(trial["vias"]))
        choices.append((mode,trial))
    if constrained:choices.append(("local",modified))
    return choices+[("traces",raw)]

def compare(rows,d):
    """Controls are matched by placement. Removing explicit ground traces is a combined treatment."""
    available={r['id']:r['metrics'] for r in rows if r["status"]=="PASS"}
    if "traces" not in available or not available["traces"].get("pdn"):return []
    before=available["traces"]
    def values(m):
        p=m["pdn"]
        return dict(gap=p["functional"]["gap_mm"],loop=m["power_copper"]["loop_total_mm"],
                    vias=m["total"]["vias"],wire=m["total"]["mm"],rail=p["worst_squares"])
    a=values(before)
    records=[]
    for key,m in available.items():
        if key=="traces" or not m.get("pdn"):continue
        delta={k:round(x-a[k],5) if x is not None and a[k] is not None else None for k,x in values(m).items()}
        predictions=[]
        for t in d["tests"]:
            path=next(p for p in d["paths"] if p["id"]==t["id"])
            name=path["metric"]
            change=delta[name]
            if name=="gap":
                def gap(measure):
                    part=measure["pdn"]["paths"][t["id"]]
                    return part["gap_mm"] if part["length_mm"] else None
                x,y=gap(before),gap(m)
                change=round(y-x,5) if x!=None and y!=None else None
            else:
                def loop(measure):
                    return {z["pin"]:z["projected_mm"] for z in measure["power_copper"]["loops"] if z["pin"] in path["pads"]}
                u,v=loop(before),loop(m)
                change=round(sum(v.values())-sum(u.values()),5) if u and u.keys()==v.keys() else None
            predictions.append(dict(t,metric=name,delta=change,watch_delta=delta[t["watch"]],
                direction="unmeasured" if change is None else "shorter" if change<0 else "longer" if change>0 else "unchanged"))
        records.append(dict(variant=key,control="traces",delta=delta,tests=predictions))
    return records

def choose(valid):
    """Same-pose comparison. Preserve resolvable loops and avoid a worse feed when removing copper."""
    if not valid:return None
    base=valid.get("traces") or (valid.get("mesh") if "stitched" in valid else None)
    possible=[]
    for v in valid.values():
        m=v["metrics"]
        pd=m["pdn"]
        if base and v!=base:
            prev=base["metrics"]
            saved=prev["power_copper"]
            loops={x["pin"]:x["projected_mm"] for x in m["power_copper"]["loops"]}
            old=prev["pdn"]
            if prev.get("pin_evidence",{}).get("joint_version"):
                from .coupled import guard
                losses=guard(prev,m)
                # A verified parallel supply bridge has a declared electrical purpose.
                # Only in this same-pose copper contest, compare unassigned via counts.
                paid=lambda metric:sum(q["connected"] for q in metric["power_copper"]["bridges"])
                if ("global:vias" in losses and
                    m["total"]["vias"]-paid(m)<=prev["total"]["vias"]-paid(prev)):
                    losses.remove("global:vias")
                if losses:
                    v["guard"]="whole_board:"+",".join(losses)
                    continue
            if old.get("reference_method") and base["id"]=="mesh":
                from .parity import regressions
                losses=regressions(prev,m)
                if losses:
                    v["guard"]="electrical:"+",".join(losses)
                    continue
            if 'critical' in old:
                from .protection import damage
                harms=damage(old["critical"],pd.get("critical",{}))
                if harms:
                    v["guard"]="critical:"+",".join(harms)
                    continue
            if (m["power_copper"]["unresolved"]>saved["unresolved"] or
                any(loops.get(q["pin"],float("inf"))>q["projected_mm"]+.2 for q in saved["loops"])):
                v["guard"]="return_detour"
                continue
            if old["worst_squares"]!=None and (pd["worst_squares"]==None or pd["worst_squares"]>old["worst_squares"]+.05):
                v["guard"]="supply_loss"
                continue
        possible.append(v)
    def key(v):
        m=v["metrics"]
        x=m["pdn"]
        sheet=x["worst_squares"]
        from .protection import risk
        return (m["power_copper"]["unresolved"],sheet is None and bool(x["feeds"]),
            round(risk(m)+x["functional"]["gap_mm"]+x["signals"]["gap_mm"]*.35+
                  m["power_copper"]["loop_total_mm"]*.6+m["total"]["vias"]*2+
                  (sheet or 0)*.15+m["total"]["mm"]*.08,5),v["id"])
    return min(possible,key=key)
