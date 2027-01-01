"""Read physical KiCad snapshots. No placement, route, ranking, or board-specific pin map."""
import collections
import json
import math
import re
from pathlib import Path

def knowledge(schematic, *, project_mode=False):
    from .review_knowledge import PARTS,CARDS,REFERENCES,snapshot
    text=Path(schematic).read_text(errors="replace").lower()
    matches={family for stem,(family,_) in PARTS.items() if re.search(r'\b'+re.escape(stem),text)}
    result={}
    extra=snapshot()
    for name,card in {**CARDS,**extra['cards']}.items():
        if (name in matches or not matches and name in text and re.fullmatch(r'[a-z0-9_]{4,}',name)
                or project_mode and any(s.strip().lower() in text for s in card.get("match",[]))):
            result[name]={k:card.get(k) for k in ('focus','tradeoff','verify','terms')}
            if project_mode:
                refs=REFERENCES|extra["references"]
                result[name]["sources"]=[refs[k] for k in card.get("references",[]) if k in refs]
    return result

def measure(b, *, contacts=None):
    """Return shortest projections and DC transfer resistance on actual filled copper.
    One mesh per net. Missing nodes stay missing, parallel contacts stay distinct.
    """
    import numpy as np
    from scipy import sparse
    from scipy.sparse.csgraph import connected_components,dijkstra
    from scipy.sparse.linalg import factorized
    from . import power_metrics as pm
    metal=pm.Metal(b,{})
    if pm.STEP!=100000:raise ValueError('Expected 0.1 mm mesh')
    nets=collections.defaultdict(list)
    # Keep the old front-only measurement for the historical experiment arms.
    missing=[]
    if contacts is None:
        for pin in sorted(metal.pins):
            pts=sorted(metal.pins_at(*pin))
            for n,pt in enumerate(pts):
                suffix='#'+str(n+1) if len(pts)>1 else ''
                nets[metal.pins[pin][0]['net']].append(('.'.join(pin)+suffix,pt,"F.Cu"))
    else:
        for group in contacts.values():
            for c in group:
                if not c["net"] or not c["layers"]:continue
                face = "F.Cu" if "F.Cu" in c["layers"] else c["layers"][0]
                nets[c["net"]].append((c["endpoint"],c["at"],face))
        for entries in nets.values():
            entries.sort(key=lambda t:t[0])
    rows={}
    for net,terms in sorted(nets.items()):
        if len(terms)<2:continue
        try:
            if len(terms)>85:raise ValueError('Too many terminals')
            boxes=[metal.image(net,z)[0].bounds for z in metal.faces if not metal.image(net,z)[0].is_empty]
            bbox=tuple(int(f(a)) for f,a in zip([min,min,max,max],zip(*boxes)))
            if (bbox[2]-bbox[0])*(bbox[3]-bbox[1])*len(metal.faces)>4e15:
                raise ValueError('Mesh limit')
            g=pm.Network(metal,net,bbox,diagonal=False)
            ids=[g.point(face,point) for _,point,face in terms]
            if min(ids)<0:raise ValueError("No pad node")
            # Vertical ties are ideal electrical shorts, not conductances of 1e-8.
            edges=g.graph.tocoo()
            tie=edges.data<.1
            jump=sparse.coo_matrix((np.ones(tie.sum()),(edges.row[tie],edges.col[tie])),shape=edges.shape)
            count,index=connected_components(jump.tocsr(),directed=False)
            a,b=index[edges.row[~tie]],index[edges.col[~tie]]
            graph=sparse.coo_matrix((np.ones(len(a)),(a,b)),shape=(count,count)).tocsr()
            graph=graph+graph.T
            original=ids
            ids=index[ids]
            _,components=connected_components(graph,directed=False)
            if len(set(components[ids]))!=1:raise ValueError("Disconnected mesh")
            free=components==components[ids[0]]
            free[ids[0]]=False
            lap=sparse.csgraph.laplacian(graph).tocsr()
            factor=factorized(lap[free][:,free].tocsc())
            z=np.zeros((len(ids),len(ids)))
            for k,i in enumerate(ids):
                if i==ids[0]:continue
                rhs=np.zeros(graph.shape[0]);v=rhs.copy()
                rhs[i]=1.;rhs[ids[0]]=-1.
                v[free]=factor(rhs[free])
                if np.max(abs(lap@v-rhs))>1e-6:raise ValueError('Residual')
                z[k]=v[ids]*(17.24/35)
            del factor,graph
            geom=pm.Network(metal,net,bbox,diagonal=True)
            for k,i in enumerate(original):
                dist=dijkstra(geom.graph,directed=False,indices=i)[original]*pm.STEP/1e6
                for j in range(k+1,len(ids)):
                    r=z[k,k]+z[j,j]-z[k,j]-z[j,k]
                    if not math.isfinite(r+dist[j]):continue
                    rows[terms[k][0]+'~'+terms[j][0]]=[round(float(dist[j]),4),round(float(r),4)]
        except (RuntimeError,ValueError,IndexError,MemoryError) as exc:
            missing.append([net,str(exc)[:90]])
    return dict(mm_mohm=rows,unresolved=missing)

def compare(old,new):
    def key(x):return x['pads']
    a,b=old.get('mm_mohm',{}),new.get('mm_mohm',{})
    changed=sorted(k for k in old['poses'].keys()|new['poses'].keys()
                   if old['poses'].get(k)!=new['poses'].get(k))
    if key(old)!=key(new) or old['hard_native'] or new['hard_native']:
        return dict(moved=changed,delta='UNVERIFIED')
    for pin,group in old.get("pin_contacts",{}).items():
        if len(group)>1 and ([p["uuid"] for p in group] !=
                             [p["uuid"] for p in new.get("pin_contacts",{}).get(pin,[])]):
            return dict(moved=changed,delta="UNVERIFIED",remapped=pin)
    rows={k:[round(n-o,4) for o,n in zip(a[k],b[k])]for k in sorted(a.keys()&b.keys()) if a[k]!=b[k]}
    order=lambda i,sign:sorted([(k,*v) for k,v in rows.items() if sign*v[i]>0],
                                key=lambda v:-sign*v[i+1])[:5]
    return dict(moved=changed,removed_or_new=sorted(a.keys()^b.keys()),mm_up=order(0,1),
                mm_down=order(0,-1),mohm_up=order(1,1),mohm_down=order(1,-1),all_changes=rows)

def physical_changes(old, new, focus=(), *, parts=()):
    """Facts only. Uniform board translation is not a new arrangement."""
    def relative(poses):
        if not poses:return {}
        x,y = poses[min(poses)][:2]
        return {k:[round(a-x,4),round(b-y,4),*tail] for k,(a,b,*tail) in poses.items()}
    result=dict(base=old["version"], moved=sorted(k for k in old["poses"].keys()|new["poses"].keys()
                if old["poses"].get(k)!=new["poses"].get(k)),
                arrangement=relative(old["poses"])!=relative(new["poses"]),
                copper=old["copper"]!=new["copper"],
                outline=old["outline"]!=new["outline"], stack=old.get("layers")!=new.get("layers"))
    if focus or parts:
        refs={p.rsplit(".",1)[0] for p in focus}.union(parts)
        sets=[{r:b["poses"][r] for r in refs if r in b["poses"]} for b in (old,new)]
        contacts=[b.get("pin_contacts",{}) for b in (old,new)]
        if all(c.get(p) for c in contacts for p in focus):
            nets={x["net"] for c in contacts for p in focus for x in c[p]}
            result["affected_moved"]=sorted(refs.intersection(result["moved"]))
            if all(len(s)==len(refs) for s in sets) and len(refs)>1:
                result["affected_arrangement"]=relative(sets[0])!=relative(sets[1])
            elif len(refs)==1 and all(sets):
                # One named object can rotate or flip. A positional comparison needs a reference.
                ref=next(iter(refs))
                result["affected_arrangement"]=sets[0][ref][2:]!=sets[1][ref][2:]
            if all("copper_by_net" in b for b in (old,new)):
                result["changed_nets"]=sorted(n for n in nets if
                    old["copper_by_net"].get(n)!=new["copper_by_net"].get(n))
            result["remapped_contacts"]=sorted(p for p in focus if
                any(len(c[p])>1 for c in contacts) and
                [x["uuid"] for x in contacts[0][p]]!=[x["uuid"] for x in contacts[1][p]])
        else:result["affected"]="UNVERIFIED"
    return result

def against_reviews(current, baselines):
    """Link to the reviewed bytes, never to a conveniently adjacent save."""
    results={}
    for review,base in baselines:
        if review.get("status") not in ("ADVISORY","NO_FINDINGS"):
            continue
        if not review.get("key") or not base.get("hash") or review.get("hash")!=base["hash"]:
            continue
        item=dict(review_key=review["key"],review_version=review.get("version"),
                  base_hash=base["hash"],current_hash=current.get("hash"),
                  same_file=base["hash"]==current.get("hash"),benefit="UNVERIFIED")
        if all("poses" in r and "copper" in r and "outline" in r for r in (base,current)):
            item.update(physical_changes(base,current))
            item["issues"]={}
            for f in review.get("findings",()):
                if isinstance(f,dict) and f.get("id") and f.get("pins"):
                    local=physical_changes(base,current,f["pins"])
                    item["issues"][f["id"]]={k:v for k,v in local.items() if k not in item}
            item["native_before_after"]=[[r.get("errors"),r.get("open"),r.get("parity"),
                                          r.get("warnings")] for r in (base,current)]
        else:
            item["changes"]="UNVERIFIED"
        results[review["key"]]=item
    return results

def analyze(folder, *, evidence=False, layout_only=False):
    from . import rulebook
    b=rulebook.collect(Path(folder)/'input.kicad_pcb')
    if evidence:
        from .review_native_peer import geometry
        geometry(Path(folder), b)
    native=b['native']
    errs=[row for row in native['violations'] if row.get('severity')=='error']
    problems=errs+native['unconnected_items']+native['schematic_parity']
    profile={'layers':len(b['layers']),'bindings':[
        dict(id=i,basis='project engineering checks',**({} if n is None else dict(limit=n)))
        for i,n in [('DFM-001',.2),('GEO-013',.2),('GEO-012',.5),('PAD-007',.2),('PAD-001',None)]]}
    try:
        rules=rulebook.evaluate(b,profile,domain=Path(folder))
        diag=[dict(rule=x['id'],qty=len(x['evidence']),hits=[dict(net=e.get('net'),
              xy_mm=[round(i/1e6,4) for i in (e.get('xy_nm') or [])],deg=e.get('angle_deg'))
              for e in x['evidence'][:6]]) for x in rules['checks'] if x['status']=='FAIL']
    except Exception as exc:diag=[dict(rule='UNVERIFIED',reason=type(exc).__name__)]
    pos=lambda x:[round(v/1e6,4)for v in x['at']]
    pads=sorted([p['ref']+'.'+p['pin'],p['net']]for p in b['pads'] if p['pin'])
    result=dict(hash=b['original'],parity_checked=b['parity'],layers=b['layers'],
        hard_native=len(problems) if b['parity'] else -1,errors=len(errs),open=len(native['unconnected_items']),
        parity=len(native['schematic_parity']),warnings=len(native['violations'])-len(errs),
        native_examples=[(row.get('type'),row.get('description','')[:125]) for row in problems[:6]],
        project=diag,poses={x['ref']:[*pos(x),x['angle'],x['layer']]for x in b['parts']},
        pads=pads,contacts=[(p['ref']+'.'+p['pin'],p['net'],pos(p)) for p in b['pads']],
        planes=[(x['layer'],x['net']) for x in b['planes']],tracks=len(b['tracks']),vias=len(b['vias']))
    by_net=collections.defaultdict(list)
    for t in b['tracks']:by_net[t['net']].append(t)
    result['tracks_by_net']={n:dict(mm=round(sum(t['length']for t in ts)/1e6,3),
        min_width=min(t['width']for t in ts)/1e6)for n,ts in by_net.items()}
    if evidence:
        from .project import digest,canonical
        if layout_only:
            from .review_native_layout import evidence as layout_evidence
            result["layout"]=layout_evidence(b, Path(folder)/"input.kicad_pcb")
        from .review_native_engineering import contact_index
        links=[]
        refs=set(result["poses"])
        for problem in native["unconnected_items"]:
            text=" / ".join(i.get("description","") for i in problem.get("items",[]))
            links.append(dict(detail=text[:360],refs=sorted(set(re.findall(r"\b[\w]+\b",text)) & refs)))
        result["open_links"]=links
        result["open_nets"]=sorted({name for l in links for name in re.findall(r"\[([^\]]+)\]",l["detail"])})
        result["pin_contacts"]=contact_index(b["pads"])
        from .review_native_tools import fabrication,attempt
        result["access"]=attempt(fabrication,b)
        result["simple_nets"]=[]
        excluded={v["net"] for v in b["vias"]+b["planes"]}
        for net,ts in by_net.items():
            if not net or net in excluded or len({t["layer"] for t in ts})!=1:continue
            counter=collections.Counter(tuple(t[k]) for t in ts for k in ("a","b"))
            ends=[tuple(p["at"]) for p in b["pads"] if p["net"]==net]
            if len(ends)!=2 or sorted(k for k,v in counter.items() if v==1)!=sorted(ends) or max(counter.values())>2:continue
            neighbors=collections.defaultdict(set)
            for t in ts:
                a,d=tuple(t["a"]),tuple(t["b"])
                neighbors[a].add(d)
                neighbors[d].add(a)
            seen,stack=set(),[ends[0]]
            while stack:
                point=stack.pop()
                if point not in seen:
                    seen.add(point)
                    stack.extend(neighbors[point]-seen)
            if len(seen)==len(counter):result["simple_nets"].append(net)
        copper=collections.defaultdict(list)
        for group in ("tracks","vias","planes"):
            for row in b[group]:
                copper[row["net"]].append(canonical([group,{k:v for k,v in row.items() if k not in ("locked","id")}]))
        result["copper_by_net"]={net:digest(sorted(entries)) for net,entries in copper.items()}
        result["copper"]=digest(result["copper_by_net"])
        result["outline"]=digest(b["outline"])
        result["border"]=b["outline"]
    if not result['hard_native'] or (evidence and result["tracks"]):
        result["diagnostic_only"]=bool(result["hard_native"])
        try:result.update(measure(b,contacts=result.get("pin_contacts")) if evidence else measure(b))
        except Exception as exc:result['unresolved']=[type(exc).__name__]
    return result

def digest_text(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False)

def compact(report):
    core={k:v for k,v in report.items()if k not in ('mm_mohm','poses','pads','contacts','diff')}
    if 'diff'in report:core['diff']={k:v for k,v in report['diff'].items() if k!='all_changes'}
    return core

def client():
    """Runs in the designer's own sandbox. Reads published evidence, never edits KiCad."""
    import sys,time,hashlib
    shared=Path(__file__).resolve().parent
    boards=sorted(p for p in Path.cwd().glob('*.kicad_pcb') if p.is_file() and not p.is_symlink())
    print((shared/'notice.txt').read_text(),flush=True)
    print('已留存，按需自行复制回工作区', [p.name for p in sorted(shared.glob('V*.kicad_pcb'))])
    if (shared/'blind.json').is_file():print('独立复审，只针对注明的版本', (shared/'blind.json').read_text())
    if not boards:return
    args=sys.argv[1:]
    ask=args[:1] in (["--review"],["--again"]) and (shared/"project").is_file()
    flag=args.pop(0) if ask else None
    if args:
        board=Path.cwd()/args[0]
        if board not in boards:print('可复核的文件', [p.name for p in boards]);return
    elif len(boards)==1:board=boards[0]
    elif Path.cwd()/'input.kicad_pcb' in boards:
        board=Path.cwd()/'input.kicad_pcb'
        print('默认复核 input.kicad_pcb。可在命令末尾指定其他工作稿', [p.name for p in boards])
    else:print('请在命令末尾指定要复核的工作稿', [p.name for p in boards]);return
    print('当前读回',board.name)
    h=hashlib.sha256(board.read_bytes()).hexdigest()
    for _ in range(110):
        path=shared/(h+'.json')
        if path.exists():
            if h!=hashlib.sha256(board.read_bytes()).hexdigest():print('STALE');return
            row=json.loads(path.read_text())
            if (shared/"project").is_file():
                version=row["version"]
                print("整板与分层数据",shared/(version+"-geometry.jsonl"))
                print("逐脚用途待核，查实物焊盘与可能的供回两段",shared/(version+"-electrical.json"))
                print(digest_text({k:row[k] for k in ("version","hash","layers","physical","vs_draft",
                      "layout_history","pin_gaps","hard_native","warnings","open","parity","unresolved","error") if k in row}))
                if row.get("layout_history",{}).get("reconsider"):
                    print("同一相对布局已尝试不同铜线。即使数字改善，哪项与实际用途有关的摆位假设仍没被检验？有必要才试不同布局。")
                comparisons=against_reviews(row,(
                    (json.loads(p.read_text()),json.loads(p.with_suffix(".json").read_text()))
                    for p in sorted(shared.glob("*.peer")) if p.with_suffix(".json").is_file()))
                if comparisons:
                    print("与复审原稿对照，前后各列为错误、未连、原图差异、警告。变动不能证明采纳或获益。",
                          digest_text(list(comparisons.values())))
                    unchanged=[key for item in comparisons.values() if not item["same_file"]
                               for key,d in item.get("issues",{}).items()
                               if d.get("affected_arrangement") is False or d.get("affected_moved")==[]]
                    if unchanged:
                        print("这些疑点涉及的器件关系或位置仍未改变。核实修线能否解决根因，或说明保留的理由。",unchanged)
            else:print(digest_text(compact(row)))
            if row.get('mm_mohm') and not (shared/"project").is_file():
                print('同网两端点，数值为 [投影 mm, 估算铜阻 mΩ]。#为独立触点。')
                print(digest_text(dict(list(row['mm_mohm'].items())[:125])))
            print('完整读回和变化',path)
            if (shared/"project").is_file():
                enabled=(shared/"project").read_text()!="off"
                if not enabled:
                    if ask:print("本项目已关闭独立复审")
                report=shared/(h+".peer")
                if ask and enabled:
                    import uuid
                    token=uuid.uuid4().hex
                    request=Path.cwd()/(".ask-"+token)
                    request.write_text(json.dumps([h,flag=="--again"]))
                    report=shared/token
                    for _ in range(840):
                        if report.is_file():break
                        time.sleep(.25)
                if enabled and report.is_file():
                    peer=json.loads(report.read_text())
                    if peer["hash"]!=h or hashlib.sha256(board.read_bytes()).hexdigest()!=h:
                        print("STALE 已换稿，原复审不适用于现板。");return
                    print("只读复审，意见待核",digest_text(peer))
                    if peer.get("possible_overlap"):
                        print("仅有引脚重合，核对工况与机理。重复问题无新证据时无需再次返工。")
                    if peer.get("status")=="UNVERIFIED":
                        print("未取得有效复审。排除原因后可显式 --again。")
                elif ask and enabled:print("UNVERIFIED 未获得复审回执")
                elif enabled:print("此稿暂未取得独立意见。实质变化后可用 --review。")
                def get_version(v):
                    return tuple(json.loads((shared/(v+"-"+name+".json")).read_text())
                                 for name in ("measured","electrical"))
                note=Path.cwd()/"design.md"
                if note.is_file() and not note.is_symlink() and note.stat().st_size<=65536 and not row.get("error"):
                    reviews=[json.loads(p.read_text()) for ext in ("*.peer","*.earlier") for p in shared.glob(ext)]
                    records=cases(note.read_text(errors="replace"),row,get_version(version)[1],get_version,reviews)
                    if records:
                        if hashlib.sha256(board.read_bytes()).hexdigest()!=h:
                            print("STALE 已换稿");return
                        print("自定工况对照。每段为各触点 [投影 mm, 估算 mΩ]，空值是缺证。",digest_text(records))
            return
        time.sleep(.25)
    print('UNVERIFIED 暂无当前板复核，不代表通过。')

if __name__=='__main__':client()
