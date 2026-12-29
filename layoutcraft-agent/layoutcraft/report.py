"""Self contained local report. Geometry is for human inspection, never fed to a model."""
import json
from html import escape
from .rulebook import OFFSET
from .geometry import transform,pads,MM

def e(x):
    return escape(str(x),quote=True)

def board(d,p,wire=None,markers=()):
    w,h=[x/MM for x in p["size"]]
    def rect(b,fill,outline,r=.18):
        l,t,u,v=[x/MM for x in b]
        return f'<rect x="{l}" y="{t}" width="{u-l}" height="{v-t}" fill="{fill}" stroke="{outline}" stroke-width=".06" rx="{r}"/>'
    def via(x,y):
        diameter,drill=d["c"].get("via_nm",[700000,350000])
        return f'<circle cx="{x/MM}" cy="{y/MM}" r="{diameter/2/MM}" fill="#f4c578"/><circle cx="{x/MM}" cy="{y/MM}" r="{drill/2/MM}" fill="#071c24"/>'
    parts=[f'<svg viewBox="-1 -1 {w+2} {h+2}" xmlns="http://www.w3.org/2000/svg">',
           rect([0,0,*p["size"]],"#143b3b","#67baa1",.4)]
    for b in d["c"]["keepouts"]: parts.append(rect(b,"#6f3941","#ec928a"))
    for r,pos in p["poses"].items():
        parts.append(rect(transform(d["items"][r]["bbox"],pos),"#072c31","#71aba2"))
    if wire:
        for layer,color in ((1,"#64a7ff"),(0,"#eb9466")):
            parts.append(f'<g class="layer{layer}" stroke-linecap="round" stroke="{color}">')
            for n,z,(x,y),(u,v),width in wire["tracks"]:
                if z==layer:
                    parts.append(f'<line x1="{x/MM}" y1="{y/MM}" x2="{u/MM}" y2="{v/MM}" stroke-width="{width/MM}"><title>{e(n)}</title></line>')
            parts.append("</g>")
        parts.extend(via(x,y) for n,(x,y) in wire["vias"])
    for q in pads(d,p["poses"]):
        if q.get("paste_only"):continue
        parts.extend([f'<g><title>{e(q["ref"])}.{e(q["pin"])} · {e(q["net"])}</title>',
                      rect(q["bbox"],"#eacb8b","#d6a462",.13)])
        if q["plated"]: parts.append(via(q["x"],q["y"]))
        parts.append("</g>")
    for r,pose in p["poses"].items():
        x,y,u,v=transform(d["items"][r]["bbox"],pose)
        parts.append(f'<text x="{(x+u)/(2*MM)}" y="{y/MM-.08}" font-size=".75" fill="#fafefa" text-anchor="middle" stroke="#102828" stroke-width=".16" paint-order="stroke">{e(r)}</text>')
    for x,y in markers:
        parts.append(f'<circle cx="{(x-OFFSET)/MM}" cy="{(y-OFFSET)/MM}" r="1.1" fill="none" stroke="#ff586a" stroke-width=".18"/>')
    return "".join(parts)+"</svg>"

STYLE="""
*{box-sizing:border-box}body{margin:auto;max-width:1160px;padding:30px;background:#f3f5f3;color:#143139;font:15px/1.6 system-ui}
header,nav,.flex{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
header{font-weight:700;letter-spacing:2px;border-bottom:1px solid #cbd5d2;padding-bottom:17px}
h1{font-size:32px;margin:28px 0 4px}p{margin:6px 0 18px}h2{font-size:17px;margin:0 0 16px}
small,summary{color:#617471}a{color:#0d7165}b.status{padding:4px 12px;border-radius:6px;color:#fff;background:#9a4f33}b.ok{background:#136b59}
main{display:grid;grid-template-columns:1.55fr 1fr;gap:18px}
section{border:1px solid #dbe3df;background:white;border-radius:14px;padding:21px;margin:0 0 18px;overflow:auto}
section.canvas{background:#0c2228;color:#e1f0ea;border-color:#0c2228}
svg{display:block;height:385px;width:100%}.metrics{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.metrics div{border-bottom:1px solid #e7eeea;padding:6px 0 10px}
strong{display:block;font:600 26px/1.5 ui-monospace,monospace}button{background:transparent;color:#95a6a7;border:1px solid #597377;border-radius:5px;padding:5px 10px;cursor:pointer}
button.on{color:#fff;border-color:#c7dedb}button.active{background:#106e5a;color:white}
table{width:100%;border-collapse:collapse;white-space:nowrap}td,th{padding:10px;text-align:left;border-bottom:1px solid #e7eeea;font-size:14px}tr.active{background:#def3e8}li{margin:6px 0}
nav{font-size:13px}code{overflow-wrap:anywhere}details{margin-top:12px}summary{cursor:pointer}
.comparison{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(250px,100%),1fr));gap:12px;margin:14px 0}
article{border:1px solid #cddcda;border-radius:9px;padding:15px;overflow-wrap:anywhere}
article.chosen{border-color:#4d9b86;background:#f0faf5}.pick{border-left:3px solid #0f775d;padding-left:12px}
h3{font-size:16px;margin:16px 0 6px}article p,.recovery p{font-size:14px;margin:10px 0}
.measure{display:flex;flex-wrap:wrap;align-items:center;gap:4px;font-size:13px;border-bottom:1px solid #e3eeeb;padding:5px 0}.measure span{white-space:nowrap;margin-left:auto;font-variant-numeric:tabular-nums}.recovery svg{height:235px;border-radius:8px;background:#0c2228;margin-top:5px}button:not(.on){color:#567271}
@media(max-width:760px){body{padding:12px}main{display:block}svg{height:320px}section{padding:15px}h1{font-size:24px}}
"""
def engineering_section(agent):
    book=agent.engineering
    if not book:return []
    pick=book.get("selected",{})
    out=['<section id="schemes"><div class="flex"><h2>机械与电气方案</h2><a href="engineering.json">查看试排数据</a></div>']
    if pick:out.append(f'<p class="pick"><b>采用 {e(pick["id"])}</b>　{e(pick["reason"])}</p>')
    out+=['<div class="comparison">']
    side=dict(left="左",right="右",top="上",bottom="下")
    for row in book["options"]:
        sid=row["id"]
        opt=row["proposal"]
        selected=sid==pick.get("id")
        label="已选" if selected else dict(feasible="可选",duplicate="重复",blocked="未通过")[row["status"]]
        out.append(f'<article class="{"chosen" if selected else ""}"><b>{e(sid)}　{e(opt["name"])}</b>　<small>{label}</small>')
        if "design" in row:
            d=row["design"]
            x,y=d["size_mm"]
            met=row["common_metrics"]
            plane=" · ".join(f"{k} {v}" for k,v in d["layer_map"].items())
            out.append(f'<h3>{x:g} × {y:g} mm　{d["layers"]} 层</h3>')
            out.append(f'<small>{e(plane or "未分配内层平面")}</small>')
            ports=[f'{r} {side[p["side"]]} {p["gap_mm"]:g} mm' for r,p in d["ports"].items()]
            if ports:out.append(f'<p>{e(" · ".join(ports))}</p>')
            out.append(f'<p>共同估长 {met["wire_mm"]} mm<br>共同负载峰值 {met["peak_load"]}<br>共同代价 {row["common_cost"]}<br>其中电路代价 {row.get("circuit_penalty",0)}</p>')
        for k,t in (("mechanical","机械"),("electrical","电气"),("tradeoff","取舍")):
            out.append(f'<p><small>{t}</small>　{e(opt[k])}</p>')
        if "reason" in row:out.append(f'<p>{e(row["reason"])}</p>')
        if "design" in row:out.append(f'<a href="schemes/{sid}.json">初始试排与体检</a>')
        out.append('</article>')
    excluded="、".join(book["comparison"]["excluded_plane_nets"])
    out+=['</div><small>接口边距按封装包络计算。各方案以相同的网络、关联对与权重比较。'
          +('共同估长和负载均排除候选平面网 '+e(excluded)+'。' if excluded else '')
          +'各自布前体检使用实际分配的平面。估算仅供筛选，最终布局可能经过重排。</small>']
    a=book["analysis"]
    if a["relations"] or a["power_paths"]:
        out+=['<h3>原理图推断与引脚依据</h3><ul>']
        for row in a["relations"]:
            out.append('<li><b>'+e(row["net"])+'</b>　'+e(" · ".join(row["pads"]))+'　'+e(row["basis"])+'</li>')
        for row in a["power_paths"]:
            out.append('<li>供电路径候选　'+e(row["input"]+" → "+row["output"])+'　'+e(" · ".join(row["pads"]))+'</li>')
        out.append('</ul>')
    final=agent.manifest.get("final_design")
    if final:
        widths=" · ".join(f"{n} {w:g} mm" for n,w in final["wire_widths_mm"].items())
        out.append('<details><summary>最终布局的电气约束与焊盘间距</summary><p>线宽下限　'+e(widths)+'</p>')
        for row in final["pad_distances"]:
            out.append('<p>'+e(' ↔ '.join(row['pads']))+f'　中心距 {row["mm"]} mm</p>')
        out.append('</details>')
    out.append('<details open><summary>待核实的工程条件</summary><ul>'+''.join('<li>'+e(s)+'</li>' for s in a["open_items"])+'</ul></details></section>')
    return out

def recovery_section(agent):
    out=[]
    levels=dict(intra_block="块内微调",block_level="区域重排",global_replan="全局重排")
    for i,row in enumerate(agent.repairs,1):
        old=agent.pool[row["parent"]]
        new=agent.pool.get(row["selected"])
        failure=row["failure"]
        nets="、".join(failure["nets"]) or "未定位到单一网络"
        out.append(f'<section class="recovery"><div class="flex"><h2>第 {i} 轮重排　{e(nets)}</h2><a href="repair-{i}.json">查看失败证据</a></div>')
        msg=failure["reason"]
        if failure["phase"]=="verification":msg="读回后未通过工程检查，涉及 "+ "、".join(x.removeprefix("rule:") for x in msg if not x.startswith("rulebook_"))+"。"
        elif "no legal path" in str(msg):msg="当前网格和允许布线层内没有找到合法路径。"
        elif "SES missing" in str(msg):msg="Freerouting 回传的 SES 缺少上述网络的铜线。"
        out.append('<p>'+e(msg)+'</p>')
        if row["barrier_nets"]:out.append('<p>按线宽、净空与板边估算，禁布带切断了候选路径。红色区域为机械禁布区。</p>')
        out.append('<p>'+e(' → '.join(levels[r["level"]] for r in row["search"]))+f'　生成 {len(row["candidates"])} 个通过体检的新候选。</p>')
        prior=None
        markers=[]
        if "rejected_attempt" in failure:
            att="attempt-"+str(failure["rejected_attempt"])
            prior=json.loads((agent.path/att/"snapshot.json").read_text())["copper"]
            out.append(f'<p><a href="{att}/rules/report.html">被拒绝的布线与规则证据</a></p>')
            for issue in failure["violations"]:
                for item in issue["evidence"]:
                    if "angle_deg" in item and "xy_nm" in item:
                        markers.append(item["xy_nm"])
                        out.append(f'<p>红圈标记 {e(item.get("net",""))} 在 {e(item.get("layer",""))} 的 {e(item["angle_deg"])}° 违规转角。</p>')
        if new:
            wire=agent.physical if new["id"]==agent.manifest.get("candidate_id") else None
            out.append('<div class="comparison"><div>失败布局'+board(agent.d,old,prior,markers)+'</div><div>'+('通过复验的布局' if wire else '下一次试排')+board(agent.d,new,wire)+'</div></div>')
            for r,mv in row["moved_mm_deg"].items():
                def pos(p):return f'({p[0]:g}, {p[1]:g}) mm　{p[2]}°'
                out.append(f'<p><b>{e(r)}</b>　{pos(mv["before"])}　→　{pos(mv["after"])}</p>')
        else:out.append('<p>本轮没有采用新的布局。</p>')
        out.append('</section>')
    return out

def manual_section(agent):
    log=getattr(agent,"manuals",{})
    if not log.get("parts"):return []
    result=agent.manifest.get("verification",{}).get("circuits",{})
    focus=agent.d.get("circuit_policy",{}).get("manual_focus",{})
    out=['<section id="manuals"><div class="flex"><h2>芯片手册与参考布局</h2><a href="manuals.json">资料记录</a></div>']
    for item in log["parts"]:
        r,m=item["ref"],item["mpn"]
        found=log["documents"].get(m,{})
        doc=found.get("document")
        out.append('<h3>'+e(r+"　"+m+" · "+item["status"])+'</h3>')
        if item["status"]!="BOUND":
            out.append('<p>未绑定专用策略。'+e(item.get("reason","请核对厂商、型号、版本、封装与引脚。"))+'</p>')
        if not doc:
            probe=found.get("discovery")
            if probe:out.append('<a href="'+e(probe["url"])+'">待复核的 TI 手册</a>　布局检索页 '+e(probe["pages"]["layout"]))
            continue
        fig=doc["figure"]
        out.append('<p>'+e(doc["manufacturer"]+" · "+doc["revision"]+" · "+doc["package"])+'　'+
                   ('在线复核' if found["source"]=="online" else '已复核的本地摘录')+'</p>')
        out.append('<nav>'+''.join('<a href="'+e(doc["url"])+'#page='+str(page)+'">'+e(label)+'</a>'
            for page,label in [(doc["order_page"],"订货型号"),(doc["pin_page"],"引脚表 4-1"),
                               (doc["layout_page"],"布局 §7.4.1"),(fig["page"],"图 "+fig["number"])])+'</nav>')
        out.append('<p><code>'+e("　".join(k+" "+v for k,v in sorted(doc["pins"].items())))+'</code></p>')
        out.append('<p><code>'+e(fig["ascii"])+'</code></p><small>仅表示沿芯片局部引脚轴的相对方位。图示不提供比例和间距。</small>')
        out.append('<p>'+e("".join(doc["guidance"]))+'</p>')
        if doc.get("guide"):
            g=doc["guide"]
            out.append('<a href="'+e(g["url"])+'#page='+str(g["page"])+'">'+e(g["revision"]+" §"+g["section"])+'</a>　'+e(g["guidance"]))
        for conflict in doc["conflicts"]:
            out.append('<p><b>资料冲突已隔离</b>　'+e(conflict["signal"]+" 在评估板文字中为 "+conflict["guide_pin"]+
                        " 脚，芯片引脚表为 "+conflict["datasheet_pin"]+" 脚。"+conflict["resolution"])+'</p>')
        if item.get("intent") in focus:out.append('<p>总工 A 选择优先优化　'+e(focus[item["intent"]])+'</p>')
        for s in result.get("sides",[]):
            if s["axis"][0].rsplit(".",1)[0]!=r:continue
            axis=s["axis"][0 if s["side"]=="left" else 1]
            out.append('<div class="measure">'+e(s["pad"]+" → "+axis+" 一侧")+
                       '<span>'+("读回相符" if s["matched"] else "偏离参考图，需复核")+'</span></div>')
    return out+['<p>资料约束为可权衡的优化偏好。未核实的铜宽、散热和独立回流仍需工程复核。</p></section>']

def circuit_section(agent):
    book=agent.engineering
    profile=book.get("analysis",{}).get("circuits",{})
    if not profile.get("intents"):return []
    data={v["id"]:v for v in profile["intents"]}
    active=book["circuit_enabled"]
    result=agent.manifest.get("verification",{}).get("circuits",{})
    out=['<section id="circuit"><div class="flex"><h2>电路判断与实际决策</h2><b>'+
         ('按电路优化' if active else '对照组 · 仅做测量')+'</b></div>']
    if active and agent.d.get("route_first"):
        out.append('<p>本地布线优先序　'+e(' → '.join(agent.d["route_first"]))+'</p>')
    if agent.manifest.get("routing",{}).get("algorithm",agent.d.get("router",{}).get("name"))=="freerouting":
        out.append('<p>外部路由器独立调度获准网络。换层代价和避让偏好只用于本地搜索。</p>')
    out.append('<div class="comparison">')
    for idx,key in enumerate(book["circuit_order"],1):
        row=data[key]
        out.append(f'<article><b>{idx:02}　{e(row["title"])} · {e(row["owner"])}</b><p>{e(row["basis"])}</p>')
        for q in row["links"]:
            m=next((v["mm"] for v in result.get("links",[]) if v["intent"]==key and v["pads"]==q["pads"]),None)
            out.append('<div class="measure"><code>'+e(" ↔ ".join(q["pads"]))+'</code> <small>'+e(q["net"])+'</small>'+(f'<span>{m:.3f} mm</span>' if m is not None else "")+'</div>')
        out.append('<p><small>待复核　'+e(row["review"])+'</small></p><small>关联规则　'+e(" · ".join(row["related_rules"]))+'</small></article>')
    out.append('</div><small>按功能脚与连接关系推断。尺寸为已交付板的焊盘中心距。关联编号用于追溯，是否启用以独立规则报告为准。</small>')
    if result:
        out.append('<h3>重点网络的铜线读回</h3><table><tr><th>网络</th><th>铜线总长 / mm</th><th>过孔</th><th>走线层</th><th>平面网</th></tr>')
        for net,m in result["nets"].items():
            faces=" · ".join(("F.Cu","B.Cu")[z] for z in m["faces"])
            out.append(f'<tr><td>{e(net)}</td><td>{m["copper_mm"]}</td><td>{m["vias"]}</td><td>{e(faces or "—")}</td><td>{"是" if m["plane"] else "否"}</td></tr>')
        out.append('</table><small>铜长为该网络所有外层线段中心线之和，未计入过孔和整面覆铜。</small>')
        for q in result["separation"]:
            gap=q["same_face_trace_gap_mm"]
            out.append('<p>'+e(" 与 ".join(q["nets"]))+'　'+("没有可比较的同层线段" if gap is None else f'同层走线最小铜边间距 {gap:g} mm')+'，不含过孔与焊盘。</p>')
        for q in result["pair_metrics"]:
            out.append('<p>'+e(" 与 ".join(q["nets"]))+f'　平面线长差 {q["planar_length_delta_mm"]} mm，过孔数差 {q["via_delta"]}。阻抗与耦合待验。</p>')
        if result["review"]:out.append('<p>需核对换层与回流　'+e("、".join(result["review"]))+'</p>')
        out.append('<nav><a href="delivery/circuit-readback.json">读回数据</a><a href="circuit-policy.json">执行策略</a></nav>')
    out.append('</section>')
    return out

def feedback_section(agent):
    path=agent.path/"optimization.json"
    if not path.exists():return []
    trace=json.loads(path.read_text())
    target=trace["ranked"][0]
    before=trace["baseline"]["metrics"]
    after=trace["selected"]["metrics"]
    label="保留重排版" if trace["improved"] else "保留首个合格方案"
    out=[f'<section><h2>实布反馈 · {label}</h2>',
         f'<p>按实际绕行和过孔数选出 {e(target["anchor"])} 与 {e(target["move"])}，重点看 {e("、".join(target["nets"]))}。每次重排均重新检查布局，再整板布线。已验证的首版始终可回退。</p>']
    if agent.d["router"].get("fanout"):
        out.append('<p>当前使用估计的工艺参数，信号线宽和间距均为 0.20 mm，过孔 0.60 / 0.30 mm。载流、供电冲突和散热需单独复核，禁止据此直接投产。</p>')
    for key,n in [("board","全板"),("focus","目标网络"),("guard","其他优先网络")]:
        a,b=before[key],after[key]
        out.append(f'<div class="measure">{n}<span>{a["mm"]:.2f} → {b["mm"]:.2f} mm　·　{a["vias"]} → {b["vias"]} 个过孔</span></div>')
    reasons=dict(improved="接受",verification_failed="复检未过",route_failed="布线失败",pre_route_failed="布前体检未过",
                 board_vias_increased="全板过孔增加",board_mm_increased="全板走线增长",guard_mm_increased="其他优先网增长",
                 guard_vias_increased="其他优先网过孔增加",focus_mm_increased="目标网增长",focus_vias_increased="目标网过孔增加",
                 new_warnings="警告增加",no_gain="未改善",budget="预算用尽")
    out.append('<table><tr><th>轮次</th><th>移动器件</th><th>总线长</th><th>过孔</th><th>结果</th></tr>')
    for i,t in enumerate(trace["trials"],1):
        b=t.get("metrics",{}).get("board",{})
        why=t["decision"]
        desc=reasons.get(why,why)
        out.append(f'<tr><td>{i}</td><td>{e("、".join(t["moved_mm_deg"]))}</td><td>{e(b.get("mm","—"))}</td><td>{e(b.get("vias","—"))}</td><td>{e(desc)}</td></tr>')
    out.append('</table><a href="optimization.json">查看每轮动作、测量值和验证摘要</a></section>')
    return out


def power_section(agent):
    path=agent.path/"joint.json"
    if not path.exists() or not getattr(agent,"d",{}).get("power"):return []
    book=json.loads(path.read_text())
    if agent.d.get("pdn_version"):
        out=['<section><h2>实布与参考地铜</h2><p>每个布局独立比较。覆盖率按信号中心线在相邻层已接地铜上的投影计算。供电方块数是近似值，未指定电流及铜厚。</p>',
             '<table><tr><th>布局</th><th>铜方案</th><th>覆盖率 %</th><th>未覆盖 mm</th><th>供电方块数</th><th>回路 mm</th><th>孔数</th><th>取舍</th></tr>']
        names={"matched":"双插向修整","linked":"回流与供电联合修整","supply":"无增孔电源铜","relief":"选择性缩减铜区","spread":"扩展供电铜区","throat":"分段加宽","return":"局部地支路"}
        names.update(stitched="接地补孔",shield="保留短返回支路",mesh="地线与双面地铜",traces="走线",local="局部电源铜")
        for row in book["rows"]:
            for trial in row.get("copper_trials",[]):
                m=trial.get("metrics",{})
                x=m.get("pdn",{})
                c=m.get("power_copper",{})
                status="、".join(trial.get("electrical_veto",[])) or trial.get("guard") or ("入选" if row["chosen"]==trial["id"] and row["status"]=="PASS" else trial["status"])
                if m.get("integrity"):
                    info=m["integrity"]
                    c=dict(loop_total_mm=round(sum(t["projected_mm"] for t in info["loops"]),4) if info["loops"] else None,unresolved=info["unresolved"])
                cells=[row["id"]+(" ✓" if row["id"]==book["selected"] else ""),names.get(trial["id"],trial["id"]),
                      x.get("signals",{}).get("covered_pct"),x.get("signals",{}).get("gap_mm"),x.get("worst_squares"),
                      c.get("loop_total_mm") if not c.get("unresolved") else "未全解析",m.get("total",{}).get("vias"),status]
                out.append("<tr>"+"".join("<td>"+e(k if k!=None else "—")+"</td>" for k in cells)+"</tr>")
        out.append("</table>")
        for row in book["rows"]:
            if row["id"]==book["selected"] and row["status"]=="PASS":
                c=row["metrics"]["power_copper"]
                if row["metrics"].get("integrity"):
                    info=row["metrics"]["integrity"]
                    c=dict(loops=info["loops"],unresolved=len(info["unresolved"]))
                    for ref,ports in row["metrics"]["pin_evidence"]["orientations"].items():
                        for side,x in ports.items():out.append(f'<p>{e(ref)} · {e(side)} 插向　D+ / D− 差 {x["skew_mm"]:.4f} mm，参考覆盖 {x["covered_pct"]:.2f}%。</p>')
                    for reason in info["contact_errors"]:out.append("<p>插向未量得　"+e(reason)+"</p>")
                for t in c["loops"]:
                    out.append(f'<p>{e(t["pin"])} → {e(t["cap"])}　供电 {t["forward_mm"]:.2f} mm，返回 {t["return_mm"]:.2f} mm。</p>')
                if c["unresolved"]:out.append(f'<p>尚有 {c["unresolved"]} 个供电脚未分配到独立可测的旁路。</p>')
                for q in row.get("controlled",[]):
                    if q["variant"]==row.get("chosen"):
                        for t in q["tests"]:
                            out.append("<p>"+e(t["prediction"])+"　"+e(t["metric"])+" 变化 "+e(t["delta"])+"，观察项 "+e(t["watch"])+" 变化 "+e(t["watch_delta"])+"。</p>")
        return out+["<small>几何对照不能验证真实电流分布、温升、阻抗或噪声。</small></section>"]
    out=['<section><h2>功率铜区与过孔</h2>',
        '<p>在同一布线上比较分段加宽版和局部铺铜版。对每个增补的过孔检查其与原孔在顶层、底层实际填充后的铜区是否连通。下表的孔数变化按局部铺铜试验统计。</p>',
        '<table><tr><th>候选</th><th>基础孔</th><th>减孔</th><th>增孔</th><th>结果孔</th><th>净增铜 mm²</th><th>回路投影 mm</th><th>取舍</th></tr>']
    for row in book['rows']:
        if 'intervention' not in row:continue
        a=row['intervention']
        local=next(t for t in row["copper_trials"] if t["id"]=="local")
        tag=" ✓" if row["id"]==book["selected"] else ""
        take=("局部铜区" if row["chosen"]=="local" else "保留走线") if row["status"]=="PASS" else "淘汰"
        m=local.get("metrics",{}).get("power_copper",{})
        cells=[row["id"]+tag,a["initial_vias"],a["eliminated"],len(a["pairs"]),a["final_vias"],
            m.get("additional_mm2","—"),m.get("loop_total_mm","—") if not m.get("unresolved") else "未解析",take]
        out.append("<tr>"+"".join("<td>"+e(c)+"</td>" for c in cells)+"</tr>")
        if local["status"]!="PASS":out.append('<tr><td colspan="8">局部铜区方案未通过 · '+e(local["reason"])+'</td></tr>')
    out.append("</table>")
    best=next((r for r in book["rows"] if r["id"]==book["selected"]),None)
    if best:
        m=best["metrics"]["power_copper"]
        out.append(f'<p>获选板含 {m["local_count"]} 个局部铜区。扣除与焊盘、过孔、走线重叠的部分后，增加外层铜 {m["additional_mm2"]:.2f} mm²。</p>')
        for r in m["loops"]:
            out.append(f'<p>{e(r["pin"])} → {e(r["cap"])} → {e(r["return_net"])}　供电 {r["forward_mm"]:.2f} mm，返回 {r["return_mm"]:.2f} mm。</p>')
        if m["unresolved"]:out.append("<p>未能解析全部回路，已在评分中计入缺失惩罚。</p>")
    return out+['<small>0.10 mm 网格上的去耦路径投影仅用作几何估计，不含孔深与封装内部路径。铜层上的电流分布与温升尚未验证。</small></section>']


def topology_section(agent):
    path=agent.path/"joint.json"
    if not path.exists() or not getattr(agent,"d",{}).get("topology"):return []
    ledger=json.loads(path.read_text())
    out=['<section><h2>布线拓扑与减孔</h2><p>先在焊盘最小生成树上统计异网交叉，按换层代价建议外层通道。旋转控制器时关联晶振和滤波器一并重排。实布后依据回路解析、地铜覆盖、窄段、并孔和回路选择电气参照。通过保护检查后，每个过孔按 8 mm 计，明显绕行的超额长度另计 1.5 倍，平局时比较联合损失。这里的方向为请求角，固定器件保留原朝向。</p>',
         '<table><tr><th>候选</th><th>角度</th><th>交叉估计</th><th>分层后估计</th><th>普通信号孔</th><th>平面孔</th><th>保护网孔</th><th>选择</th></tr>']
    for r in ledger["rows"]:
        v=r.get("actual",{})
        label="入选" if r['id']==ledger["selected"] and r["status"]=="PASS" else ("电气复核退回" if r.get("guard") else ("备选" if v else "未通过"))
        cells=[r["id"],str(r["turn"])+"°",r["projected"]["crossings"],r["projected"]["residual"],
            v.get("signal_vias","—"),v.get("plane","—"),v.get("protected","—"),label]
        out.append("<tr>"+"".join("<td>"+e(x)+"</td>" for x in cells)+"</tr>")
        if r.get("guard"):out.append('<tr><td colspan="8">退回项　'+e("、".join(r["guard"]))+'</td></tr>')
    out.append('</table><small>分层后估计只用于搜索顺序。实际过孔从交付板回读核对，含并联过孔，不含封装内镀通焊盘。</small>')
    for r in ledger["rows"]:
        if r['id']!=ledger['selected'] or r["status"]!="PASS":continue
        out.append('<h3>选中布局的路由试验</h3>')
        for x in r.get("routes",[]):
            msg=x.get("reason") or ("初始 "+str(x["actual"]["total"])+" 孔，"+str(round(x["mm"],2))+" mm")
            out.append('<p>'+e(x["source"])+'　'+e(msg)+'　'+e(x.get('guard',''))+'</p>')
        out.append('<a href="'+e(r['id'])+'.json">查看朝向、引脚出口、交叉图和建议层</a>')
    return out+['</section>']

def joint_section(agent):
    path=agent.path/"joint.json"
    if not path.is_file():return []
    data=json.loads(path.read_text())
    out=['<section><h2>联合优化 · 通过硬检查后择优</h2>',
         '<p>按实际铜线、过孔及相邻层地铜投影复核。候选筛选同时考虑电气指标、孔数与加权损失。载流、温升、阻抗及回流电流仍需验证。</p>',
         '<table><tr><th>候选</th><th>尺寸 mm</th><th>铜长 mm</th><th>过孔</th><th>相线最窄 mm</th><th>采样 mm</th><th>晶振 mm</th><th>差分差长合计 mm</th><th>邻层地覆盖</th><th>损失</th></tr>']
    for r in data["rows"]:
        tag=" ✓" if r["id"]==data["selected"] and r["status"]=="PASS" else ""
        out.append(f'<tr><td>{e(r["id"]+tag)}</td><td>{" × ".join(f"{s/MM:g}" for s in r["size"])}</td>')
        if r["status"]!="PASS":
            out.append(f'<td colspan="8">{e(r["status"])} · {e(r["reason"])}</td></tr>')
            continue
        m=r["metrics"]
        g=m["groups"]
        vals=[m["total"]["mm"],m["total"]["vias"],g["phase"]["min_mm"],g["sense"]["mm"],g["clock"]["mm"],
            sum(p["skew_mm"] for p in m["pairs"]) if m["pairs"] else None,m["reference"]["sensitive"]["covered_pct"],r["loss"]]
        out.extend(f'<td>{v:.3f}{"%" if i==6 else ""}</td>' if isinstance(v,float) else f'<td>{e(v) if v!=None else "—"}</td>' for i,v in enumerate(vals))
        out.append('</tr>')
    out.append('</table>')
    for row in agent.d["joint"]["review"]:
        out.append('<p>需人工核对同网输出 '+e(row["net"])+' · '+e("、".join(row["pads"]))+'</p>')
    return out+['<a href="joint.json">查看指标、权重、失败原因与入选依据</a></section>']

def chief_section(agent):
    path=agent.path/"chief.json"
    if not (agent.manifest.get("chief_version")==21 and path.is_file()):return []
    log=json.loads(path.read_text())
    choice=agent.manifest.get("scheme")
    out=['<section id="chief" style="overflow-wrap:anywhere"><h2>单模型工程决策</h2>']
    if choice:
        out.append(f'<p>内核推荐 {e(agent.engineering["recommended"])}　·　A 选择 {e(choice["id"])}　·　首选后端 {e(choice["router"])}</p>')
        out.append('<p class="pick">'+e(choice["reason"])+'</p>')
    observations=[o for step in log["steps"] for o in step["observations"]]
    def describe(o):
        q=o["request"]
        z=o["response"]
        if isinstance(z,dict):
            label=z.get("status") or z.get("verdict") or ("字符图" if "ascii_map" in z else "已返回")
            if q["tool"]=="impedance" and "status" not in z:
                label=" / ".join(sorted({t["status"] for t in z.values()}))
        else:label="已返回"
        return e(q["tool"]+" "+str(q.get("ref",q.get("net","")))+" · "+str(label))
    out.append(f'<details><summary>工具调用 {len(observations)} / {log["max_tools"]}</summary><p>'+
               "　｜　".join(map(describe,observations))+'</p></details>')
    for i,t in enumerate(log["trials"],1):
        a=t["action"]
        z=t.get("outcome",{})
        selection=z.get("selected_after_trial")
        label=("本轮采用" if selection==a["id"] and z.get("status")=="PASS" else
               "保留此前布局" if selection else "尚无通过方案")
        engine="native" if a["op"]=="retry_native" else choice["router"]
        out.append(f'<h3>第 {i} 轮　{e(a["id"])}　{e(engine)}　{e(z.get("status","未执行"))} · {label}</h3>')
        out.append('<p>'+e(a["why"])+'</p>')
        if "diagnosis" in a:out.append('<p>待验证假设　'+e(a["diagnosis"]["cause"])+'</p>')
        if z.get("tests"):
            out.append('<div style="overflow-x:auto"><table><thead><tr><th>指标</th><th>基线</th><th>预测变化</th><th>实测变化</th><th>方向</th></tr></thead><tbody>')
            for item in z["tests"]:
                test={"HIT":"命中","MISS":"未命中","UNMEASURED":"未测得"}[item["direction_test"]]
                delta=item["actual_delta"]
                out.append(f'<tr><td>{e(item["key"])}</td><td>{e(item["before"])}</td><td>{e(item["predicted_delta"])}</td><td>{e(delta if delta is not None else "—")}</td><td>{test}</td></tr>')
            out.append('</tbody></table></div>')
        if z.get("guard"):
            out.append('<details><summary>退步项 '+str(len(z["guard"]))+' 项</summary><p>'+e("、".join(z["guard"]))+'</p></details>')
    if log.get("stop"):out.append('<p>'+e(log["stop"])+'</p>')
    out.append('<p>方向命中只表示变化方向符合预期。飞线、回流投影和供电路径为几何估算，尚未完成电气签核。</p>')
    return out+['<a href="chief.json">查看模型输入、工具返回及预测记录</a></section>']

def render(agent):
    m=agent.manifest
    v=m.get("verification",m.get("last_verification",{}))
    rules=v.get("rules",{})
    routing=m.get("routing",{})
    external=routing.get("algorithm",m.get("router",{}).get("name"))=="freerouting"
    engine="Freerouting + 本地内核" if external else "本地八方向 A*"
    ok=m["status"]=="DELIVERED"
    selected=m.get("candidate_id") or m["selected"] or agent.best() or next(iter(agent.pool),None)
    label={"api":"API 模型","stdio":"外部主机","rules":"规则基线"}[m["driver"]]
    reason="KiCad 读回与已启用的强制检查通过" if ok else m["reason"]
    out=['<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         '<title>LayoutCraft · 工程记录</title><style>'+STYLE+'</style>',
         f'<header>LayoutCraft　/　PLANNER <b class="status {"ok" if ok else ""}">{e(m["status"])}</b></header>',
         f'<h1>{e(agent.opts.schematic.split("/")[-1])}</h1>',
         f'<p>{label}　·　{engine}　·　A / B 调用 {m.get("calls",{}).get("A",0)} / {m.get("calls",{}).get("B",0)}　·　耗时 {m["elapsed_s"]} s　·　{e(reason)}</p>']
    out+=chief_section(agent)
    if m.get("fabrication_hash"):
        record=json.loads((agent.path/"fabrication.json").read_text())
        out.append('<section><h2>制造预检 · '+e(record["verdict"])+'</h2><a href="fabrication.json">查看工艺来源、孔位和实际尺寸</a>')
        for issue in record["issues"]:
            out.append('<p>'+e(issue["location"])+'　'+e(issue["metric"])+'　'+e(issue["observed"])+' / '+e(issue["required"])+'　'+e(issue["unit"])+'</p>')
        out.append('</section>')
    if m.get("engineering_release"):
        release=m["engineering_release"]
        out.append("<section><h2>工程状态 · "+e(release["status"])+"</h2>")
        if release["status"]=="HOLD":
            out.append("<p>疑似稳压输出共网。仅供探索，复核前暂停投板和上电。</p>")
        out.append("<p>仅完成设计检查，载流、热、机械及信号完整性待验证。</p></section>")
    if m.get("experiment_mode") and (agent.path/"joint.json").exists():
        book=json.loads((agent.path/"joint.json").read_text())
        out.append("<section><h2>实布实验记录</h2><p>变化量仅针对所选目标，最终取舍还要检查其他电气指标。B 的建议未经证实。</p>")
        for i,n in enumerate(book.get("notebook",[]),1):
            label={"improved":"改善","worse":"变差","unchanged":"持平","unmeasured":"无可比基线","blocked":"退回"}.get(n.get("outcome"),"首轮")
            out.append(f"<h3>{i}　{e(n['id'])}　{label}</h3><p>{e(n.get('hypothesis','初始实布'))}</p>")
            a=n["actual"]
            if "wire" in a:out.append(f"<p>线长 {a['wire']:.2f} mm　{a['vias']} 孔　明显绕行 {a['detour']:.2f} mm</p>")
            else:out.append("<p>"+e(n["failure"])+"</p>")
        out.append("</section>")
    out+=topology_section(agent)+power_section(agent)+joint_section(agent)+feedback_section(agent)+recovery_section(agent)+manual_section(agent)+circuit_section(agent)+engineering_section(agent)
    if agent.pool:
        views=[]
        for key,p in agent.pool.items():
            wire=agent.physical if key==m.get("candidate_id") else None
            views.append(f'<div data-view="{key}" {"hidden" if key!=selected else ""}>'+board(agent.d,p,wire)+'</div>')
        out+=['<main><section class="canvas"><div class="flex"><b id="key">'+e(selected)+'</b><div><button class="on" onclick="flip(this,0)">● 正面</button> <button class="on" onclick="flip(this,1)">● 背面</button></div></div>',
              *views,'<nav><span>橙色为正面走线　蓝色为背面走线</span><span>封装与焊盘按包络示意</span></nav></section>',
              '<section><h2>最终工程检查</h2><div class="metrics">']
        for k,title in (("drc_errors","DRC 错误"),("unconnected","未连接"),("parity","原理图差异"),("warnings","DRC 警告"),
                        ("tracks","线段"),("vias","过孔"),("copper_mm","线长 / mm"),("layers","铜层")):
            out.append(f'<div><small>{title}</small><strong>{e(v.get(k,"—"))}</strong></div>')
        for k,title in (("turn_violations","违规转角"),("active","启用规则数")):
            out.append(f'<div><small>{title}</small><strong>{e(rules.get(k,"—"))}</strong></div>')
        out+=['</div><p>仅涵盖已激活的规则与工程约束。未做 SI、PI、热仿真或实物验证。</p>']
        if rules.get("issues"):
            for q in rules["issues"]:
                names=sorted({str(v["net"]) for v in q.get("evidence",[]) if v.get("net")})
                out.append('<p>需复核　'+e(q["id"]+" "+q["status"]+"　"+"、".join(names)+"　"+q.get("hint",""))+'</p>')
        if ok:
            out.append(f'<nav><a href="{e(m["pcb"])}">打开 PCB</a><a href="delivery/drc.json">DRC 原始报告</a><a href="delivery/verify.json">读回检查</a><a href="delivery/rules/report.html">规则证据</a></nav>')
        if ok and external:
            link=e(routing["source"])
            out.append(f'<p>Freerouting 处理 {e("、".join(routing["routed"]))}。本地内核保留 {e("、".join(routing["protected"]) or "无")}。回导后做了 {len(routing["bevels"])} 处切角，保留原始器件位置。</p>')
            out.append(f'<nav><a href="{link}/route.dsn">DSN 输入</a><a href="{link}/route.ses">SES 原始结果</a><a href="{link}/freerouting.log">布线日志</a></nav>')
        out+=['</section></main>','<section><h2>布局方案</h2><p>'+e(m.get("strategy",""))+'</p>',
              '<table><tr><th>切换布局</th><th>候选编号</th><th>尺寸 / mm</th><th>加权估长 / mm</th><th>负载峰值</th><th>代价</th><th>前沿</th><th>采用</th></tr>']
        for p in m["candidates"]:
            k=p["id"]
            out.append(f'''<tr data-row="{k}" class="{"active" if k==selected else ""}"><td><button onclick="pick('{k}')">{e(p["variant"])}</button></td>
            <td>{e(k)}{" · 失败" if k in agent.failed else ""}</td><td>{p["size_mm"][0]} × {p["size_mm"][1]}</td><td>{p["wire_mm"]}</td><td>{p["peak_load"]}</td><td>{p["cost"]}</td>
            <td>{"✓" if p["pareto"] else "—"}</td><td>{"✓" if k==m.get("candidate_id") else "—"}</td></tr>''')
        out+=['</table><small>候选仅展示试排。只有采用方案显示实际铜线。内层平面请在 KiCad 中查看。</small></section>']
    out+=['<section><h2>决策与独立审阅</h2><ol>']
    for act in agent.history:
        out.append('<li><code>'+e(act["op"])+'</code>　'+e(act["reason"])+'</li>')
    for review in agent.reviews:
        for f in review["findings"]:
            out.append(f'<li>B · {e(review["stage"])}　{e(f["claim"])}　{e(f["suggestion"])}　{e(f["evidence"])}</li>')
    out+=['</ol><nav><a href="manifest.json">运行记录</a><a href="events.jsonl">决策轨迹</a></nav></section>',"""
<script>
function flip(b,z){let on=b.classList.toggle('on');document.querySelectorAll('.layer'+z).forEach(g=>g.style.display=on?'':'none')}
function pick(id){document.querySelectorAll('[data-view]').forEach(d=>d.hidden=d.dataset.view!==id);
document.querySelectorAll('[data-row]').forEach(tr=>tr.classList.toggle('active',tr.dataset.row===id));document.getElementById('key').textContent=id}
</script></html>"""]
    (agent.path/"report.html").write_text("".join(out),encoding="utf8")
