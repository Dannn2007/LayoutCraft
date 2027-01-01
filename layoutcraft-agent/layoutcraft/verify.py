"""Separate readback, netlist and native DRC checks. Never rely on router success."""
from pathlib import Path
from math import dist
import json
from .project import bridge,load_netlist,execute,CLI,sha,save,digest,MM
from .geometry import errors

def project_copper(readback,d,size):
    """Check project-only restrictions even when KiCad project defaults are weaker."""
    from shapely import LineString, Point, box
    from itertools import combinations
    w,h=size
    c=d["c"]
    banned=[box(*v) for v in c["keepouts"]]
    failures=set()
    for n,z,a,b,width in readback["tracks"]:
        policy=d.get("policy",{}).get(n,{})
        need=policy.get("width",c["widths"].get(n,c["width"]))
        if width<need:failures.add("contract_width:"+n)
        if any(LineString([a,b]).distance(k)<=width/2 for k in banned):failures.add("contract_keepout:"+n)
    holes=readback["vias"]
    for n,(x,y),diameter,drill in holes:
        center=Point(x,y)
        if min(x,y,w-x,h-y)<c["edge"]+diameter/2:failures.add("via_edge:"+n)
        if any(center.distance(k)<=diameter/2 for k in banned):failures.add("via_keepout:"+n)
        for other,z,a,b,width in readback["tracks"]:
            if n!=other and LineString([a,b]).distance(center)<(diameter+width)/2+c["clearance"]:
                failures.add("via_track_clearance:"+n+":"+other)
    for (n,a,w1,_),(m,b,w2,_) in combinations(holes,2):
        if n!=m and dist(a,b)<(w1+w2)/2+c["clearance"]:failures.add("via_clearance:"+n+":"+m)
    return sorted(failures)

def verify(sch, pcb, design, candidate, copper, out, domain=Path(".")):
    out.mkdir(parents=True,exist_ok=True)
    sch=Path(sch)
    pcb=Path(pcb)
    from .dependencies import sheets
    if sheets(sch)!=design.get("sheets",{}):raise ValueError("Schematic dependencies changed")
    xml=out/"independent.xml"
    execute([CLI,"sch","export","netlist","--format","kicadxml","-o",str(xml),str(sch)])
    electrical,nets=load_netlist(xml)
    readback=bridge("read",file=str(pcb))
    aliases=design.get("net_aliases",{})
    if aliases:
        reverse={v:k for k,v in aliases.items()}
        def restore(rows,column):
            for row in rows:
                if row[column] in aliases:raise ValueError("Unexpected unescaped net")
                row[column]=reverse.get(row[column],row[column])
            rows.sort()
        for it in readback["items"].values():restore(it["pads"],1)
        restore(readback["tracks"],0)
        restore(readback["vias"],0)
        restore(readback["zones"],1)
        for zone in readback.get("local_zones",[]):zone["net"]=reverse.get(zone["net"],zone["net"])
    faults=[]
    check=lambda ok,msg: None if ok else faults.append(msg)
    check(sha(sch)==design["source_hash"],"source_changed")
    check(nets==design["nets"],"electrical_delta")
    access=None
    if set(readback["items"])==set(design["items"]):
        from .mating import access_report
        actual=dict(size=candidate["size"],poses={r:q["pose"] for r,q in readback["items"].items()})
        access=access_report(design,actual)
        if access:check(not access["errors"],"mechanical_access")
    check(set(electrical)==set(readback["items"])==set(candidate["poses"]),"reference_set")
    expected_zones=[[f"In{i+1}.Cu",n,True] for i,n in enumerate(design["c"]["planes"])]
    local=copper.get("local_zones",[])
    if local or design.get("power"):
        if copper.get("routing",{}).get("wave",{}).get("requires_fill"):
            from .pdn import reference
            check(bool(reference(design)) and {t["layer"] for t in local if t["net"]==reference(design)}=={"F.Cu","B.Cu"},
                  "missing_required_ground_fill")
        from .power import validate_plan
        faults.extend(validate_plan(design,candidate,copper))
        check(sorted(local,key=lambda z:z["priority"])==readback.get("local_zones",[]),"local_zone_delta")
        expected_zones.extend([z["layer"],z["net"],True] for z in local)
    check(readback["layers"]==design["c"]["layers"] and readback["zones"]==sorted(expected_zones),"unexpected_layers_or_zones")
    for n,k in design["c"]["thermal"].items():
        check(sum(v[0]==n for v in readback["vias"])>=k,"PLANE-THERMAL-VIAS:"+n)
    check(all(sha(pcb.with_suffix(ext))==v for ext,v in design["context"].items()),"project_rules_changed")
    w,h=candidate["size"]
    corners=[[0,0],[w,0],[w,h],[0,h],[0,0]]
    check(readback['edges']==sorted([a,b] for a,b in zip(corners,corners[1:])),"outline_changed")
    # Recompute pad locations directly from library offsets, separate from placement transforms.
    for r,orig in electrical.items():
        if r not in readback["items"] or r not in candidate["poses"]: continue
        it=readback["items"][r]
        check(it.get("dnp",False)==orig.get("dnp",False),r+".dnp")
        check(it["value"]==orig["value"] and it["fp"]==orig["fp"],r+".part")
        check(it["locked"]==(r in design["c"]["fixed"]) and it["layer"]=="F.Cu",r+".lock_or_side")
        check(it["pose"]==candidate["poses"][r],r+".pose")
        x,y,ang=candidate["poses"][r]
        expected=[]
        for q in design["items"][r]["pads"]:
            a,b=q["x"],q["y"]
            for _ in range(ang//90): a,b=b,-a
            expected.append([q["pin"],orig["pins"].get(q["pin"],""),x+a,y+b])
        check(it["pads"]==sorted(expected),r+".pad_net_geometry")
    check(readback["tracks"]==sorted(copper["tracks"]),"track_delta")
    check(readback["vias"]==sorted([n,pt,*design["c"].get("via_nm",[700000,350000])] for n,pt in copper["vias"]),"via_delta")
    faults.extend(project_copper(readback,design,candidate["size"]))
    faults.extend(errors(design,candidate))
    drc_path=out/"drc.json"
    if drc_path.exists(): raise FileExistsError("Use a fresh verification directory")
    execute([CLI,"pcb","drc","--all-track-errors","--schematic-parity","--format","json",
             "-o",str(drc_path),str(pcb)],timeout=100)
    report=json.loads(drc_path.read_text())
    for key in ("violations","unconnected_items","schematic_parity"):
        if not isinstance(report.get(key),list): raise ValueError("DRC schema missing "+key)
    violations=report["violations"]
    problems=[v for v in violations if v.get("severity")!="warning"]
    check(not problems,"native_drc_error")
    check(not report["unconnected_items"],"unconnected")
    check(not report["schematic_parity"],"schematic_parity")
    check(bool(readback["tracks"] or readback["zones"]),"empty_copper")
    check(report.get("source")==pcb.name,"unexpected_drc_source")
    from .rulebook import postflight
    rules=postflight(pcb,design,out/"rules",domain,copper)
    # For P0 also audit joint checks if the standard rules passed but the
    # independent MCU overlay failed. Keep that failure in the strict verdict.
    check_joint = rules["verdict"]=="PASS" or (design.get("review_evidence") and "joint" in rules)
    if design.get("protected_version") and check_joint:
        from .protection import mechanical
        actual=mechanical(design,dict(size=candidate["size"],poses={r:x["pose"] for r,x in readback["items"].items()}))
        rules["joint"]["mechanical"]=actual
        check(not actual["clustered"],"support_distribution")
        if "mechanical" in candidate:check(actual==candidate["mechanical"],"mechanical_readback")
    if design.get("power") and check_joint:
        m=rules["joint"]["power_copper"]
        pd=rules["joint"].get("pdn")
        ground=[z for z in local if pd and z["net"]==pd["reference"]]
        if pd:check(pd["unreached_returns"]==0,"ground_disconnected")
        if design.get("fabrication_version") and design["c"]["layers"]==4 and len(design["c"]["planes"])==2 and len(set(design["c"]["planes"]))==1:
            check(bool(pd) and all(pd["ground_fill_mm2"].get(k,0)>0 for k in ("In1.Cu","In2.Cu")),"reference_plane_disconnected")
        if ground:
            check(len(ground)==2 and all(v>0 for v in pd["ground_fill_mm2"].values()),"ground_unfilled")
        check(m["local_count"]==len(local)-len(ground),"power_fill_count")
        check(all(x["connected"] for x in m["bridges"]),"disconnected_parallel")
        for n in {z["net"] for z in local if z not in ground}:
            check(m["added_by_net_mm2"].get(n,0)>0,"empty_local_gain:"+n)
    faults.extend("rule:"+rid for rid in rules["blocking"])
    check(rules["verdict"]=="PASS","rulebook_"+rules["verdict"])
    check(sha(pcb)==rules["board_sha256"],"postflight_board_changed")
    result=dict(rules=rules,status="FAIL" if faults else "PASS",failures=faults,components=len(electrical),
                nets=len(nets),tracks=len(readback["tracks"]),vias=len(readback["vias"]),
                copper_mm=round(sum(dist(t[2],t[3]) for t in readback["tracks"])/MM,3),
                drc_errors=len(problems),warnings=len(violations)-len(problems),
                unconnected=len(report["unconnected_items"]),parity=len(report["schematic_parity"]),
                board_sha256=sha(pcb),schematic_sha256=sha(sch),readback_hash=digest(readback),
                layers=readback["layers"],zones=readback["zones"],level="V3",kicad=report.get("kicad_version"),coverage="KiCad DRC, netlist, objects, coordinates, mechanical contract and active LayoutCraft rules")
    if "protect" in design:
        from .review_copper import audit
        pads=[(r+"."+pin,n,(x,y)) for r,it in readback["items"].items() for pin,n,x,y in it["pads"]]
        result["protection"]=audit(design["protect"],pads,readback)
        if not result["protection"]["passed"]:
            faults.extend("protect:"+reason for reason in result["protection"]["failures"])
            result["status"]="FAIL"
    if access:result["mating"]=access
    if "circuit_policy" in design and result["status"]=="PASS":
        from .circuits import readback as circuit_readback
        result["circuits"]=circuit_readback(design,readback)
        save(out/"circuit-readback.json",result["circuits"])
    save(out/"readback.json",readback)
    save(out/"verify.json",result)
    return result
