"""Schematic evidence, pre-route proxies and post-route joint decisions."""
from collections import defaultdict,Counter
from math import dist
import re
from .circuits import function
from .project import MM,digest
from .geometry import pads

def identify(d):
    items=d["items"]
    groups=defaultdict(set)
    proof=[]
    pairs=[]
    ports={}
    def add(kind,r,k):
        n=items[r]["pins"][k]
        if len(d["nets"][n])>1:
            groups[kind].add(n)
            proof.append(dict(kind=kind,net=n,pad=r+"."+k,function=function(items[r],k)))
    def label(n):return n.split("/")[-1].upper().replace(" ","")
    for n,ends in d["nets"].items():
        if len(ends)<2:continue
        s=label(n)
        if s in ("GND","PGND","DGND","AGND","GNDREF","VSS","0"):groups["ground"].add(n)
        if re.fullmatch(r"V(IN|BAT|MOT|BUS|M|SUPPLY)|PWR_?IN(PUT)?|\+?(\d+V|\d+V\d+)",s):
            groups["supply"].add(n)
        if s in ("VCC","VDD","VCCA","VDDA","+3V3","+5V"):groups["logic"].add(n)
        if re.search(r"(^|_)(ANA\d*|ADC\d*|AIN\d*|SENSE|VREF)(_|$)",s):groups["analog"].add(n)
    for r,it in sorted(items.items()):
        if d.get("electrical_version"):
            from .electrical import bipolar
            for k in bipolar(it,groups["ground"]):add("supply",r,k)
        for k,n in it["pins"].items():
            f=function(it,k)
            if re.fullmatch(r"[A-D]?OUT[1-4]|OUT[A-D][12]?",f):
                add("phase",r,k)
            if re.fullmatch(r"I?SEN(S[E]?)?[AB12]?|SENSE[+-]|CS[PN]",f):add("sense",r,k)
            if re.fullmatch("CP[12+-]|VCP",f):add("pump",r,k)
            if re.fullmatch(r"V(M[AB]?|MOT|BAT|IN)",f):add("supply",r,k)
            if d.get("pdn_version"):
                from .pdn import RAIL
                regulator={"VI","VO"}<={function(it,j) for j in it["pins"]}
                if (re.fullmatch(RAIL,f) or (regulator and f in ("VI","VO"))) and n not in groups["ground"]:add("supply",r,k)
                if f in ("+","-","IN+","IN-","ADJ") and n not in groups["ground"] and len(it["pins"])>=3:add("analog",r,k)
                if f in ("AREF","VREF","BYPASS","THRES","TRIG","CONT") and n not in groups["ground"]:add("analog",r,k)
                if label(n) in ("SCK","SCLK"):add("clock",r,k)
            if re.fullmatch(r"X[IO]|X(TAL)?[12].*|OSC(IN|OUT)",f):add("clock",r,k)
            if re.fullmatch(r"(U|USB)?D[+-]",f):ports.setdefault(r,{})[f[-1]]=n
        if "crystal" in it["fp"].lower():
            for k in it["pins"]:add("clock",r,k)
    for r,legs in sorted(ports.items()):
        if set(legs)!={"+","-"} or legs["+"]==legs["-"]:continue
        pair={}
        for sign,net in legs.items():
            chain=[net]
            for s,k in d["nets"][net]:
                other=items[s]
                if s==r or not other["fp"].lower().startswith("resistor") or len(other["pins"])!=2:continue
                far=next((v for v in other["pins"].values() if v!=net),None)
                if far and any(far in p.values() for p in ports.values()):chain.append(far)
            pair[sign]=sorted(set(chain))
        if set(pair["+"])&set(pair["-"]):continue
        if pair not in pairs:pairs.append(pair)
    for p in pairs:groups["diff"].update(p["+"]+p["-"])
    for key in ("supply","ground","logic","phase","sense","pump","analog","clock","diff"):groups[key]
    warnings=[]
    for n in groups["logic"]|groups["supply"]:
        outputs=[r+"."+k for r,k in d["nets"][n] if re.fullmatch("VO|VOUT|V[0-9]P[0-9]OUT",function(items[r],k))]
        if len(outputs)>1:warnings.append(dict(problem="multiple_regulator_outputs",net=n,pads=sorted(outputs)))
    return dict(groups={k:sorted(v) for k,v in sorted(groups.items())},pairs=pairs,proof=proof,
                review=sorted(warnings,key=lambda w:w["net"]),limits="Geometry only. Ampacity, temperature, impedance and return current unverified.")

def estimate(d,p):
    g=d["joint"]["groups"]
    m=p["nets"]
    def length(names):return round(sum(m.get(n,{}).get("mst_mm",0) for n in names),4)
    return {**{k:length(g[k]) for k in ("supply","phase","sense","pump","analog","clock","diff")},
            "skew":round(sum(abs(length(row["+"])-length(row["-"])) for row in d["joint"]["pairs"]),4),
            "area":p["metrics"]["area_mm2"],"total":p["metrics"]["wire_mm"],
            "load":p["metrics"]["peak_load"]}


# Exploratory width preferences in mm, never current ratings or lower bounds.
WIDTH_MM={"phase":.65,"supply":1.0,"sense":.45,"ground":.4,"logic":.35}

def priority(d):
    groups=d["joint"]["groups"]
    return list(dict.fromkeys(d["c"]["critical"]+[n for key in
        ("diff","sense","phase","pump","supply","clock","ground","logic") for n in groups[key]]))

def widen(d,p,wire):
    """Grow segments only within available clearance, preserving centerlines."""
    from .router import pad_geometry,npth_margin
    from shapely import LineString,Point,box,STRtree
    groups=d["joint"]["groups"]
    targets={n:max(w for k,w in WIDTH_MM.items() if n in groups[k])*MM
             for kind in WIDTH_MM for n in groups[kind]}
    tracks=wire["tracks"]
    obs=[]
    for q in pads(d,p["poses"]):
        for z,shape in pad_geometry(q,p["poses"][q["ref"]]).items():
            obs.append((shape,z,q["net"],0,None,npth_margin(q,0)))
    for net,at in wire["vias"]:
        obs.append((Point(at),None,net,d["c"].get("via_nm",[700000])[0]//2,None,0))
    from .router import part_areas
    for _,area,region in part_areas(d,p):
        if area['tracks']:
            for z in area['faces']:obs.append((region,z,None,0,None,0))
    for rect in d["c"]["keepouts"]:obs.append((box(*rect),None,None,0,None,0))
    for row in tracks:obs.append((LineString(row[2:4]),row[1],row[0],0,row,0))
    index=STRtree([q[0] for q in obs])
    policies=d["policy"]
    w,h=p["size"]
    max_gap=max(max(policy["pad_gap"],policy["track_gap"],*policy["pair_gaps"].values()) for policy in policies.values())
    max_gap+=max([*targets.values(),d["c"].get("via_nm",[700000])[0]]+[t[4] for t in tracks])/2+5001
    changes=Counter()
    for row in sorted(tracks,key=lambda t:(-targets.get(t[0],0),t)):
        n,z,a,b,initial=row
        if n not in targets or targets[n]<=initial:continue
        pol=policies[n]
        line=LineString([a,b])
        r=min(targets[n]/2,min(min(x,y,w-x,h-y) for x,y in (a,b))-pol["track_edge"])
        # Do not consume another net's reserved pair clearance.
        for i in index.query(line,predicate="dwithin",distance=r+max_gap):
            shape,layer,other,radius,t,hole_gap=obs[i]
            if other==n or layer not in (None,z):continue
            gap=max(pol["pad_gap"],pol["track_gap"],pol["pair_gaps"].get(other,0))
            if other in policies:
                q=policies[other]
                gap=max(gap,q["track_gap"],q["pair_gaps"].get(n,0))
            gap=max(gap,hole_gap)
            r=min(r,line.distance(shape)-gap-(t[4]/2 if t else radius)-5000)
            if t and targets.get(other,0)>=targets[n] and targets[n]>initial:
                # Split available space equally between competing power traces.
                r=min(r,max(t[4]/2,(line.distance(shape)-gap-5000)/2))
        row[4]=max(initial,int(2*r//25000)*25000)
        if row[4]>initial:changes[n]+=1
    wire["routing"]["growth"]=dict(changed=dict(changes),preferences_mm=WIDTH_MM)
    return wire

def measure(meta,board,aliases=None):
    """Same metric on refilled, independently extracted KiCad geometry for every arm."""
    import shapely as sh
    from pcb_rules.topology import polygon
    names={v:k for k,v in (aliases or {}).items()}
    def net(t):return names.get(t["net"],t["net"])
    groups=meta["groups"]
    # KiCad IDs enumerate front, back, then inner copper. Use physical stack order.
    raw=board["layers"]
    layers=[raw[0],*raw[2:],raw[1]] if len(raw)>2 else raw
    outline=polygon(board["outline"])
    if outline.is_empty:raise ValueError("No valid board outline")
    edges=outline.bounds
    by_net=defaultdict(list)
    vias=Counter(net(t) for t in board["vias"])
    for t in board["tracks"]:
        by_net[net(t)].append(t)
    def rows(keys):return [t for n in sorted(set(keys)) for t in by_net[n]]
    def stats(keys):
        ts=rows(keys)
        length=sum(t["length"] for t in ts)
        return dict(mm=round(length/MM,4),vias=sum(vias[n] for n in set(keys)),
            squares=round(sum(t["length"]/t["width"] for t in ts),4),
            min_mm=min((t["width"]/MM for t in ts),default=None),
            mean_mm=round(sum(t["length"]*t["width"] for t in ts)/length/MM,4) if length else None,
            below_035_mm=round(sum(t["length"] for t in ts if t["width"]<350000)/MM,4))
    def lines(ts):
        for t in ts:
            if t["arc"]:raise ValueError("Arc reference projection not supported")
            yield t["layer"],sh.LineString([t["a"],t["b"]])
    by_layer=defaultdict(list)
    for plane in board["planes"]:
        if net(plane) in groups["ground"]:
            by_layer[plane["layer"]].append(sh.make_valid(polygon(plane["polygons"])))
    ground={layer:sh.union_all(polys) for layer,polys in by_layer.items()}
    def reference(keys):
        coverage=length=0.
        for layer,line in lines(rows(keys)):
            z=layers.index(layer)
            adjacent=[ground[l] for i,l in enumerate(layers) if abs(i-z)==1 and l in ground]
            if adjacent:coverage+=line.intersection(sh.union_all(adjacent)).length
            length+=line.length
        return dict(length_mm=round(length/MM,4),uncovered_mm=round(max(0,length-coverage)/MM,4),
                    covered_pct=round(100*coverage/length,3) if length else None)
    pairs=[]
    for pair in meta["pairs"]:
        a,b=pair["+"],pair["-"]
        plus,minus=stats(a),stats(b)
        near=0.
        for x,y in ((a,b),(b,a)):
            opposite=list(lines(rows(y)))
            for layer,line in lines(rows(x)):
                local=[seg for face,seg in opposite if layer==face]
                if local:near+=line.intersection(sh.union_all(local).buffer(MM)).length
        length=plus["mm"]+minus["mm"]
        pairs.append(dict(nets=pair,plus=plus,minus=minus,skew_mm=round(abs(plus["mm"]-minus["mm"]),4),
             near_1mm_pct=round(100*near/MM/length,3) if length else None))
    sensitive=("sense","clock","diff","analog")
    refs={k:reference(groups[k]) for k in sensitive}
    refs["sensitive"]=reference([n for k in sensitive for n in groups[k]])
    return dict(area_mm2=round(outline.area/MM**2,4),size_mm=[round((edges[i+2]-edges[i])/MM,3) for i in (0,1)],
        layers=layers,ground_fill=sorted(ground),groups={k:stats(ns) for k,ns in groups.items()},
        by_net={n:stats([n]) for n in sorted({n for ns in groups.values() for n in ns})},
        pairs=pairs,reference=refs,total=stats(set(by_net)|set(vias)))

WEIGHTS={"power":18,"sense":13,"analog":6,"clock":13,"diff":15,"return":13,"area":10,"vias":9,"wire":3}

POWER_WEIGHTS={"power":19,"loop":20,"vias":19,"sense":8,"analog":4,"clock":7,"diff":9,"return":7,"area":5,"wire":2}

def vector(m):
    g=m["groups"]
    def cost(key):return g[key]["mm"]+6*g[key]["vias"]
    power=sum(g[k]["squares"]+.8*g[k]["below_035_mm"]+8*g[k]["vias"] for k in ("phase","supply"))
    mismatch=sum(5*p["skew_mm"]+.2*(100-(p["near_1mm_pct"] or 0)) for p in m["pairs"])
    ext={}
    if "power_copper" in m:
        copper=m["power_copper"]
        ext["loop"]=copper["loop_total_mm"]+100*copper["unresolved"]
        phase=copper["phase_total"] if copper["phase_total"] is not None else g["phase"]["squares"]
        # Capped area credit per rail avoids rewarding disconnected or excessive pours.
        gain=copper["additional_mm2"]
        supply=g["supply"]
        credit=min(.30,gain/max(1,4*(supply["mm"]+g["phase"]["mm"])))
        paired=sum(int(t["connected"]) for t in copper["bridges"])
        power=phase+(supply["squares"]+supply["below_035_mm"])*(1-credit)+8*(supply["vias"]+g["phase"]["vias"]-1.5*paired)
    return {k:round(v,4) for k,v in dict(**ext,power=power,sense=cost("sense")+.15*g["sense"]["squares"],
         analog=cost("analog"),clock=cost("clock"),diff=cost("diff")+mismatch,
         area=m["area_mm2"],vias=m["total"]["vias"],wire=m["total"]["mm"],
         **{"return":m["reference"]["sensitive"]["uncovered_mm"]}).items()}

def rank(rows):
    feasible=[r for r in rows if r["status"]=="PASS"]
    if not feasible:return None
    for row in feasible:row["cost"]=vector(row["metrics"])
    # Bounded relative regret, with a fixed floor for near-zero dimensions.
    floors=dict(power=100,sense=10,analog=20,clock=30,diff=25,area=100,vias=10,wire=100,**{"return":10})
    weights=POWER_WEIGHTS if "loop" in feasible[0]["cost"] else WEIGHTS
    floors["loop"]=10
    best={k:min(r["cost"][k] for r in feasible) for k in weights}
    for r in feasible:
        c=r["cost"]
        r["pareto"]=not any(o["cost"]!=c and all(o["cost"][k]<=c[k] for k in c) for o in feasible)
        r["loss"]=round(sum(w*(c[k]-best[k])/max(floors[k],c[k]) for k,w in weights.items()),7)
    return min((r for r in feasible if r["pareto"]),key=lambda r:(r["loss"],r["id"]))


def next_layout(rest,best,last):
    """Choose compact alternatives using the incumbent's actual detours and via counts."""
    weights={"phase":2,"supply":1,"clock":2,"analog":1,"diff":2,"sense":3,"skew":1,"area":5,"total":2}
    if "loop" in last["estimate"]:
        weights["loop"]=4
        if best:weights["loop"]+=min(5,best["cost"]["loop"]/max(1,best["estimate"]["loop"]))
    if best:
        for k in ("supply","phase","clock","analog","diff","sense"):
            data=best["metrics"]["groups"][k]
            weights[k]*=min(4,max(1,(data["mm"]+5*data["vias"])/max(1,best["estimate"][k])))
        weights["skew"]+=min(4,sum(pair["skew_mm"] for pair in best["metrics"]["pairs"]))
        if best["metrics"]["reference"]["sensitive"]["uncovered_mm"]>0:
            for k in ("clock","analog","diff","sense"):weights[k]+=1
    def score(q):
        e=q["estimate"]
        cost=sum(w*e[k]/max(1,last["estimate"][k]) for k,w in weights.items())
        if last["status"]!="PASS" and q["search"]["style"]==last["attempt"]:cost+=2
        if best and last["attempt"]==q["search"]["style"]:cost+=.8
        return cost,q["id"]
    return min(rest,key=score),dict(incumbent=best and best["id"],weights=weights,avoid_failed=last["status"]!="PASS")

def rank_copper(trials):
    """Avoid shortening one supply bank at the expense of a different regulator."""
    winner=rank(trials)
    valid={r["id"]:r for r in trials if r["status"]=="PASS"}
    if any("integrity" in r["metrics"] for r in valid.values()):
        from .integrity import choose
        return choose(trials)
    if any(r["id"] in ("mesh","shield") for r in trials):
        from .pdn import choose
        return choose(valid)
    if set(valid)!={"traces","local"}:return winner
    def banks(r):
        totals=defaultdict(float)
        for x in r["metrics"]["power_copper"]["loops"]:
            totals[x["pin"].split(".")[0],x["net"]]+=x["projected_mm"]
        return totals
    local,plain=valid["local"],valid["traces"]
    if plain["metrics"].get("pdn",{}).get("reference_method"):
        from .parity import regressions
        losses=regressions(plain["metrics"],local["metrics"])
        if plain["metrics"].get("pin_evidence",{}).get("joint_version"):
            from .coupled import guard
            losses.extend(guard(plain["metrics"],local["metrics"]))
        if losses:
            local["guard"]="electrical:"+",".join(losses)
            return plain
    a,b=banks(local),banks(plain)
    # Two grid pitches for boundary rounding. No loss of resolvable returns.
    if (local["metrics"]["power_copper"]["unresolved"]>plain["metrics"]["power_copper"]["unresolved"]
        or any(key not in a or a[key]>v+.2 for key,v in b.items())):
        local["guard"]="return_detour"
        return plain
    return winner

def audit_joint(run,m,d,result):
    from .project import sha
    from pathlib import Path
    import json
    path=run/"joint.json"
    if sha(path)!=m["joint_sha256"]:raise ValueError("Joint ledger changed")
    book=json.loads(path.read_text())
    before=digest(book)
    if d.get("topology"):
        from .topology import audit,select,legacy_select,POLICY
        audit(run,m,d,book)
        if d.get("decision_policy"):
            if d["decision_policy"]!=POLICY or book["policy"]!=POLICY or m["kernel_version"]!=("planner-0.14" if d.get("protected_version") else "planner-0.13" if d.get("pdn_version") else "planner-0.12" if d.get("causal") else "planner-0.11"):
                raise ValueError("Selection policy changed")
            issues=d["joint"]["review"]+[x["observation"] for x in m.get("circuit_concerns",[])]
            if m.get("engineering_release")!={"status":"HOLD" if issues else "UNVERIFIED",
                        "issues":issues,"limits":d["joint"]["limits"]}:
                raise ValueError("Release status changed")
            if d.get("causal"):
                from .causal import audit as audit_causal
                audit_causal(run,m,d,book)
            if d.get("regional"):
                from .regional import audit as audit_region
                audit_region(run,m,d,book)
            winner=select(book["rows"])
            if m.get("experiment_mode") or "notebook" in book:
                from .experiments import audit as audit_experiments
                audit_experiments(run,m,book)
        else:winner=legacy_select(book["rows"])
    else:winner=rank(book["rows"])
    if d.get("power"):
        from .power import identify as power_intent
        if d["power"]!=power_intent(d):raise ValueError("Power intent changed")
    if (not winner or book["weights"]!=(POWER_WEIGHTS if d.get("power") else WEIGHTS) or before!=digest(book) or
        winner["id"]!=book["selected"] or winner["id"]!=m["candidate_id"] or
        winner["board_sha256"]!=result["board_sha256"] or winner["metrics"]!=result["rules"]["joint"]
        or winner["metrics"]!=m["verification"]["rules"]["joint"] or d["joint"]!=identify(d)):
        raise ValueError("Joint measurement or decision changed")
    for r in book["rows"]:
        if "copper_trials" in r:
            variants=r["copper_trials"]
            locked=digest(variants)
            decision=rank_copper(variants)
            if d.get("integrity_version")==24:
                if (locked!=digest(variants) or any("integrity" not in t["metrics"] for t in variants if t["status"]=="PASS")):
                    raise ValueError("Electrical comparison changed")
                if "integrity_control" in r:
                    from copy import deepcopy
                    standard=[x for x in variants if x["id"] in ("local","mesh","shield","stitched","traces")]
                    if rank_copper(deepcopy(standard))["id"]!=r["integrity_control"]:
                        raise ValueError("Electrical control changed")
            if d.get("pdn_version"):
                from .pdn import compare
                if r["controlled"]!=compare(variants,d):raise ValueError("Power counterfactual changed")
                if decision and r.get("metrics")!=decision["metrics"]:raise ValueError("Power metric mismatch")
            if decision and (decision["id"]!=r["chosen"] or decision["board_sha256"]!=r.get("board_sha256")
                    or decision["metrics"]!=r["metrics"]):raise ValueError("Power trial choice changed")
            for alt in variants:
                if alt["id"]==r["chosen"]:continue
                if not alt["dir"].startswith("attempt-") or Path(alt["dir"]).name!=alt["dir"]:raise ValueError("Trial path")
                a=run/alt["dir"]
                if sha(a/Path(m["pcb"]).name)!=alt["board_sha256"] or sha(a/"snapshot.json")!=alt["snapshot_sha256"]:
                    raise ValueError("Copper trial changed")
        if "dir" not in r:continue
        if Path(r["dir"]).name!=r["dir"]:raise ValueError("Invalid trial directory")
        folder=run/r["dir"]
        pcb=folder/Path(m["pcb"]).name
        if sha(pcb)!=r["board_sha256"] or sha(folder/"snapshot.json")!=r["snapshot_sha256"]:
            raise ValueError("Trial board or snapshot changed")
