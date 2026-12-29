"""Local, opt-in DSN/SES routing. Only contracted outer-layer copper is adopted."""
import os
import re
import shutil
import subprocess
from pathlib import Path
from time import monotonic
from .project import bridge, sha, save, digest
from .rulebook import OFFSET, FACES, VIA, DRILL
from .router import route, NoRoute, bevel, simplify_copper

def infer_fanout(d,options,raw,extra):
    """Only estimate an unspecified process for dense, fine-pitch designs."""
    if ((options.router!="freerouting" and not d.get("joint")) or options.freerouting_net or extra or d["context"]
            or set(raw)&{"width_mm","clearance_mm","net_widths_mm",
                                                "critical_nets","plane_nets"}):
        return
    for ref,it in sorted(d["items"].items()):
        pads=[p for p in it["pads"] if p["pin"] and p["shapes"] and not p["through"]]
        dense=len(d["items"])>=20 and len(pads)>=16
        # A fine-pitch component can constrain fanout even on a small board.
        if not dense and (not d.get("decision_policy") or len(pads)<6):continue
        pitch=min((abs(a["x"]-b["x"])+abs(a["y"]-b["y"])
                   for i,a in enumerate(pads) for b in pads[:i] if a["pin"]!=b["pin"]
                   and (a["x"]==b["x"] or a["y"]==b["y"])),default=10**9)
        if 0<pitch<=(650000 if dense else 500000):
            d["auto_fanout"]=dict(trigger=ref,pitch_nm=pitch,assumption="signal geometry only, no current rating")
            return


def tools():
    java=os.getenv("FREEROUTING_JAVA") or shutil.which("java")
    jar=os.getenv("FREEROUTING_JAR")
    if not jar or not Path(jar).is_file() or not java or not Path(java).is_file():
        raise ValueError("Set FREEROUTING_JAR and FREEROUTING_JAVA to local files")
    return Path(java).resolve(),Path(jar).resolve()

def configure(d,options):
    requested=set(options.freerouting_net)
    if options.router=="native":
        if requested: raise ValueError("--freerouting-net requires --router freerouting")
        return dict(name="native")
    java,jar=tools()
    target={n for n,pins in d["nets"].items() if len(pins)>1}
    protected=set(d["c"]["critical"])|set(d["c"]["planes"])
    if d.get("joint"):
        from .objectives import priority
        protected.update(priority(d))
    if requested and not requested<=target-protected:
        raise ValueError("Cannot delegate unknown, plane, critical or single-terminal nets")
    allowed=requested or (target-protected-set(d["c"]["widths"]))
    if not allowed:raise ValueError("No delegable signal networks")
    auto="via_nm" in d["c"] and not d.get("joint")
    return dict(name="freerouting",fanout=auto,max_passes=50 if auto else (15 if d.get("joint") else 8),
                variant_seed=getattr(options,"freerouting_seed",552) if auto else 0,
                via_nm=d["c"].get("via_nm",[VIA,DRILL]),allow=sorted(allowed),protected=sorted(set(d["nets"])-allowed),
                jar_sha256=sha(jar),java_sha256=sha(java))

def parse(source):
    # Only parse KiCad's own export. The parser declaration contains a literal
    # unpaired quote, and the pcb header may contain a full unquoted path.
    source=re.sub(r'^\(pcb [^\n]*','(pcb route.dsn',source,count=1)
    source=source.replace('(string_quote ")','(string_quote __QUOTE__)')
    tokens=re.findall(r'\(|\)|"[^"]*"|[^\s()"]+',source)
    root=[]
    stack=[root]
    for tok in tokens:
        if tok=='(':
            child=[]
            stack[-1].append(child)
            stack.append(child)
        elif tok==')':
            if len(stack)<2:raise ValueError("Malformed DSN")
            stack.pop()
        else:stack[-1].append(tok)
    if len(stack)!=1 or len(root)!=1 or root[0][0]!="pcb":raise ValueError("Malformed DSN")
    return root[0]

def emit(node):
    if isinstance(node,str):return node
    if node==["string_quote","__QUOTE__"]:return '(string_quote ")'
    return '('+' '.join(emit(value) for value in node)+')'

def children(node,key):
    return [q for q in node if isinstance(q,list) and q and q[0]==key]

def only(node,key):
    item,=children(node,key)
    return item

def um(value):
    return f"{value/1000:.3f}".rstrip('0').rstrip('.')

def project(source,d,ordering=0):
    root=parse(source)
    if only(root,"unit")[1]!="um":raise ValueError("Unexpected DSN unit")
    structure=only(root,"structure")
    network=only(root,"network")
    library=only(root,"library")
    if d["router"].get("fanout") or d.get("topology"):
        # KiCad writes footprints in UUID order. Regenerated UUIDs otherwise
        # perturb fanout order on every run, even with identical coordinates.
        def key(node):
            if not ordering:return emit(node)
            return digest([ordering,node[1] if isinstance(node,list) else node])
        placement=only(root,"placement")
        # KiCad also allocates ::1, ::2 ... to equivalent package variants in
        # encounter order. Rename image definitions and their uses together.
        variants={}
        for item in children(placement,"component"):
            original=re.sub(r'::[0-9]+(?="?$)', '',item[1]).strip('"')
            # Same copper + courtyard can collapse several library IDs into
            # one DSN image. Resolve its label using *all* member references.
            refs=[v[1].strip('"') for v in children(item,"place")]
            ids=[d["items"][ref]["fp"] for ref in refs if ref in d.get("items",{})]
            name=max(ids) if ids and all(re.fullmatch(r'[A-Za-z0-9_.:+-]+',s) for s in ids) else original
            variants.setdefault(name,[]).append(item)
        rename={}
        for name,rows in variants.items():
            def variant_key(item):
                return digest([d["router"].get("variant_seed",0),sorted(v[1] for v in children(item,"place"))])
            quoted=any(v[1].startswith('"') for v in rows) or '-' in name
            names=[name+("::"+str(i) if i else "") for i in range(len(rows))]
            if quoted:names=['"'+n+'"' for n in names]
            rename.update((v[1],n) for v,n in zip(sorted(rows,key=variant_key),names))
        for image in children(library,"image"):
            image[1]=rename.get(image[1],image[1])
        for component in children(placement,"component"):
            component[1]=rename[component[1]]
            component[2:]=sorted(component[2:],key=key)
        for n in children(network,"net"):
            for pins in children(n,"pins"):pins[1:]=sorted(pins[1:],key=key)
        for section in (placement,library,network):
            section[1:]=sorted(section[1:],key=key)
    nets={v[1].strip('"'):v[1] for v in children(network,"net")}
    if set(nets)!=set(d["nets"]):raise ValueError("Unexpected DSN net set")
    layers=[q[1] for q in children(structure,"layer")]
    if len(layers)!=d["c"]["layers"]:raise ValueError("Unexpected DSN stack")
    diameter,drill=d["c"].get("via_nm",[VIA,DRILL])
    via=f'"Via[0-{len(layers)-1}]_{um(diameter)}:{um(drill)}_um"'
    only(structure,"via")[1:]=[via]
    if not any(p[1]==via for p in children(library,"padstack")):
        library.append(["padstack",via,*[["shape",["circle",l,um(diameter)]] for l in layers],["attach","off"]])
    # Restrict the external router to outer copper. Leave the supplied inner planes intact.
    for layer in children(structure,"layer"):
        if layer[1].strip('"') in {f"In{i+1}.Cu" for i in range(len(d["c"]["planes"]))}:
            only(layer,"type")[1]="power"
    gap=(0 if d["router"].get("fanout") else 10000)+max([d["c"]["clearance"]]+[v for p in d["policy"].values()
            for v in (p["track_gap"],p["pad_gap"],*p["pair_gaps"].values())])
    only(structure,"rule")[1:]=[["width",um(d["c"]["width"])],["clearance",um(gap)]]
    for l,t,r,b in d["c"]["keepouts"]:
        for layer in FACES:
            structure.append(["keepout",["rect",layer,um(OFFSET+l),um(-OFFSET-b),um(OFFSET+r),um(-OFFSET-t)]])
    for name in ("class","class_class"):
        for item in children(network,name):network.remove(item)
    ignore=[]
    for i,(net,token) in enumerate(sorted(nets.items())):
        policy=d["policy"][net]
        label="LC"+str(i)
        if net not in d["router"]["allow"]:ignore.append(label)
        allowed=[l for l in FACES if policy["layers"] is None or l in policy["layers"]]
        if not allowed:raise NoRoute("No external routing layers",net)
        network.append(["class",label,token,
                        ["rule",["width",um(policy["width"])],["clearance",um(gap)]],
                        ["circuit",["use_layer",*allowed],["use_via",via]]])
    wiring=only(root,"wiring")
    for obj in children(wiring,"wire")+children(wiring,"via"):
        if only(obj,"net")[1].strip('"') not in d["router"]["protected"]:
            raise ValueError("Unexpected copper in seed DSN")
        for old in children(obj,"type"):obj.remove(old)
        obj.append(["type","protect"])
    return '(pcb route.dsn\n  '+'\n  '.join(emit(node) for node in root[2:])+'\n)\n',ignore

def adopt(d,seed,imported,repairs=None):
    """Never write SES placements or foreign edits to the destination."""
    allowed=set(d["router"]["allow"])
    tracks=list(seed["tracks"])
    vias=list(seed["vias"])
    received=set()
    for net,z,a,b,width in imported["tracks"]:
        if net not in d["nets"]: raise NoRoute("Unrecognized SES network")
        if net not in allowed:continue
        p=d["policy"][net]
        if z not in (0,1) or (p["layers"] is not None and FACES[z] not in p["layers"]):
            raise NoRoute("SES used an unauthorized layer",net)
        if width<p["width"]:
            if not d["router"].get("fanout") or repairs is None or width<=0:
                raise NoRoute("SES width below minimum",net)
            repairs.append(dict(net=net,start=a,end=b,layer=z,original_nm=width,width_nm=p["width"]))
            width=p["width"]
        tracks.append([net,z,list(a),list(b),width])
        received.add(net)
    for net,at,w,drill in imported["vias"]:
        if net not in d["nets"]: raise NoRoute("Unrecognized SES via")
        if net not in allowed: continue
        if [w,drill]!=d["c"].get("via_nm",[VIA,DRILL]) or not d["policy"][net]["via_allowed"]:
            raise NoRoute("Unexpected SES via type",net)
        vias.append([net,at])
    if received!=allowed:
        missing=sorted(allowed-received)
        err=NoRoute("SES missing delegated nets "+str(missing),missing[0])
        err.nets=missing
        raise err
    return tracks,vias

def run(d,cand,report,version,attempt,deadline,folder):
    java,jar=tools()
    backend=d["router"]
    if sha(jar)!=backend["jar_sha256"] or sha(java)!=backend["java_sha256"]:
        raise ValueError("Freerouting executable changed")
    seed=route(d,cand,report,version,attempt,deadline,skip=backend["allow"],**({"step":100000} if d.get('joint') else {}))
    if not d.get("topology"):
        return external(d,cand,seed,attempt,deadline,folder)
    from . import topology as tp
    base,start=tp.analog_seed(d,cand,seed,deadline)
    held,trunk=tp.reserve(base,cand,start,deadline)
    results={}
    ledger=[]
    failure=None
    plated,tree=tp.plated_trunk(base,cand,start,deadline)
    trials=[(base,start,folder,155),(held,trunk,folder.with_name(folder.name+"-planned"),115),
            (plated,tree,folder.with_name(folder.name+"-tree"),145),
            (base,start,folder.with_name(folder.name+"-short"),105)]
    if base is not d:trials.append((d,seed,folder.with_name(folder.name+"-open"),110))
    for i,(design,wire,output,price) in enumerate(trials):
        if i==1 and not wire["routing"]["reserved"]:continue
        if i==2 and not wire["routing"].get("plated_tree"):continue
        if i and deadline-monotonic()<32:break
        if i>=3 and results:
            chosen=tp.choose_route(ledger)
            win=next(z for z in ledger if z["source"]==chosen)
            if i==4 or (sum(win["detours"].values())<42 and win["actual"]["signal_vias"]<=22):break
        record=dict(source=output.name,reserved=list(wire["routing"].get("reserved",{})),status="NO_ROUTE",
                  analog=wire["routing"].get("analog_front",{}),plated=wire["routing"].get("plated_tree",{}),price=price)
        ledger.append(record)
        try:
            trial=dict(design,router=dict(design["router"],via_price=price))
            routed=external(trial,cand,wire,attempt,deadline,output)
            gaps=tp.open_signals_for_board(d,cand,routed)
            if gaps:raise NoRoute("Separated signal islands "+str(gaps),gaps[0])
        except (NoRoute,TimeoutError) as exc:
            failure=exc
            record.update(reason=str(exc))
            continue
        record.update(status="ROUTED",actual=tp.actual(d,routed),mm=tp.length(routed["tracks"]),
                      sensitive=tp.signal_cost(d,routed),detours=tp.excess(cand,routed),
                      dsn=routed["routing"]["dsn_sha256"],ses=routed["routing"]["ses_sha256"])
        results[output.name]=routed
    if not results:raise failure
    best=results[tp.choose_route(ledger)]
    best["routing"]["alternatives"]=ledger
    return best

def external(d,cand,seed,attempt,deadline,folder):
    java,jar=tools()
    backend=d["router"]
    if d.get("topology"):backend=dict(backend,via_price=backend.get('via_price',180))
    folder.mkdir(exist_ok=False)
    path=folder/"seed.kicad_pcb"
    raw=folder/"original.dsn"
    dsn=folder/"route.dsn"
    session=folder/"route.ses"
    bridge("create",items=d["items"],file=str(path),via_nm=backend.get("via_nm",[VIA,DRILL]),nets=d["nets"],libroot=d["libroot"],
           size=cand["size"],poses=cand["poses"],tracks=seed["tracks"],vias=seed["vias"],
           **{k:d["c"][k] for k in ("fixed","layers","planes","edge","clearance","keepouts")})
    bridge("export_dsn",file=str(path),dsn=str(raw))
    ordering=(6,0,1)[attempt%3] if backend.get("fanout") else 0
    text,ignore=project(raw.read_text(),d,ordering=ordering)
    dsn.write_text(text)
    save(folder/"scope.json",dict(backend,ignored_classes=ignore,seed=seed,dsn_sha256=sha(dsn)))
    args=[str(java),"-Djava.awt.headless=true","-Dhttp.proxyHost=127.0.0.1","-Dhttp.proxyPort=9",
          "-Dhttps.proxyHost=127.0.0.1","-Dhttps.proxyPort=9","-Dhttp.nonProxyHosts=",
          "-jar",str(jar),"-de",str(dsn),"-do",str(session),"--gui.enabled=false",
          "--api_server.enabled=false","--mcp_server.enabled=false","--profile.allow_telemetry=false",
          "--usage_and_diagnostic_data.disable_analytics=true","--router.fanout.enabled="+str(backend.get("fanout",False)).lower(),
          "--router.automatic_neckdown=false","--router.optimizer.enabled=false","--router.autorouter.max_passes="+str(backend.get("max_passes",8)),
          "--user_data_path="+str(folder/"router-data")]
    if d.get("topology"):args.append("--router.scoring.via_costs="+str(backend.get("via_price",180)))
    if ignore:args.append("--router.autorouter.ignore_net_classes="+",".join(ignore))
    remaining=deadline-monotonic()
    if remaining<=0:raise TimeoutError("Routing budget")
    env={k:v for k,v in os.environ.items() if k in ("HOME","PATH","LANG","LC_ALL","TMPDIR","SYSTEMROOT")}
    with (folder/"freerouting.log").open("xb") as log:
        try:
            res=subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,cwd=folder,env=env,
                               timeout=min(remaining,145 if backend.get("fanout") else 75))
        except subprocess.TimeoutExpired as exc:raise TimeoutError("Freerouting timeout") from exc
    if res.returncode or not session.exists() or not session.stat().st_size:
        raise RuntimeError("Freerouting failed. Inspect "+folder.name+"/freerouting.log")
    if session.stat().st_size>64*1024**2:raise ValueError("Unexpected SES size")
    before=sha(session)
    imported=bridge("session",file=str(path),session=str(session),imported=str(folder/"imported.kicad_pcb"))
    if before!=sha(session):raise ValueError("Session changed during import")
    widened=[]
    tracks,vias=adopt(d,seed,imported,widened)
    changes=bevel(tracks,vias,set(backend["allow"]),100000 if d.get('joint') or backend.get("fanout") else 500000,tolerance_nm=100)
    edits=simplify_copper(tracks,vias,set(backend["allow"]))
    return dict(tracks=tracks,vias=vias,routing=dict(algorithm="freerouting",source=folder.name,
                widened=widened,reductions=edits,ordering=ordering,
                bevels=changes,scratch_rounding_nm=imported["scratch_rounding_nm"],
                routed=backend["allow"],protected=backend["protected"],seed_routing=seed["routing"],
                dsn_sha256=sha(dsn),ses_sha256=before,jar_sha256=backend["jar_sha256"]))
