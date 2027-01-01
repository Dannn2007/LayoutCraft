"""Prospective, model-authored functional relationships and independent copper probes."""
from collections import defaultdict
import math
import re
from . import review_terminals as terminals, review_current as current, review_explore as explore, review_tradeoffs as trade

from .project import MM, digest, sha, save
from . import review_impact as impact
from .review_session import geometry, load
from . import review_intent as intent, power_metrics, rulebook


TOOLS = ("blind_review",)
PROMPT = """先研究器件，design_brief 一次性提交机电意图、资料、少量关键 checks、覆盖所有器件的 modules 及优先保护的 relations。按功能选择真实引脚对，包含供电与回流。可指定假设电流 current_ma 和同网敏感点 sense（双端），测压降及耦合。控制脚不能替代负载回流。多焊盘按最不利触点检查。
place 自动继承意图，READY 自动评估，forecast 可选。用真实布线核验，评估不同方案的得失，必要时从旧作业重排或撤销。NO_CHANGE 复用原作业。按 assess 复核铜路和风险，重点关注原目标和退化。直流方格模型非实测。
选定严格 PASS 后 blind_review(job) 独立复审（42 秒，失败可重试一次）。只对 required 中每个键提交 review.responses={键:{action:"accept"|"unverified"|"revise"|"restore",reason:"事实与取舍"}}。机器证据自动保留，原目标未达或缺证只能作为候选交付。最后 deliver。"""
EXPLORATION = """先用少量关键关系、实读资料和 3–6 个可测目标完成首版，尽早实布。按负载选出供电、输出、回流两端，敏感参考点要选受该负载影响的两个不同基准点。不要给每条普通信号填电流。
首个 PASS 自动保留。立即读 route 返回的 exploration，找出电流集中区、绕行、受干扰端和涉及模块。时间足够时主动用 rearrange 同批提出至少两种不同的模块相对布局，选择其中最有价值的去 route 实测。可改接口与功率级相对位置、改变模块顺序或相对朝向、联动回流与敏感器件。整板刚性变换、调线宽或小平移不算另一种布局。若受阻，利用碰撞信息重新组织方案。具体选择由你判断。
每轮对照保留版，兼顾瞬态、直流和敏感端，不以面积换电气性能。用 anchor(action="keep",job=...,reason=...) 保存更好的 PASS，失败或退化用 anchor(action="restore",reason=...) 回到保留版，必要时指定更早的 PASS。预算不足跳过探索，给完整复审和交卷留足时间。请只在选定后做独立复审。"""

def design_prompt():
    from .review_preflight import GUIDANCE
    scope=PROMPT.replace("一次性提交","提交草案，包含").replace("少量关键 checks","按风险覆盖的 checks")
    return GUIDANCE+"\n"+scope+"\n"+EXPLORATION.split("\n",1)[1].replace("请只在选定后做独立复审","请只在选定后做成板独立复审")


def _ident(x):
    if not isinstance(x, str) or not re.fullmatch(r"[\w.-]{1,48}", x):
        raise ValueError("Expected a short, unique id (letters, digits, dot, dash, underscore)")
    return x


def _texts(row, names):
    for name in names:
        intent.nonempty(row.get(name))


def graph(source, modules, relations, citations, *, budgets=False):
    """Resolve endpoints against the schematic. Never assign priority by designator."""
    if not isinstance(modules, list) or not modules or not isinstance(relations, list) or not relations:
        raise ValueError("Declare modules and causal relations before placement")
    owners = defaultdict(set)
    names = set()
    for m in modules:
        if not isinstance(m, dict) or set(m) != {"id","function","refs"}:
            raise ValueError("Modules need id, function and refs")
        mid = _ident(m["id"])
        refs = m["refs"]
        if mid in names or not isinstance(refs,list) or not refs or len(set(refs))!=len(refs):
            raise ValueError("Duplicate module or missing/duplicate members")
        names.add(mid)
        intent.nonempty(m["function"])
        for ref in refs:
            owners[ref].add(mid)
    mismatch = set(owners) ^ set(source["items"])
    if mismatch:
        raise ValueError("Missing or unknown parts: "+str(sorted(mismatch)))
    declared = {}
    optional={"current_ma","sense"} | ({"dc_budget","impact"} if budgets else set())
    for row in relations:
        if not isinstance(row,dict) or set(row)-optional!={"id","priority","role","failure","verify","basis","links"}:
            raise ValueError("Relation needs id,priority,role,failure,verify,basis,links")
        key = _ident(row["id"])
        if key in declared or row["priority"] not in ("P0","P1","P2","unknown"):
            raise ValueError("Bad relation priority or duplicate id")
        _texts(row, ("role","failure","verify","basis"))
        links = row["links"]
        if not isinstance(links,list) or not links:
            raise ValueError("Specify at least one pair of physical terminals")
        nets, refs, seen = set(), set(), set()
        for pair in links:
            if not isinstance(pair,list) or len(pair)!=2 or pair[0]==pair[1]:
                raise ValueError("Use [from_ref.pin,to_ref.pin] on the same net")
            a,b = (intent.pin(source,k) for k in pair)
            if not a or a!=b or tuple(sorted(pair)) in seen:
                raise ValueError("Ambiguous, repeated or unrelated terminal pair")
            seen.add(tuple(sorted(pair)))
            nets.add(a)
            refs.update(k.rsplit(".",1)[0] for k in pair)
        terminals.check_links(source,links)
        basis = row["basis"]
        if basis not in ("schematic","assumption") and not any(
                c["ref"] in refs and c["read_id"]==basis for c in citations):
            raise ValueError("Cite a read_id for an endpoint part, schematic or assumption")
        declared[key] = dict(row, nets=sorted(nets), modules=sorted(set.union(*(owners[r] for r in refs))))
        current.validate(source,declared[key])
        if budgets:
            trade.validate(declared[key])
            impact.validate(declared[key])
    if not any(r["priority"]=="P0" for r in declared.values()):
        raise ValueError("Identify the primary functional relationship")
    bridges = {}
    for net,pins in source["nets"].items():
        groups = sorted({m for ref,_ in pins for m in owners[ref]})
        if len(groups)>1:
            bridges[net] = groups
    return dict(modules=modules, relations=declared, cross_module=bridges,
                order=sorted(declared,key=lambda k:({"P0":0,"unknown":1,"P1":2,"P2":3}[declared[k]["priority"]],k)))


def forecast(w, kind, parent, plan):
    brief = intent.frozen(w)
    contract = brief["circuit"]
    if current.enabled(w) and plan is None:
        return None
    if kind=="place" and not parent and not any(w.jobs.glob("*/seal.json")) and plan is None:
        return None
    electrical=isinstance(plan,dict) and "electrical" in plan
    if electrical:
        from . import review_causal
        review_causal.validate(w,brief,plan["electrical"])
        plan={"expect":{},**plan}
    if not isinstance(plan,dict) or set(plan)-{"electrical"}!={"goal","side_effect","rollback","expect"}:
        raise ValueError("Before a change give forecast={goal,side_effect,rollback,expect:{relation_id:direction}}")
    _texts(plan, ("goal","side_effect","rollback"))
    predictions = plan["expect"]
    if not isinstance(predictions,dict) or (not predictions and not electrical):
        raise ValueError("Predict one or more registered relations")
    allowed=set(contract["relations"])
    if parent and any(str(k).startswith("@") for k in predictions):
        _,_,d,_=w.state(parent)
        allowed.update("@"+key for key in opportunities(d))
        if trade.enabled(w):
            for key,links in impact.screen(w.source,contract).items():
                allowed.discard("@probe-"+digest(links)[:12])
                allowed.add(key)
    if set(predictions)-allowed:
        raise ValueError("Use registered relations or a real @probe from this parent")
    if any(value not in ("down","up","flat","unknown") for value in predictions.values()):
        raise ValueError("Use down, up, flat or unknown for total length")
    return plan


def opportunities(d,physical=True):
    """Test even unclaimed possible bypass pairs, never equate topology with purpose."""
    rows = {}
    if physical:
        for links in terminals.associations(d):
            rows["probe-"+digest(links)[:12]]=links
    for loop in d.get("power",{}).get("loops",[]):
        for ref,feed,ret in loop["capacitors"]:
            for pin in loop["returns"]:
                if physical and loop["device"] in d.get("items",{}):
                    it=d["items"][loop["device"]]
                    if pin not in terminals.returns(it,loop["pin"]):
                        continue
                links = [[loop["device"]+"."+loop["pin"], ref+"."+feed],
                         [loop["device"]+"."+pin, ref+"."+ret]]
                rows["probe-"+digest(links)[:12]] = links
    return rows


def _total(vals):
    return None if None in vals else round(sum(vals),5)


def copper(w, f, r, d, links, per_contact=None, electrical=None, senses=None, focus=()):
    """Fill and read with KiCad. Paths include pours and through-hole connections."""
    result = {k:None for k in links}
    if not r.get("variant"):
        return result, {}
    file = f/r["variant"]/w.sch.with_suffix(".kicad_pcb").name
    if sha(file)!=r["board_sha256"]:
        raise ValueError("Changed PCB")
    board = rulebook.collect(file)
    if board["original"]!=r["board_sha256"]:
        raise ValueError("Wrong readback")
    alias={v:k for k,v in d["net_aliases"].items()}
    objects=defaultdict(list)
    # Track actual copper changes even on a constant-length route. Exclude UUIDs.
    for kind in ("pads","vias","tracks","planes"):
        for x in board[kind]:
            name=alias.get(x["net"],x["net"])
            objects[name].append(digest([kind,{k:v for k,v in x.items() if k not in {"id","locked"}}]))
    fingerprints={n:digest(sorted(v)) for n,v in objects.items()}
    metal = power_metrics.Metal(board,d["net_aliases"])
    batches = defaultdict(lambda: defaultdict(list))
    for a,b in links:
        try:
            net=intent.pin(d,a)
            if net==intent.pin(d,b):
                batches[net][a].append(b)
        except ValueError:
            # A schematic pin with no physical pad is not measurable.
            continue
    for net,starts in batches.items():
        try:
            bounds = [metal.image(net,z)[0].bounds for z in metal.faces
                      if not metal.image(net,z)[0].is_empty]
            if not bounds:
                continue
            box = tuple(int(fn(v)) for fn,v in zip((min,min,max,max),zip(*bounds)))
            if electrical is not None:
                try:
                    electrical.update(current.measure(metal,d,net,box,[(a,b) for a,ends in starts.items() for b in ends],senses or {},focus))
                except (ValueError,RuntimeError,IndexError,ArithmeticError):
                    pass  # no solution is explicitly marked unverified in annotate()
            mesh = power_metrics.Network(metal,net,box)
            from scipy.sparse.csgraph import dijkstra
            def nodes(name):
                ref,k=name.rsplit(".",1)
                pads=metal.pins[ref,k]
                if len(pads)!=len(terminals.contacts(d["items"][ref],k)):
                    return []
                out=[]
                for pad in sorted(pads,key=lambda t:tuple(t["at"])):
                    if pad["net"]!=d["net_aliases"].get(net,net):
                        return []
                    j=next((mesh.point(z,pad["at"]) for z in metal.faces if z in pad["shapes"]
                            and mesh.point(z,pad["at"])>=0),-1)
                    if j<0:
                        return []
                    out.append(j)
                return out
            for a,ends in starts.items():
                origins=nodes(a)
                if not origins or len(origins)>32:
                    continue
                samples={b:[] for b in ends}
                for i in origins:
                    dist=dijkstra(mesh.graph,directed=False,indices=i)*power_metrics.STEP/MM
                    for b in ends:
                        samples[b].extend(round(float(dist[j]),5) for j in nodes(b))
                for b,values in samples.items():
                    if values and all(map(math.isfinite,values)):
                        result[a,b]=min(values)
                        if per_contact is not None:
                            per_contact[a,b]=values
        except (ValueError, IndexError):
            # Unsupported mesh or pad: no result is stronger than a false zero.
            continue
    return result, fingerprints


def measurements(w, job, circuit, fresh=False):
    f,r,d,p = w.state(job)
    physical=w.manifest.get("phase6",{}).get("version",1)>=2
    ident = digest([physical,job,sha(f/"seal.json"),circuit,w.manifest["source_data"],power_metrics.STEP])
    if current.enabled(w):ident=digest(["flow-v3-board" if explore.enabled(w) else "sheet-v1",ident])
    if trade.enabled(w):ident=digest(["impact-v6-1",ident])
    folder = w.root/"evidence"/"relations"
    folder.mkdir(exist_ok=True)
    path = folder/(ident+".json")
    if path.exists() and not fresh:
        data = load(path)
        if not any(e["action"]=="relation_measured" and e["record"]==[ident,digest(data)]
                   for e in intent.events(w)):
            raise ValueError("Relation evidence changed")
        return data
    probes = opportunities(d,physical)
    pairs = {name:item["links"] for name,item in circuit["relations"].items()}
    # Reserve the auto namespace independently of model-chosen labels.
    pairs.update({"@"+name:links for name,links in probes.items()})
    if trade.enabled(w):
        for key,group in impact.screen(w.source,circuit).items():
            # Do not duplicate automatically detected bypass rows.
            pairs.pop("@probe-"+digest(group)[:12],None)
            pairs[key]=group
    pads = terminals.grouped(geometry.pads(d,p["poses"]))
    links = sorted({tuple(link) for group in pairs.values() for link in group})
    details={}
    senses=defaultdict(list)
    electrical={} if current.enabled(w) and r["status"]=="PASS" else None
    for info in circuit["relations"].values():
        if info.get("sense"):
            for ab in info["links"]:senses[tuple(ab)].append(info["sense"])
    focus={tuple(ab) for item in circuit["relations"].values() for ab in item["links"]} if explore.enabled(w) else set()
    values,fingerprints = copper(w,f,r,d,links,details,electrical,senses,focus)
    rows = {}
    for key,group in pairs.items():
        distances=[terminals.pad_lengths(pads,a,b) for a,b in group]
        direct=[round(min(v),5) if v else None for v in distances]
        routed = [values[a,b] for a,b in group]
        rows[key] = dict(links=group, pad_mm=_total(direct), copper_mm=_total(routed),
                         pad_legs=direct, copper_legs=routed)
        if any(len(v)>1 for v in distances):
            contacts=[details.get((a,b)) for a,b in group]
            rows[key].update(pad_contacts=distances,copper_contacts=contacts,
                             pad_worst_mm=_total([max(v) if v else None for v in distances]),
                             copper_worst_mm=_total([max(v) if v else None for v in contacts]))
    if electrical is not None:current.annotate(rows,circuit["relations"],electrical,d)
    data = dict(job=job,board=r.get("board_sha256"),status=r["status"],rows=rows,
                fingerprints=fingerprints,poses=p["poses"])
    if not fresh:
        save(path,data)
        w.event("relation_measured",[ident,digest(data)])
    return data



def baselines(w, job, routed):
    """Keep the first comparable job AND the closest comparable ancestor."""
    parent = load(w.checked(job)[0]/"request.json")["parent"]
    ancestors = []
    while parent:
        if parent >= (ancestors[-1] if ancestors else job):
            raise ValueError("Invalid lineage")
        ancestors.append(parent)
        parent = load(w.checked(parent)[0]/"request.json")["parent"]
    target = "PASS" if routed else "READY"
    # A result edited on another branch must not silently remove the origin.
    earlier = []
    for event in intent.events(w):
        if event["action"]!="sealed" or event["record"]["job"]>=job:
            continue
        j=event["record"]["job"]
        f=w.folder(j)
        seal=load(f/"seal.json")
        if digest(seal)!=event["record"]["seal"] or sha(f/"result.json")!=seal["result.json"]:
            raise ValueError("Changed baseline status")
        if load(f/"result.json")["status"]==target:
            earlier.append(j)
    earlier.sort()
    if not earlier:
        return []
    nearest = next((j for j in ancestors if j in earlier), earlier[-1])
    return list(dict.fromkeys([nearest,earlier[0]]))


def compare_rows(old,new,metric):
    result = {}
    legs = metric.replace("_mm","_legs")
    for name,now in new.items():
        prev = old.get(name)
        if not prev or prev["links"]!=now["links"]:
            continue
        a,b = prev[metric],now[metric]
        diff = round(b-a,5) if a is not None and b is not None else None
        trend = "unknown" if diff is None else "down" if diff<0 else "up" if diff>0 else "flat"
        longer = [i for i,(x,y) in enumerate(zip(prev[legs],now[legs]))
                  if x is not None and y is not None and y>x]
        worst=metric.replace("_mm","_worst_mm")
        if worst in now and worst in prev and None not in (prev[worst],now[worst]) and now[worst]>prev[worst]:
            longer.append("worst_contact")
        if diff!=0 or longer:
            result[name] = dict(before=a, after=b, delta=diff, trend=trend, longer_legs=longer)
    return result


def assess(w,job,brief,checks,*,fresh=False):
    circuit = brief["circuit"]
    f,r,d,p = w.state(job)
    request = load(f/"request.json")
    routed = request["kind"]!="place"
    metric = "copper_mm" if routed else "pad_mm"
    now = measurements(w,job,circuit,fresh)
    rel = circuit["relations"]
    flags = {}
    for k,info in rel.items():
        if info["basis"]=="assumption" or info["priority"]=="unknown":
            flags["basis:"+k] = "ASSUMPTION"
    for m in circuit["modules"]:
        if m["function"].strip().lower()=="unknown":
            flags["module:"+m["id"]] = "UNKNOWN"
    for c in checks:
        if c["outcome"]=="MISSED" or (routed and c["outcome"]=="UNKNOWN"):
            flags["goal:"+c["id"]] = c["outcome"]
    observed = set()
    for name,row in now["rows"].items():
        if row[metric] is None:
            flags["missing:"+name]="UNKNOWN"
        if not name.startswith("@"):
            observed.update(tuple(sorted(pair)) for pair in row["links"])
    for name,row in now["rows"].items():
        if name.startswith("@") and not all(tuple(sorted(pair)) in observed for pair in row["links"]):
            flags["coverage:"+name]="POSSIBLE_UNDECLARED_LOOP"
    deltas = {}
    sheet = {}
    affected_by_job = {}
    bases = baselines(w,job,routed)
    first_rows = {}
    for j in bases:
        prev = measurements(w,j,circuit)
        if j==bases[0]:
            first_rows=prev["rows"]
        moved=sorted(k for k,x in now["poses"].items() if prev["poses"].get(k)!=x)
        a,b=prev["fingerprints"],now["fingerprints"]
        changed=sorted(k for k in a.keys()|b.keys() if a.get(k)!=b.get(k))
        touched=[k for k in circuit["order"] if set(changed).intersection(rel[k]["nets"])
                 or any(pin.rsplit(".",1)[0] in moved for pair in rel[k]["links"] for pin in pair)]
        affected_by_job[str(j)]=dict(moved=moved,copper_changed=changed,relations=touched)
        for k in touched:
            if rel[k]["priority"]=="P0":
                flags["priority:"+k]="RECHECK_FUNCTION"
        delta = compare_rows(prev["rows"],now["rows"],metric)
        deltas[str(j)] = delta
        if current.enabled(w) and routed:
            sheet[str(j)] = current.changes(prev["rows"],now["rows"])
            if any(x["trend"]!="down" for x in sheet[str(j)]):
                flags["electrical:"+str(j)]="REVIEW_IR"
        for k,change in delta.items():
            if (change["trend"]=="up" or change["longer_legs"]) and rel.get(k,{}).get("priority")!="P2":
                flags[f"growth:{j}:{k}"]="REVIEW_GEOMETRY"
        for k in prev["rows"].keys()-now["rows"].keys():
            flags[f"lost:{j}:{k}"]="UNKNOWN"
    predictions = {}
    plan = request.get("forecast")
    for key,expected in (plan or {}).get("expect",{}).items():
        actual = "unknown"
        if bases and key in now["rows"] and key in first_rows and now["rows"][key]["links"]==first_rows[key]["links"]:
            actual = deltas[str(bases[0])].get(key,{}).get("trend","flat")
        state = "UNKNOWN" if "unknown" in (actual,expected) else "MATCH" if actual==expected else "MISS"
        predictions[key] = dict(expected=expected,actual=actual,outcome=state)
        if state=="MISS":
            flags["prediction:"+key]="MISSED"
    affected = set(k for changes in deltas.values() for k in changes)
    affected.update(k for k,v in now["rows"].items() if v[metric] is None)
    affected.update(k for item in affected_by_job.values() for k in item["relations"])
    by_module = defaultdict(set)
    for m in circuit["modules"]:
        members=set(m["refs"])
        for k in affected:
            if any(pin.rsplit(".",1)[0] in members for pair in now["rows"][k]["links"] for pin in pair):
                by_module[m["id"]].add(k)
    follow_up={k:{t:rel[k][t] for t in ("role","failure","verify","modules")} for k in circuit["order"]
               if k in affected and rel[k]["priority"]!="P2"}
    extra={}
    if trade.enabled(w) and now["status"]=="PASS" and not r.get("trial") and not r.get("duplicate_of"):
        paths=trade.paths(circuit,now["rows"],brief["checks"])
        extra.update(dc_paths=paths,balanced_dc={k:trade.balanced(v,rel) for k,v in sheet.items()})
        for item in trade.exceptions(paths):
            flags["budget:"+item["relation"]+":"+item["metric"]]=item["status"]
    if trade.enabled(w):
        groups=impact.catalogue(w.source,circuit)
        queue=impact.priorities(groups,now["rows"],brief["checks"],extra.get("dc_paths",{}),
                                "dc_paths" in extra)
        extra["impact"]=queue
        if now["status"] in ("READY","PASS"):
            extra["challenge"]=impact.challenge(d,p,queue,brief["checks"])
        if "dc_paths" in extra:
            flags["impact:purpose"]="REVIEW_USE_AND_ALTERNATIVES"
            for row in queue:
                if row["reason"]=="MISSING":
                    flags["impact:"+row["relation"]]="UNKNOWN"
    return dict(**extra,**({"duplicate_of":r["duplicate_of"],"rework":"NO_CHANGE"} if r.get("duplicate_of") else {}),
                measurements={k:v for k,v in now.items() if k not in ("poses","fingerprints")},
                **(dict(sheet_delta=sheet,sheet_model="0.1 mm 4-neighbor 35um Cu DC, ideal barrels, worst contacts; mOhm=mV/A; assumed current only") if current.enabled(w) else {}),
                metric=metric,baseline_jobs=bases,deltas=deltas,
                **({"impact":affected_by_job} if "impact" not in extra else {"affected_by_job":affected_by_job}),
                review_order=([x["relation"] for x in extra["impact"]] if "impact" in extra else list(follow_up)),follow_up=follow_up,
                affected_modules={k:sorted(v) for k,v in by_module.items()},
                priorities={k:v["priority"] for k,v in rel.items()},forecast=plan,predictions=predictions,
                flags=flags,limits="0.1 mm refilled XY graph including pours, ideal barrels. "
                "Legs use minimum across contacts; worst_mm sums farthest legs. Growth is a review signal only. @ probes are candidate associations; null is unknown.")


def feedback(w,result,action):
    """Report failed and successful experiments, even if the agent never selects them."""
    if action not in ("place","move_group","rearrange","route","resume") or result.get("preview"):
        return
    brief=intent.frozen(w)
    for row in result.get("alternatives",[result]):
        job=row.get("layout" if action=="rearrange" else "job")
        if not job:
            continue
        try:
            report=assess(w,job,brief,[])
            misses=[k for k,p in report["predictions"].items() if p["outcome"]=="MISS"]
            row["side_effects"]=dict(unmet_predictions=misses,metric=report["metric"],comparison=report["baseline_jobs"],
                predicted=report["predictions"],review_first=report["review_order"][:10],
                flags=list(report["flags"])[:16],count=len(report["flags"]),
                more="Use assess for per-leg deltas and missing evidence")
            if brief.get("module_notes"):
                from .review_module import observations
                row["side_effects"]["module_review"]=observations(brief,report)
            if current.enabled(w):
                if trade.enabled(w):
                    row["side_effects"]["impact"]=impact.compact(report["impact"])
                    if report.get("challenge",{}).get("examples"):
                        row["side_effects"]["orientation_example"]=report["challenge"]["examples"][0]
                if report["metric"]=="pad_mm" and report["measurements"]["status"]=="READY" and "duplicate_of" not in report:
                    row["precheck"]=intent.assess(w,job)["checks"]
                if report["metric"]=="copper_mm":
                    if trade.enabled(w):
                        if "dc_paths" in report:
                            row["side_effects"]["dc_paths"]=trade.brief_paths(report["dc_paths"])
                    else:row["side_effects"]["dc"]=current.highlights(report["sheet_delta"])
            if explore.enabled(w):
                row["exploration"]=explore.feedback(w,job,brief,report)
            from . import review_decision
            if review_decision.enabled(w) and report["metric"]=="copper_mm":
                row["decision"]=review_decision.feedback(report.get("impact",[]),brief["checks"])
        except Exception as error:
            # A successfully created job must stay accessible on a failed readback.
            row["side_effects"]=dict(status="UNVERIFIED",error=type(error).__name__,
                                     more="Run assess before review. Do not recreate this job.")
