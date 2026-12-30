"""Physical contacts and schematic pin roles, independent of placement and board identity."""
from collections import defaultdict
import itertools
import math
import re

from .circuits import function
from .project import MM


def contacts(item, num):
    return [p for p in item.get("pads", []) if p["pin"] == num and not p.get("paste_only")]


def grouped(pads):
    by_pin = defaultdict(list)
    for p in pads:
        if p["pin"] and not p.get("paste_only"):
            by_pin[p["ref"]+"."+p["pin"]].append((p["x"], p["y"]))
    return by_pin


def pad_lengths(groups, a, b):
    return [round(math.dist(x,y)/MM, 6) for x,y in itertools.product(groups.get(a,()),groups.get(b,()))]


def role(item, k):
    name = function(item,k)
    if re.fullmatch(r"(PGND|PVSS|GNDPOWER|POWERGND)\d*", name):
        return "power_return"
    if re.fullmatch(r"(GND|AGND|DGND|VSS|AVSS|DVSS|VSSA|VSSD|V-)\d*", name):
        return "return"
    if re.fullmatch(r"(VIN|PVIN|VOUT|VDD|VCC|V\+|AVDD|VDDA|PVDD|VM|VBAT|VIO|VMOT)\d*",name):
        return "rail"
    if name in {"IN","OUT","VI","VO"} and ({"IN","OUT"} <= {function(item,n) for n in item["pins"]}
            or {"VI","VO"} <= {function(item,n) for n in item["pins"]}):
        if any(role(item,j) in {"power_return","return"} for j in item["pins"]
               if function(item,j) not in {"IN","OUT","VI","VO"}):
            return "possible_rail"
    if re.fullmatch(r"(L[12]|SW\d*|LX\d*|PHASE\d*)",name):
        return "switch_candidate"
    if re.fullmatch(r"(VSEL|SEL|EN|ENABLE|ONOFF|SHDN|DISABLE|FB|MODE|SYNC|PS|PG|ADDR|SDA|SCL|RESET|NRST|BOOT|[+-])\d*",name):
        return "signal"
    return "unknown"


def returns(item, feed):
    """Role evidence only. Never alias every pad on the same net to a current sink."""
    kinds = {k:role(item,k) for k in item["pins"]}
    power = [k for k,v in kinds.items() if v=="power_return"]
    other = [k for k,v in kinds.items() if v=="return"]
    if function(item,feed) in ("AVDD","VDDA"):
        analog = [k for k in other if function(item,k) in ("AGND","VSSA","AVSS")]
        if analog:
            return analog
    return power or other


def validate_port(d, supply, low):
    ref,feed = supply.rsplit(".",1)
    device,ret = low.rsplit(".",1)
    item = d["items"][device]
    candidates = returns(item,feed) if ref==device else []
    if role(item,ret) in ("signal","switch_candidate") and any(
            role(item,k) in ("return","power_return") for k in item["pins"]):
        raise ValueError(f"{low} is a signal pin, not a power return")
    if candidates and role(item,feed) in ("rail","possible_rail") and ret not in candidates:
        raise ValueError(f"Power port {supply} requires a functional return: {ref} pins {candidates}")


def associations(d):
    """Paired rail/return legs and switch-to-inductor leads, never a guessed IC interior."""
    items=d.get("items",{})
    for ref,it in items.items():
        for k,net in it["pins"].items():
            kind=role(it,k)
            if not net or kind not in ("rail","possible_rail","switch_candidate"):
                continue
            for dst,pin in d.get("nets",{}).get(net,[]):
                if dst==ref:
                    continue
                part=items[dst]
                if len(part["pins"])!=2:
                    continue
                if kind=="switch_candidate":
                    if re.fullmatch(r"L\d+[A-Za-z]*",dst) or "inductor" in part.get("fp","").lower():
                        yield [[ref+"."+k,dst+"."+pin]]
                    continue
                if not (re.fullmatch(r"C\d+[A-Za-z]*",dst) or "capacitor" in part.get("fp","").lower()):
                    continue
                for ret in returns(it,k):
                    ground=it["pins"][ret]
                    if not ground or ground==net:
                        continue
                    for tail,n in part["pins"].items():
                        if n==ground:
                            yield [[ref+"."+k,dst+"."+pin],[ref+"."+ret,dst+"."+tail]]


def check_links(d,links):
    # Reject an explicit pseudo-loop only. A logic strap by itself is a legal signal relation.
    pairs={tuple(pair) for ab in links for pair in (ab,ab[::-1])}
    for path in associations(d):
        if len(path)!=2 or tuple(path[0]) not in pairs:
            continue
        feed,cap=path[0]
        ref=feed.rsplit(".",1)[0]
        for a,b in pairs:
            if b==path[1][1] and a.rsplit(".",1)[0]==ref:
                validate_port(d,feed,a)


def topology(d):
    return {ref+"."+k:dict(function=function(it,k),role=role(it,k),contacts=len(contacts(it,k)))
            for ref,it in d["items"].items() for k in it["pins"]
            if len(contacts(it,k))>1 or role(it,k) in ("return","power_return","switch_candidate","signal")}


def loop_coverage(source,relations):
    """Cross-relation coverage, grouped by device, rail and the SAME capacitor."""
    declared={tuple(sorted(pair)) for row in relations.values() for pair in row["links"]}
    by_cap=defaultdict(lambda: [set(),set()])
    for path in associations(source):
        if len(path)!=2:
            continue
        dev,pin=path[0][0].rsplit(".",1)
        cap=path[0][1].rsplit(".",1)[0]
        entry=by_cap[dev,source["items"][dev]["pins"][pin],cap]
        for side,pair in enumerate(path):
            entry[side].add(tuple(sorted(pair)))
    rows=[]
    for (device,rail,cap),(hi,lo) in sorted(by_cap.items()):
        a=sorted(declared&hi)
        b=sorted(declared&lo)
        if not (a or b):
            continue
        rows.append(dict(device=device,rail=rail,capacitor=cap,supply=a,return_leg=b,
                         coverage="BOTH_DECLARED" if a and b else "RETURN_NOT_DECLARED" if a else "SUPPLY_NOT_DECLARED"))
    return rows
