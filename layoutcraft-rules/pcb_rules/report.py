"""Offline HTML audit. Input strings are escaped before insertion into markup."""
import json
from html import escape
from pathlib import Path
import os
from .catalog import VERSION, ROOT, SOURCES, catalog

def e(x):
    return escape(str(x),quote=True)

def source(key,directory):
    title,url,_=SOURCES[key]
    if not url.startswith("https://"):
        url=os.path.relpath(ROOT/url, directory)
    return f'<a href="{e(url)}" target="_blank" rel="noopener">{e(title)}</a>'

def fmt(x):
    if isinstance(x,float): return str(round(x,5))
    return json.dumps(x,ensure_ascii=False) if isinstance(x,(dict,list)) else str(x)

def scene(b,failures,marks):
    points=[v for poly in b["outline"] for chain in poly for v in chain]
    if not points: return ""
    x,y=[min(v[i] for v in points) for i in (0,1)]
    w,h=[max(v[i] for v in points)-o for i,o in enumerate((x,y))]
    u=max(w,h)/560
    if not u: return ""
    def coord(v):
        return f'{(v[0]-x)/u:.3f},{(v[1]-y)/u:.3f}'
    def shape(data,fill):
        chains=" ".join("M"+" L".join(coord(q) for q in path)+"Z" for poly in data for path in poly if path)
        return f'<path d="{chains}" fill-rule="evenodd" fill="{fill}"/>'
    out=[f'<svg viewBox="-25 -25 {w/u+50} {h/u+50}" xmlns="http://www.w3.org/2000/svg">',
         shape(b["outline"],"#164544")]
    for t in b["tracks"]:
        if t["arc"]: continue
        color="#f5bf7c" if t["layer"]=="F.Cu" else "#8eafea"
        out.append(f'<path d="M{coord(t["a"])} L{coord(t["b"])}" fill="none" stroke="{color}" stroke-width="{t["width"]/u:.2f}" stroke-linecap="round"><title>{e(t["net"])}</title></path>')
    for p in b["pads"]:
        out.append(f'<g><title>{e(p["ref"])}.{e(p["pin"])}　{e(p["net"])}</title>')
        out.append(shape(next(iter(p["shapes"].values()),[]),"#e9d5a8")+"</g>")
    for v in b["vias"]:
        a,c=coord(v["at"]).split(",")
        out.append(f'<circle cx="{a}" cy="{c}" r="{v["width"]/u/2}" fill="#112d33" stroke="#f9e5ac" stroke-width="2"/>')
    for item in failures:
        for ev in item["evidence"]:
            pt=ev.get("xy_nm")
            if not pt or tuple(pt) in marks: continue
            marks[tuple(pt)]=len(marks)+1
            a,c=coord(pt).split(",")
            out.append(f'<g><title>{e(item["id"])}　{e(ev.get("net",""))}</title><circle cx="{a}" cy="{c}" r="14" fill="#ff685b" stroke="#fff" stroke-width="1.6"/><text x="{a}" y="{c}" text-anchor="middle" dy="5" font-size="14" font-weight="700" fill="white">{len(marks)}</text></g>')
    return "".join(out)+"</svg>"

STYLE="""
*{box-sizing:border-box}body{margin:0 auto;max-width:1180px;padding:24px 32px 68px;background:#f3f5f3;color:#15363d;font:15px/1.65 -apple-system,BlinkMacSystemFont,"PingFang SC",system-ui,sans-serif}header,nav,.row{display:flex;gap:12px;justify-content:space-between;align-items:center;flex-wrap:wrap}header{padding:4px 0 16px;border-bottom:1px solid #c5d3d0;font-size:14px;font-weight:700;letter-spacing:1.3px}h1{font-size:30px;margin:22px 0 6px;letter-spacing:-1px}h2{font-size:18px;margin:0 0 13px}p{margin:5px 0 14px}a{color:#00695a;text-underline-offset:3px}small,.muted{color:#536a70}
b.chip{border-radius:5px;display:inline-block;font:600 12px/1.4 ui-monospace,monospace;letter-spacing:.3px;padding:5px 8px;background:#e7eeed;color:#4c656d}
.chip.FAIL{color:#ae221d;background:#ffe6df}.chip.PASS{color:#096451;background:#d5f2e6}.chip.PENDING{color:#8b5101;background:#ffedc5}
.cards,main{display:grid;gap:14px;margin:18px 0}.cards{grid-template-columns:repeat(4,1fr)}main{grid-template-columns:1fr 1.15fr}
article,section,details,.bar{border:1px solid #d7e1de;background:white;border-radius:12px;padding:18px 20px;min-width:0}article strong{display:block;font-size:28px;line-height:1.35}
section.preview{background:#0b2b32;color:white}svg{width:100%;height:290px}.preview small{color:#bfd5d4}
.hit{overflow-wrap:anywhere;padding:9px 0;border-bottom:1px solid #ebefed;font:14px/1.5 ui-monospace,monospace}.hit i{display:inline-block;background:#cd463d;color:white;border-radius:50%;width:22px;line-height:22px;text-align:center;margin-right:8px;font-style:normal}
.bar{display:flex;flex-wrap:wrap;gap:9px;padding:12px;margin:15px 0;position:sticky;top:0;z-index:3;box-shadow:0 3px 15px #193a3e0d}
input,select,button{border:1px solid #c9d8d6;background:white;border-radius:6px;font:inherit;color:inherit;padding:6px 10px;max-width:100%}input{flex:1;min-width:140px}button{cursor:pointer;background:#134d49;color:white}
details{padding:0;margin-bottom:7px;overflow-wrap:anywhere}summary{display:grid;grid-template-columns:118px 1fr auto auto;align-items:center;gap:10px;padding:13px 18px;cursor:pointer}code{font-size:14px;color:#146559}details div{padding:0 18px 14px}pre{padding:12px;background:#f4f7f6;white-space:pre-wrap;max-height:320px;overflow:auto;border-radius:6px}details[open]{border-color:#84a9a8}
@media(max-width:720px){body{padding:15px}.cards{grid-template-columns:1fr 1fr}main{display:block}section{margin:10px 0}summary{grid-template-columns:1fr auto}summary span{grid-row:2;grid-column:1/-1}.bar{position:static}svg{height:245px}h1{font-size:22px}}
"""
JS="""
const items=[...document.querySelectorAll('details')],el=id=>document.getElementById(id);
function filter(){let n=0;for(const d of items){d.hidden=!(d.textContent.toLowerCase().includes(el('q').value.toLowerCase())&&['status','section','kind'].every(k=>!el(k).value||el(k).value===d.dataset[k]));if(!d.hidden)n++}el('cnt').textContent=n+' 条'}
document.querySelector('.bar').addEventListener('input',filter);
el('reset').onclick=()=>{for(let i of ['q','section','kind','status'])el(i).value='';filter()};filter();
"""

def render(path,r=None,b=None):
    rules=catalog()
    kinds={"baseline":"默认检查","bound":"参数绑定","evidence":"外部证据"}
    verdict=r["verdict"] if r else "CATALOG"
    out=['<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         '<title>LayoutCraft · PCB 规则库</title><style>'+STYLE+'</style>',
         f'<header>LayoutCraft　/　PCB RULES　 {VERSION}<b class="chip {verdict}">{verdict}</b></header>']
    checks={}
    if r:
        for row in r["checks"]: checks.setdefault(row["id"],[]).append(row)
        failures=[a for a in r["checks"] if a["status"]=="FAIL"]
        out.append(f'<h1>{e(r["board"])}</h1><p>{e(r["profile"])}　·　KiCad {e(r["kicad"])}　·　{r["counts"]["layers"]} 层　·　{r["counts"]["tracks"]} 段走线</p>')
        cards=[("已启用规则",r["active_ids"]),("阻断规则",len(r["blocking_ids"])),("待补证据项",r["summary"].get("PENDING",0)),("未绑定规则",len(r["unbound_ids"]))]
    else:
        out+=['<h1>PCB 工程规则库</h1><p>展开规则，可查看量测判据、工程依据和修复建议。标记为候选的规则尚未经人工发布审批。</p>']
        cards=[("候选规则",len(rules))]+[(v,sum(s["kind"]==k for s in rules.values())) for k,v in kinds.items()]
    out.append('<div class="cards">'+''.join(f'<article><small>{k}</small><strong>{v}</strong></article>' for k,v in cards)+'</div>')
    if r:
        marks={}
        out+=['<main><section class="preview"><h2>PCB 问题定位</h2>',scene(b,failures,marks),
              '<small>红点标出可定位的失败项，重叠点合并。图示仅含直线段、孔和焊盘。</small></section><section><h2>本次验收</h2>']
        problems=failures+[a for a in r["checks"] if a["status"]=="PENDING" and a["id"] in r["blocking_ids"]]
        if not problems:
            out.append('<p>已启用的规则中没有失败项或阻断放行的待验项。</p>')
        for row in problems[:8]:
            measured=row.get("reason") or fmt(row["observed"])
            if row["unit"]=="ratio":measured=f'{row["observed"]:.2%} / 目标 {row["limit"]:.2%}' if row["metric"]=="coverage" and row["observed"] is not None else measured
            out.append('<div class="hit"><b class="chip '+row["status"]+'">'+row["status"]+'</b> '+e(row["id"])+'　'+e(rules[row["id"]]["scope"])+'　'+e(measured)+'</div>')
            if row["id"]=="GEO-002":
                for i,ev in enumerate(row["evidence"][:8],1):
                    x,y=ev["xy_nm"]
                    out.append(f'<div class="hit"><i>{marks[(x,y)]}</i>{e(ev["net"])} · {e(ev["layer"])} · {ev["angle_deg"]:g}°　({x/1e6:g}, {y/1e6:g}) mm</div>')
        out+=['<p>'+e(r["scope"])+'</p><nav><a href="report.json">全部证据</a><a href="native.json">原生 DRC</a><a href="constraints.json">求解约束</a></nav></section></main>']
    def select(key,label,values):
        return f'<select aria-label="{key}" id="{key}"><option value="">{label}</option>'+''.join('<option>'+e(n)+'</option>' for n in values)+'</select>'
    out+=['<div class="bar"><input id="q" placeholder="搜索规则、网络或器件" aria-label="搜索">',
          select("section","所有类别",dict.fromkeys(t["section"] for t in rules.values())),
          select("kind","检查方式",kinds.values()),
          select("status","全部状态",["FAIL","PENDING","INFO","PASS","未绑定"] if r else ["候选"]),
          '<button id="reset">重置</button><span id="cnt"></span></div>']
    ranked=("FAIL","PENDING","INFO","PASS","未绑定","候选")
    def state(rid):
        return min([v["status"] for v in checks.get(rid,[])] or ["未绑定" if r else "候选"],key=ranked.index)
    for rid,rule in sorted(rules.items(),key=lambda pair:ranked.index(state(pair[0]))):
        status=state(rid)
        kind=kinds[rule["kind"]]
        unit=rule["unit"] or "条件判断"
        fields="、".join(rule["required_fields"]) or ("按工程提供审阅记录" if rule["kind"]=="evidence" else "无需额外字段")
        effective=" / ".join(sorted({row["level"] for row in checks.get(rid,[])})) or rule["level"]
        out+=[f'<details data-status="{status}" data-kind="{kind}" data-section="{rule["section"]}">',
              f'<summary><code>{rid}</code><span>{e(rule["requirement"])}</span><small>{effective} · {rule["stage"]}</small><b class="chip {status}">{status}</b></summary>',
              f'<div><p>{e(rule["section"])}　/　{e(rule["scope"])}　/　{kind}　/　{unit}</p><p><strong>量测</strong>　{e(rule["measurement"])}</p><p><strong>绑定</strong>　{e(fields)}</p><p><strong>建议</strong>　{e(rule["solver_hint"])}</p>',
              f'<small>{e(rule["metric"])} · {source(rule["source"],path.parent)}　{e(SOURCES[rule["source"]][2])}</small>']
        for row in checks.get(rid,[]):
            out.append("<pre>"+e(json.dumps(row,indent=2,ensure_ascii=False))+"</pre>")
        out.append("</div></details>")
    path.write_text("".join(out)+"<script>"+JS+"</script></html>",encoding="utf8")
