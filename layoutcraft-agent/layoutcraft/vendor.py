"""Resolve evidence before planning. A orders verified intents, never supplies PDF facts."""
import time,re
from collections import Counter
from . import circuits,vendor_docs as docs
from .project import digest

TI={"TI","TEXAS INSTRUMENTS","TEXAS INSTRUMENTS INCORPORATED"}
def identify(it):
    explicit=it.get("mpn","").upper().strip()
    value=it.get("value","").upper().strip()
    mfr=it.get("manufacturer","").upper().strip()
    part=explicit or value
    if not docs.PART.fullmatch(part) or not any(c.isdigit() for c in part):return None
    if mfr and mfr not in TI:return (part,"VENDOR_MISMATCH" if part in docs.CATALOG else "UNSUPPORTED_VENDOR")
    if explicit and value in docs.CATALOG and explicit!=value:return (part,"PART_CONFLICT")
    if part in docs.CATALOG:
        if explicit and value.startswith(("TPS","TLV")) and value not in (part,docs.CATALOG[part]["family"]):
            return (part,"PART_CONFLICT")
        return (part,None)
    if mfr in TI or docs.official(it.get("datasheet","")) or re.match(r"(TPS|TLV|TMS|MSP|TCA|BQ|DRV|INA|LM)\d",part):
        return (part,None)
    return (part,"UNKNOWN_VENDOR") if explicit else None

def validate_part(it,doc,root=None,record=None):
    pins=doc["pins"]
    if it["fp"]!=doc["footprint"]:
        from .land import evidence
        proof=evidence(it,doc,root)
        if not proof:return "PACKAGE_MISMATCH"
        if record is not None:record["land_check"]=proof
    if Counter(q["pin"] for q in it["pads"])!=Counter(pins.keys()):return "PAD_MISMATCH"
    # Check actual pad numbering/order and 0.95 mm pitch even for overridden KiCad libraries.
    offsets={q["pin"]:(q["x"],q["y"]) for q in it["pads"]}
    for i in range(1,len(pins)+1):
        x,y=offsets[str(i)]
        row=i-2 if i<=3 else (9-2*i if len(pins)==5 else 5-i)
        if x*(-1 if i<=3 else 1)<=0 or y!=row*950000:return "PAD_MISMATCH"
    if set(it["pins"])!=set(pins):return "PIN_INCOMPLETE"
    for k,func in pins.items():
        if circuits.function(it,k)!=func:return "PIN_MISMATCH"
    return None

def _unique_pair(d,net,gnd,library):
    pairs=[]
    for r,k in d["nets"][net]:
        it=d["items"][r]
        if not it["fp"].startswith(library+"_") or len(it["pins"])!=2:continue
        other=next(j for j in it["pins"] if j!=k)
        if it["pins"][other]==gnd:pairs.append((r+"."+k,r+"."+other))
    if len(pairs)!=1:raise ValueError("旁路、反馈或自举器件缺失或职责不唯一")
    return pairs[0]

def derive(d,bundle,r,doc):
    it=d["items"][r]
    def pad(k):return r+"."+k
    def net(p):
        ref,k=p.rsplit(".",1)
        obj=d["items"][ref]
        if sum(v["pin"]==k for v in obj["pads"])!=1:raise ValueError("焊盘无法唯一定位")
        return obj["pins"][k]
    def pin(name):return pad(next(k for k,v in doc["pins"].items() if v==name))
    def supply(name):
        p=pin(name)
        if any(s!=r and circuits.function(d["items"][s],j) in {"VIN","IN","VDD","PVIN","VCC","OUT","VOUT"}
               for s,j in d["nets"][net(p)] if s.startswith("U")):raise ValueError("共享电源网，需明确本地电容归属")
        return p
    def fact(a,b,w):
        if net(a)!=net(b) or a==b:raise ValueError("引脚连接不符")
        return dict(pads=[a,b],weight=w,net=net(a))
    fig=doc["figure"]
    sides=[]
    def side(role,p):
        sides.append(dict(axis=list(map(pad,fig["axis"])),pad=p,side=fig["sides"][role],role=role,
                          source=doc["revision"]+" Fig "+fig["number"]))
    g=pin("GND")
    ng=net(g)
    if doc["package"]=="DBV":
        a,b=supply("IN"),supply("OUT")
        if len({net(a),net(b),ng})!=3 or len(d["nets"][net(pin("NC"))])>1:raise ValueError("输入、输出、地或 NC 连接需复核")
        ci,gi=_unique_pair(d,net(a),ng,"Capacitor")
        co,go=_unique_pair(d,net(b),ng,"Capacitor")
        side("cin",ci)
        side("cout",co)
        row=dict(kind="ldo",owner=r,title="线性稳压器输入与输出旁路",links=[fact(a,ci,6),fact(b,co,6),fact(g,gi,3),fact(g,go,3)],
                 first=[net(a),net(b)],quiet=[],noisy=[],prefer_same_layer=[net(a),net(b)],related_rules=[],
                 review="复核有效电容、使能电平、压差、功耗与铜面散热。")
    else:
        base=next((q for q in bundle["intents"] if q["owner"]==r and q["kind"]=="buck"),None)
        if not base:raise ValueError("降压拓扑未唯一确定")
        a,sw,fb,boot=supply("VIN"),pin("SW"),pin("FB"),pin("BOOT")
        ci,gi=_unique_pair(d,net(a),ng,"Capacitor")
        bp,bn=_unique_pair(d,net(boot),net(sw),"Capacitor")
        tail,co=base["links"][3]["pads"]
        ind=base["links"][2]["pads"][1]
        if len({net(a),net(sw),net(fb),net(boot),ng,net(tail)})!=6:raise ValueError("关键网络发生合并")
        hi,sense=_unique_pair(d,net(fb),net(tail),"Resistor")
        lo,ret=_unique_pair(d,net(fb),ng,"Resistor")
        side("cin",ci)
        side("inductor",ind)
        for p in (hi,lo):side("divider",p)
        # Preserve topology links for reporting. Drive the first pair on each non-plane critical net.
        row=dict(base,links=[fact(a,ci,7),fact(g,gi,6),fact(sw,ind,7),fact(tail,co,4),
             fact(boot,bp,6),fact(sw,bn,4),fact(fb,hi,5),fact(fb,lo,5),fact(g,ret,1)],
             first=list(map(net,(sw,boot,a,fb,tail))),prefer_same_layer=list(map(net,(sw,boot,fb))),
             review="核算功率铜宽、温升与过孔，人工核对芯片下方电流、VOUT 单独取样和反馈地 Kelvin 路径。")
    evidence={p:net(p) for link in row["links"] for p in link["pads"]}
    funcs={p:circuits.function(d["items"][p.rsplit(".",1)[0]],p.rsplit(".",1)[1]) for p in evidence}
    source=dict(mpn=doc["mpn"],revision=doc["revision"],figure=fig["number"],document_hash=digest(doc))
    row["manual_focus"]={"input":net(a)}
    if doc["package"]=="DBV":row["manual_focus"]["output"]=net(b)
    else:row["manual_focus"].update(switch=net(sw),feedback=net(fb))
    row.update(id="ti-"+digest([r,source,evidence])[:12],confidence="datasheet-backed",source=source,
        functions=funcs,evidence=evidence,sides=sides,basis=doc["revision"]+" §"+doc["section"]+" · 图 "+fig["number"]+
        "　"+"".join(doc["guidance"])+" "+doc.get("guide",{}).get("guidance",""))
    return row

BLOCK={"PART_CONFLICT","PACKAGE_MISMATCH","PAD_MISMATCH","PIN_MISMATCH","VENDOR_MISMATCH","CACHE_INVALID"}
def resolve(d,a,mode,deadline):
    result=dict(mode=mode,parts=[],documents={},blocked=[])
    if mode=="off":return result
    bundle=a["circuits"]
    resolved={}
    deadline=min(deadline,time.monotonic()+36)
    for r,it in sorted(d["items"].items()):
        if not r.startswith("U") and not it.get("mpn"):continue
        ident=identify(it)
        if not ident:continue
        m,status=ident
        record=dict(ref=r,mpn=m)
        result["parts"].append(record)
        if not status:
            if m not in resolved:
                resolved[m]=docs.research(m,mode,it.get("datasheet",""),deadline) if len(resolved)<12 else dict(status="LOOKUP_LIMIT")
            found=resolved[m]
            result["documents"][m]=found
            status=found["status"]
            if status=="REVIEWED":
                doc=found["document"]
                status=validate_part(it,doc,d.get("libroot"),record)
                if not status:
                    try:row=derive(d,bundle,r,doc)
                    except ValueError as exc:status="TOPOLOGY_AMBIGUOUS";record["reason"]=str(exc)
                    else:
                        status="BOUND"
                        record["intent"]=row["id"]
                        bundle["intents"]=[q for q in bundle["intents"] if (q["owner"],q["kind"])!=(r,row["kind"])]
                        bundle["intents"].insert(0,row)
                        if row["kind"]=="ldo":
                            a["power_paths"].append(dict(device=r,input=row["first"][0],output=row["first"][1],
                                pads=[r+".1",r+".5"],basis=m,certainty="datasheet-backed"))
                            a["open_items"]=[x for x in a["open_items"] if not x.startswith("未识别出具有明确")]
                        for warning in doc["conflicts"]:
                            a["open_items"].append(r+" · "+warning["signal"]+" "+warning["resolution"])
        record["status"]=status
        if status!="BOUND":
            a["open_items"].append(r+" · "+m+" · "+status+"，未采用器件专用策略。"+record.get("reason",""))
        if status in BLOCK:result["blocked"].append(r+" "+status)
    return result
