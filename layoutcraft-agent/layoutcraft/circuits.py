"""Evidence-backed local circuit intents. No invented electrical limits or netlist edits."""
import re
from collections import Counter
from math import dist
from .project import MM,digest

def function(it,k):
    # KiCad XML may append "_<pin number>" to a passive pin's function.
    name=it.get("functions",{}).get(k,"").upper().strip().removesuffix("_"+k)
    return re.sub(r"[^A-Z0-9+-]","",name)

def inspect(d):
    items,nets=d["items"],d["nets"]
    out=[]
    warnings=[]
    def kind(r):
        fp=items[r]["fp"].split(":")[0].lower()
        for name,letter in (("capacitor","C"),("resistor","R"),("inductor","L"),("crystal","Y"),
                            ("connector","J"),("diode","D"),("led","D")):
            if fp.startswith(name):return letter
        return re.sub(r"[0-9].*","",r.upper())
    def nodes(r):return items[r]["pins"]
    def name(r,k):return r+"."+k
    def read(q):
        r,k=q.rsplit(".",1)
        return nodes(r)[k]
    def ends(n,t):
        return sorted((r,k) for r,k in nets[n] if kind(r)==t)
    def two(n,t):
        for r,k in ends(n,t):
            if len(nodes(r))!=2:continue
            v=next(j for j in nodes(r) if j!=k)
            if nodes(r)[v]!=n:yield name(r,k),name(r,v),nodes(r)[v]
    def add(tag,owner,title,links,first,why,review,refs,quiet=(),noisy=(),single=()):
        if not links:return
        if any(read(a)!=read(b) or a==b for a,b,w in links):raise ValueError("Invalid circuit pad evidence")
        pads={x:read(x) for a,b,w in links for x in (a,b)}
        for x in pads:
            part,num=x.rsplit(".",1)
            if "pads" in items[part] and sum(p["pin"]==num for p in items[part]["pads"])!=1:
                warn(owner,"同一引脚对应多个物理焊盘或缺失，无法唯一指定焊盘 "+x)
                return
        funcs={x:function(items[x.rsplit(".",1)[0]],x.rsplit(".",1)[1]) for x in pads}
        row=dict(kind=tag,owner=owner,title=title,confidence="topology",evidence=pads,functions=funcs,
            links=[dict(pads=[a,b],net=read(a),weight=w) for a,b,w in links],
            first=list(dict.fromkeys(first)),quiet=list(quiet),noisy=list(noisy),prefer_same_layer=list(single),
            basis=why,review=review,related_rules=refs)
        row["id"]=tag+"-"+digest([owner,pads,first])[:10]
        if not any(e["id"]==row["id"] for e in out):out.append(row)
    def warn(r,msg):
        line=r+" · "+msg
        if line not in warnings:warnings.append(line)
    def ground(n):
        return n.rsplit("/",1)[-1].upper() in ("GND","PGND","VSS","AGND","DGND","0")
    # Avoid assigning the same capacitor to every supply pin on a shared rail.
    supply_users=Counter(n for r,it in items.items() if kind(r)=="U" for k,n in nodes(r).items()
                         if re.fullmatch(r"VDD[AD]?\d*|VCC[AD]?\d*|AVCC|AVDD|DVDD|VDDA|VREFP?|VREF\+",function(it,k)))
    for r,it in sorted(items.items()):
        if kind(r)!="U":continue
        def pins(pattern):
            return [(name(r,k),n) for k,n in sorted(nodes(r).items()) if re.fullmatch(pattern,function(it,k))]
        grounds=pins(r"(?:A|P|D)?GND\d*|VSS[A-D]?\d*|[AD]VSS")
        ground_nets={n for q,n in grounds}
        def bypass(n):
            return [(a,b,g) for a,b,g in two(n,"C") if g in ground_nets]
        def returns(g,preferred=""):
            candidates=[p for p,n in grounds if n==g]
            return next((p for p in candidates if preferred and function(it,p.rsplit(".",1)[1]).startswith(preferred)),candidates[0])
        if d.get("causal"):
            # Follow pin functions through the passives, without matching a part number.
            for thr,nt in pins("THRES|THRESH|THRESHOLD"):
                tri=[p for p,n in pins("TRIG|TRIGGER") if n==nt]
                chains=[(ds,nd,x,y,u,v,pw,nv) for ds,nd in pins("DISCH|DIS|DISCHARGE")
                        for x,y,z in two(nt,"R") if z==nd for u,v,w in two(nd,"R")
                        for pw,nv in pins("VCC|VDD") if w==nv and len({nt,nd,nv})==3
                        and not {nt,nd,nv}.intersection(ground_nets)]
                if len(tri)!=1 or len(bypass(nt))!=1 or len(chains)!=1:
                    warn(r,"缺少唯一的触发、阈值、放电与两级电阻链，未套用定时策略。")
                    continue
                ds,nd,x,y,u,v,pw,nv=chains[0]
                a,b,g=bypass(nt)[0]
                add("timing",r,"充放电定时网络",[(thr,a,5),(tri[0],a,4),(a,x,3),(ds,y,3),(ds,u,2),(pw,v,1)],
                    [nt,nd],"阈值与触发共用储能节点，两级电阻经放电脚通往供电。缩短定时支路以减小暴露。",
                    "对照输出边沿、控制端旁路及实际充放电波形。",[],[nt],[n for p,n in pins("OUT|Q")],single=[nt])
            gain=pins("GAIN")
            if len(gain)==2 and gain[0][1]!=gain[1][1]:
                (p,n),(s,m)=gain
                caps=[(a,b) for a,b,to in two(n,"C") if to==m]
                if len(caps)==1:
                    a,b=caps[0]
                    add("gain",r,"跨增益脚电容",[(p,a,5),(s,b,5)],[n,m],
                        "独立增益端通过同一电容连接。缩短两侧连接以减少敏感回路的空间跨度。",
                        "实测噪声和稳定性，核对增益设置、容值与极性。",[],[n,m],single=[n,m])
            for p,n in pins("BYPASS|BYP|AREF|CONT|CV"):
                if n in ground_nets or len(bypass(n))!=1:continue
                a,b,g=bypass(n)[0]
                links=[(p,a,4)]
                if sum(m==g for _,m in grounds)==1:links.append((returns(g),b,2))
                add("bias",r,"参考或控制端旁路",links,[n],
                    "控制或参考脚有唯一对地电容，缩短连线以减少耦合机会。",
                    "核对控制端用途和参考地，不能从几何推断噪声。",[],[n],single=[n])
            for p,n in pins("N?RESET.*|N?RST|NRST"):
                if n in ground_nets:continue
                pulls=[(a,b,m) for a,b,m in two(n,"R") if m!=n and m not in ground_nets
                       and m in {v for _,v in pins("VCC|VDD|AVCC")}]
                switches=[name(s,k) for s,k in ends(n,"SW") if ground_nets.intersection(nodes(s).values())]
                if len(pulls)!=1 or len(switches)!=1:continue
                links=[(p,pulls[0][0],3)]
                part,num=switches[0].rsplit(".",1)
                if "pads" not in items[part] or sum(t["pin"]==num for t in items[part]["pads"])==1:
                    links.append((p,switches[0],1))
                else:warn(switches[0],"按键同号多焊盘仅作逻辑证据，不指定唯一物理落点。")
                caps=[a for a,b,m in two(n,"C") if m!=pulls[0][2]]
                if len(caps)==1:links.append((p,caps[0],2))
                add("reset",r,"带上拉与按键的复位支路",links,[n],
                    "复位脚有到芯片电源的电阻和对地按键。优先约束上拉端距离，兼顾外部触发支路。",
                    "核对引脚复用、复位脉宽、按键与下载接口。",[],[n],single=[n])
        for sw,ns in pins("SW[0-9]*|LX[0-9]*|PH|SWITCH"):
            chains=[]
            for vin,nv in pins("VIN[0-9]*|PVIN[0-9]*"):
                for ind,tail,no in two(ns,"L"):
                    if len({no,nv,ns})!=3 or no in ground_nets:continue
                    for ci,gi,g in bypass(nv):
                        for co,go,gg in bypass(no):
                            if g==gg:chains.append((vin,nv,ind,tail,no,ci,gi,g,co,go))
            if len(chains)!=1:
                warn(r,"发现开关脚，输入旁路、电感与输出电容链缺失或不唯一，未自动绑定 Buck。")
                continue
            vin,nv,ind,tail,no,ci,gi,g,co,go=chains[0]
            links=[(vin,ci,5),(returns(g,"PGND"),gi,5),(sw,ind,4),(tail,co,3)]
            for boot,nb in pins("BOOT|BST|CBOOT"):
                caps=[(a,b) for a,b,to in two(nb,"C") if to==ns]
                if len(caps)==1:
                    bp,bn=caps[0]
                    links.extend([(boot,bp,3),(sw,bn,2)])
            quiet=[]
            ruleids=["BUCK-005"]+(["BUCK-003"] if len(links)>4 else [])
            for fb,nf in pins("FB|VFB|FB[0-9]"):
                div=[(a,c) for a,b,x in two(nf,"R") for c,e,y in two(nf,"R") if x==no and y in ground_nets]
                if len(div)==1 and nf not in {nv,no,ns,g}:
                    a,c=div[0]
                    links.extend([(fb,a,3),(fb,c,3)])
                    quiet.append(nf)
                    ruleids+=["BUCK-001","BUCK-002","BUCK-006"]
                else:warn(r,"未确定唯一反馈分压器，核实取样端和回流。")
            add("buck",r,"降压电源",links,[ns,nv,*[read(t) for t,s,w in links[4:] if read(t)!=ns],*quiet,no],
                "VIN 输入旁路与本地回流、电感及输出旁路形成降压候选。压缩输入回路及开关节点，反馈端避开开关铜。",
                "核对输入电流环、反馈取样点、线宽和温升。",ruleids,quiet,[ns],[ns])
        xin=pins("OSCIN|XIN|XI|XTAL1|OSC1|HSEIN|OSC32IN")
        xout=pins("OSCOUT|XOUT|XO|XTAL2|OSC2|HSEOUT|OSC32OUT")
        for a,na in xin:
            pairs=[(b,nb,y1,y2) for b,nb in xout for y1,y2,m in two(na,"Y") if nb==m]
            if len(pairs)!=1:
                warn(r,"振荡输入缺少唯一的两端晶体和对应输出，未绑定晶振。")
                continue
            b,nb,y1,y2=pairs[0]
            links=[(a,y1,5),(b,y2,5)]
            for p,n in [(y1,na),(y2,nb)]:
                caps=bypass(n)
                if len(caps)==1:links.append((p,caps[0][0],2))
                else:warn(r,n+" 的负载电容职责待核实。")
            add("crystal",r,"晶振与负载",links,[na,nb],
                "同一芯片两只振荡脚通过同一晶体相连。优先短连、同层，负载电容贴近对应端。",
                "核对负载、杂散电容、起振裕量和回流。",["XTAL-001","XTAL-002","XTAL-003","XTAL-004"],
                [na,nb],single=[na,nb])
        for p,n in pins(r"VDD[AD]?\d*|VCC[AD]?\d*|AVCC|AVDD|DVDD|VDDA|VREFP?|VREF\+"):
            caps=bypass(n)
            if supply_users[n]!=1 or len(caps)!=1:
                warn(p,n+" 的电源脚或旁路电容不唯一或缺失，需逐脚分配，不自动一对多绑定。")
                continue
            a,b,g=caps[0]
            ref=function(it,p.rsplit(".",1)[1]).startswith("VREF")
            add("reference" if ref else "bypass",r,"基准旁路" if ref else "电源脚去耦",
                [(p,a,5),(returns(g,"AGND" if ref else ""),b,3)],[n],
                "本电源脚与唯一的本地旁路电容、同网回流脚构成可追踪连接。两端共同优化。",
                "核对电容职责、返回路径与目标频带。",["ANA-001"] if ref else ["MCU-001","MCU-002","MCU-003"],
                [n] if ref else [],single=[n])
        for p,n in pins(r"ADC\d*(?:INP?)?\d*|AIN\d+|AN\d+"):
            caps=bypass(n)
            resistors=[a for a,b,x in two(n,"R") if x not in ground_nets]
            if len(caps)!=1 or len(resistors)!=1:
                warn(p,"模拟输入缺少唯一的串阻或本地对地电容，核实采样拓扑。")
                continue
            a,b,g=caps[0]
            add("sample",r,"模拟采样 RC",[(p,a,5),(a,resistors[0],2),(returns(g,"AGND"),b,2)],[n],
                "采样脚连接串阻和本地旁路，优先缩短电容到采样脚的路径并避开开关节点。",
                "核对源阻抗、采样建立时间、参考地与热源干扰。",["ANA-002"],[n],single=[n])
        dp=pins(r"USBDP|USBD\+|D\+")
        dm=pins(r"USBDM|USBD-|D-")
        if len(dp)==len(dm)==1:
            (a,na),(b,nb)=dp[0],dm[0]
            termini=[(name(j,k),name(x,y)) for j,k in ends(na,"J") for x,y in ends(nb,"J") if j==x]
            if na!=nb and len(termini)==1 and len(nets[na])==len(nets[nb])==2:
                x,y=termini[0]
                add("usb",r,"USB 差分候选",[(a,x,2),(b,y,2)],[na,nb],
                    "成对数据脚直连同一接口，优先相邻调度并提高换层代价。",
                    "独立逐网布线不能保证差分耦合、阻抗、回流或等长，须用实际叠层和接口规范复核。",
                    ["HSI-001","HSI-002","HSI-003","HSI-004"],[na,nb],single=[na,nb])
            else:warn(r,"数据对含额外分支或端点不完整，未绑定直连差分策略。")
        vm=pins("VM|VMOT|PVDD")
        outputs=pins("A?OUT[12]|OUT[AB]|M[+-]")
        if len(vm)==1 and len({n for _,n in outputs})==2:
            p,n=vm[0]
            caps=bypass(n)
            if len(caps)==1:
                a,b,g=caps[0]
                channels=[net for _,net in outputs]
                add("driver",r,"双输出驱动候选",[(p,a,5),(returns(g,"PGND"),b,4)],[n,*channels],
                    "VM 母线、本地旁路与双输出同时出现。压缩母线回路，标记潜在噪声输出。",
                    "双输出无法单独证明是 H 桥。需确认驱动方向、电流和散热。",["DRV-001","DRV-004"],noisy=channels)
    for n in sorted(nets):
        if ground(n):continue
        for j,k in ends(n,"J"):
            for a,b,g in two(n,"D"):
                ref=a.rsplit(".",1)[0]
                if not ground(g) or not re.search("TVS|ESD",items[ref]["value"],re.I):continue
                links=[(name(j,k),a,5)]
                # Include the downstream series resistor only on a witnessed ADC path.
                for left,right,down in two(n,"R"):
                    if any(q["kind"]=="sample" and q["evidence"].get(right)==down for q in out):
                        links.append((a,left,2))
                add("esd",j,"端口瞬态保护",links,[n],
                    "接口与标记为 TVS 或 ESD 的器件共享信号网，保护器另一端接候选地。优先靠近入口。",
                    "检查实际放电路径是否先经过保护焊盘、钳位参数与对地通路。",["ESD-001","ESD-002","ESD-003"])
    rank=["crystal","buck","usb","sample","reference","driver","timing","gain","bias","bypass","reset","esd"]
    out.sort(key=lambda x:(rank.index(x["kind"]),x["id"]))
    return dict(intents=out,open_items=warnings)

def grouping(d,baseline,bundle):
    """Keep tightly coupled islands intact in heuristic partitions. Explicit blocks win."""
    if d["c"]["blocks"] or not bundle["intents"]:return baseline
    groups={r:{r} for r in d["items"]}
    for intent in bundle["intents"]:
        for row in intent["links"]:
            a,b=(p.rsplit(".",1)[0] for p in row["pads"])
            joint=groups[a]|groups[b]
            for r in joint:groups[r]=joint
    islands={tuple(sorted(rs)) for rs in groups.values() if len(rs)>1}
    if not islands or len(islands)>8:return baseline
    out={key[0]:list(key) for key in sorted(islands)}
    if len(out)==1 and len(groups)>12:return baseline
    for r in sorted(groups):
        if len(groups[r])>1:continue
        def strength(key):
            return sum(1/max(1,len(d["nets"][n])-1) for n in set(d["items"][r]["pins"].values())
                       for s,k in d["nets"][n] if s in out[key])
        dest=max(out,key=strength)
        if strength(dest)<=0 or len(out[dest])>=12:return baseline
        out[dest].append(r)
    sequence=[q["owner"] for q in bundle["intents"]]+[r for g in baseline["blocks"].values() for r in g]
    blocks={}
    for key,members in out.items():
        ordered=sorted(members,key=sequence.index)
        blocks["auto_"+ordered[0]]=ordered
    return dict(baseline,blocks=blocks)

def validate_order(bundle,order):
    valid=[v["id"] for v in bundle["intents"]]
    if not isinstance(order,list) or any(not isinstance(k,str) or k not in valid for k in order) or len(set(order))!=len(order):
        raise ValueError("Expected unique existing circuit IDs")
    return order+[k for k in valid if k not in order]

def validate_focus(bundle,focus):
    allowed={row["id"]:row["manual_focus"] for row in bundle["intents"] if "manual_focus" in row}
    if not isinstance(focus,dict) or any(k not in allowed or not isinstance(v,str) or v not in allowed[k] for k,v in focus.items()):
        raise ValueError("Unknown manual evidence or engineering priority")
    return focus

def compile_policy(d,bundle,order,enabled=True,focus=None):
    ids=validate_order(bundle,order)
    index={q["id"]:q for q in bundle["intents"]}
    rows=[index[i] for i in ids] if enabled else []
    focus=validate_focus(bundle,{} if focus is None else focus)
    choices={q["id"]:q["manual_focus"][focus[q["id"]]] for q in rows if q["id"] in focus}
    def collect(field):
        return list(dict.fromkeys(v for q in rows for v in q[field]))
    links=[]
    for i,q in enumerate(rows):
        for link in q["links"]:
            gain=1.5 if link["net"]==choices.get(q["id"]) else 1
            links.append(dict(link,intent=q["id"],weight=link["weight"]*(1.5 if i==0 else 1)*gain))
    first=list(dict.fromkeys(n for q in rows for n in sorted(q["first"],key=lambda n:n!=choices.get(q["id"]))))
    quiet,noisy=collect("quiet"),collect("noisy")
    same=collect("prefer_same_layer")
    return dict(enabled=enabled,order=ids if enabled else [],links=links,first=first,manual_focus=choices,
                sources={q["id"]:q["source"] for q in rows if "source" in q},
                sides=[s for q in rows for s in q.get("sides",[])],
                pairs=[q["first"] for q in rows if q["kind"]=="usb"],
                same_layer=same,quiet=quiet,noisy=noisy,
                anchors=list(dict.fromkeys(row["owner"] for row in rows)),
                separate=[[x,y] for x in quiet for y in noisy if x!=y])

def local_links(d):
    data={}
    for row in d.get("circuit_policy",{}).get("links",[]):
        a,b=row["pads"]
        for x,y in ((a,b),(b,a)):
            r,k=x.rsplit(".",1)
            s,j=y.rsplit(".",1)
            data.setdefault(r,[]).append((k,s,j,row["weight"]))
    return data

def on_side(s,points):
    a,b=(points[k] for k in s["axis"])
    p=points[s["pad"]]
    dot=sum((v-u)*(2*x-u-v) for u,v,x in zip(a,b,p))
    return dot<0 if s["side"]=="left" else dot>0

def measure(policy,points):
    links=[]
    for row in policy["links"]:
        a,b=row["pads"]
        length=round(dist(points[a],points[b])/MM,5)
        links.append(dict(row,mm=length))
    report=dict(links=links,pad_cost=round(sum(v["weight"]*v["mm"] for v in links),5))
    if policy.get("sides"):
        report["sides"]=[dict(s,matched=on_side(s,points)) for s in policy["sides"]]
        report["side_penalty"]=10*sum(not s["matched"] for s in report["sides"])
        report["pad_cost"]+=report["side_penalty"]
    return report

def placed(d,p):
    from .geometry import pads
    pos={q["ref"]+"."+q["pin"]:(q["x"],q["y"]) for q in pads(d,p["poses"])}
    return measure(d["circuit_policy"],pos)

def readback(d,board):
    """Independent measured copper, no use of candidate transforms."""
    policy=d.get("observation_only",d["circuit_policy"])
    points={r+"."+pin:(x,y) for r,it in board["items"].items() for pin,n,x,y in it["pads"]}
    report=measure(policy,points)
    report["nets"]={}
    for net in policy["first"]:
        ts=[t for t in board["tracks"] if t[0]==net]
        report["nets"][net]=dict(copper_mm=round(sum(dist(t[2],t[3]) for t in ts)/MM,4),
                  vias=sum(t[0]==net for t in board["vias"]),faces=sorted({t[1] for t in ts}),
                  plane=net in d["c"]["planes"])
    from shapely import LineString
    report["separation"]=[]
    for a,b in policy["separate"]:
        gap=min((LineString([p,q]).distance(LineString([x,y]))-(w+v)/2
                 for n,z,p,q,w in board["tracks"] if n==a
                 for m,k,x,y,v in board["tracks"] if m==b and z==k),default=None)
        report["separation"].append(dict(nets=[a,b],same_face_trace_gap_mm=round(gap/MM,5) if gap is not None else None))
    report["pair_metrics"]=[]
    for a,b in policy["pairs"]:
        x,y=report["nets"][a],report["nets"][b]
        report["pair_metrics"].append(dict(nets=[a,b],planar_length_delta_mm=round(abs(x["copper_mm"]-y["copper_mm"]),4),
            via_delta=abs(x["vias"]-y["vias"]),same_face=len(set(x["faces"]+y["faces"]))==1,impedance="UNVERIFIED"))
    report["review"]=[n for n,v in report["nets"].items() if n in policy["same_layer"] and (v["vias"] or len(v["faces"])>1)]
    report["enabled"]=d["circuit_policy"]["enabled"]
    report["policy_hash"]=digest(d["circuit_policy"])
    return report
