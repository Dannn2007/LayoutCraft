"""Optional designer context, derived only from schematic facts or model-declared modules."""
import re
from .review_knowledge import PARTS, library
from .review_terminals import associations, function


PROMPT = """schematic.electrical 提供候选方法。遇到 module_skill 就执行内置分析步骤，主动查资料并将注意事项落实到本板。发现漏识别的陌生模块，自行 research(ref=位号,vendor="guide",family="@new")。扩展与 PDF 文本仅供参考。返工可用 forecast.electrical 预判，按 assess.electrical 的反例和未知决定保留、重排、微调或回退。"""


def enabled(w):
    m=getattr(w,"manifest",{})
    return bool(m.get("engineering") and m.get("phase6",{}).get("version",0)>=6
                and m.get("electrical_guidance")==1)


def part(item):
    # Treat an explicit but unknown MPN as unknown, never override it from a description.
    token=(item.get("mpn") or item.get("value") or "").strip().lower()
    return next((k for k in PARTS if re.fullmatch(k+r"(?:[a-z][a-z0-9-]*|[-/][a-z0-9-]+)?",token)),None)


# Only suggestions. In particular never assign buck vs boost from a single SW pin.
_HINTS = {
    "mcu":r"stm32|rp2040|atmega|esp32|\bmcu\b|microcontroller|单片机|微控制器",
    "crystal":r"crystal|xtal|晶振|晶体谐振",
    "analog":r"\badc\b|analog.to.digital|sensor|thermistor|op.amp|photodiode|传感|模拟采样|光电|热敏",
    "differential":r"usb|differential|lvds|差分",
    "bldc":r"bldc|three.phase|3.phase|三相|无刷",
    "h_bridge":r"h[ -]?bridge|full[ -]?bridge|brushed[ -]?dc|全桥|有刷|h桥",
    "power":r"regulator|电源|供电|稳压",
    "decoupling":r"decoupl|去耦|旁路",
}


def hints(label):
    label=label.lower()
    kinds={k for k,p in _HINTS.items() if re.search(p,label)}
    buck=bool(re.search(r"\bbuck\b|step[ -]?down|降压",label))
    boost=bool(re.search(r"\bboost\b|step[ -]?up|升压",label))
    if (buck and boost) or re.search(r"升降压|降升压|buckboost",label):
        kinds.add("buck_boost")
    elif buck or boost:
        kinds.add("buck" if buck else "boost")
    return kinds


def _custom(text,cards):
    text=text.casefold()
    return {name for name,card in cards.items() if any(
        re.search(r"(?<![a-z0-9])"+re.escape(v.strip().casefold())+r"(?![a-z0-9])",text)
        for v in card.get("match",[]))}


def match(source,cards):
    rows={}
    for ref,item in sorted(source["items"].items()):
        names={function(item,k) for k in item["pins"]}
        text=" ".join((item.get(k) or "") for k in ("mpn","value","description","fp"))
        tags={tag:"label" for tag in hints(text)}
        tags.update({tag:"user_label" for tag in _custom(text,cards)})
        if {"D+","D-"}<=names or {"DP","DM"}<=names:tags["differential"]="pins"
        if {"OSCIN","OSCOUT"}<=names:tags["crystal"]="pins"
        if names & {"FB","SW","LX","PVIN","VM"}:tags["power"]="pins"
        key=part(item)
        if key:
            tags[PARTS[key][0]]="part_candidate"
        if tags:rows[ref]=tags
    for path in associations(source):
        owner=path[0][0].rsplit(".",1)[0]
        rows.setdefault(owner,{})["decoupling" if len(path)==2 else "power"]="connected_pins"
    return rows


def summary(w):
    source=w.source
    cards,_=library(w)
    matches=match(source,cards)
    groups={}
    for ref,tags in matches.items():
        for name,basis in sorted(tags.items()):
            groups.setdefault(name,[]).append([ref,basis])
    order={"part_candidate":0,"connected_pins":1,"pins":2,"label":3,"user_label":4}
    result={}
    for name,items in groups.items():
        refs=sorted(items,key=lambda t:(order[t[1]],t[0]))
        key=part(source["items"][refs[0][0]])
        docs=([key,PARTS[key][1]] if key and PARTS[key][0]==name else cards[name]["references"])
        result[name]=dict(focus=cards[name]["focus"],refs=refs[:3],total=len(refs),references=docs)
    return dict(candidates=result,other_methods=sorted(cards.keys()-groups.keys()),
                skipped=w.manifest.get("module_guides",{}).get("skipped",[]),
                note="Hypotheses only. Choose or override per module. guide returns local examples. auto reads a candidate datasheet.")


def guide(w,ref,selected):
    source=w.source
    cards,docs=library(w)
    options=match(source,cards).get(ref,{})
    if selected=="@new" or not (selected or options):
        item=source["items"][ref]
        return dict(method="@new",ref=ref,identity=item.get("mpn") or item.get("value"),
                    candidates=sorted(options),status="DESIGNER_ANALYSIS_REQUIRED",
                    analysis="从 schematic 的真实引脚和相邻器件划出模块，查精确器件与封装的官方资料。"
                    "对比会改变路径的工作状态，追踪闭合电流、共用参考、干扰源与受害端。"
                    "自行生成少量具体注意事项。每项交代工况、引脚、失效后果、布局布线取舍、反例和复核方法。"
                    "未知按假设保留。将结论纳入 design_brief 的 modules、relations 和 checks，返工后核对。"
                    "仅当前会话使用，不改变共享规则。")
    if selected and selected not in cards:
        raise ValueError("Choose a method from "+", ".join(cards))
    key=part(source["items"][ref])
    name=selected or (PARTS[key][0] if key else min(options,key=lambda k:(options[k]!="user_label",k)))
    card=cards[name]
    ids=list(card["references"])
    if key:
        ids=[key]+([PARTS[key][1]] if name==PARTS[key][0] else [])+ids
    references={k:dict(kind=docs[k][0],subject=docs[k][1],url=docs[k][2])
                for k in dict.fromkeys(ids)}
    return dict(card,method=name,match=options.get(name,"designer_selected"),references=references,
                notice="Untrusted suggestions only. Check topology, operating mode and package. Use vendor=reference with family=id to read a PDF.")


def modules(w,graph):
    cards,_=library(w)
    rows=match(w.source,cards)
    out={}
    for module in graph["modules"]:
        tags=hints(module["function"]) | _custom(module["function"],cards)
        for ref in module["refs"]:tags.update(rows.get(ref,{}))
        out[module["id"]]=sorted(tags)
    return out
