"""Two-dimensional connector access. This cannot certify enclosure or mating fit."""
from .geometry import transform, rotate, overlap
from .protection import ports, mechanical
from .terminal_access import SIDES, is_terminal, limits, profile

def axis(item):
    if is_terminal(item):
        return profile(item)[0]
    from .joint_placement import escape_axis
    if "usb_c_receptacle" in item["fp"].lower() and "vertical" not in item["fp"].lower():
        return escape_axis(item)

def orientations(d,style,turn):
    """Place edge-sensitive connectors before flexible ports. Fixed poses are checked later."""
    for ref in ports(d):
        direction=axis(d["items"][ref])
        if not direction or ref in d["c"]["fixed"]:continue
        side=d["c"]["sides"].get(ref,("bottom","right","left")[style%3])
        angle=next(a for a in range(0,360,90) if SIDES[rotate(*direction,a)]==side)
        yield ref,side,angle,(.5,.37,.63,.55)[turn//90%4]

def inspect(d,p,*,terminals_only=False):
    w,h=p["size"]
    boxes={r:transform(d["items"][r]["bbox"],q) for r,q in p["poses"].items()}
    c=d["c"]
    issues=[]
    observations={}
    support={} if terminals_only else mechanical(d,p)
    if support.get("clustered"):issues.append("support_distribution")
    minimum,maximum=limits(c)
    for r in ports(d):
        item=d["items"][r]
        if is_terminal(item):
            v,basis=profile(item)
        elif terminals_only:
            continue
        else:
            v=axis(item)
            basis="opposite USB data pad row" if v else "no lateral mating vector"
        if not v:
            observations[r]=dict(status="UNVERIFIED",reason=basis)
            continue
        face=SIDES[rotate(*v,p["poses"][r][2])]
        l,t,u,b=boxes[r]
        distance,channel=dict(left=(l,[0,t,l,b]),right=(w-u,[u,t,w,b]),
            top=(t,[l,0,u,t]),bottom=(h-b,[l,b,u,h]))[face]
        blockers=sorted(k for k,box in boxes.items() if k!=r and overlap(channel,box))
        blockers.extend("keepout-"+str(i) for i,box in enumerate(c["keepouts"]) if overlap(channel,box))
        ok=minimum<=distance<=maximum and c["sides"].get(r,face)==face
        if not ok:issues.append("mouth_direction:"+r)
        if blockers:issues.append("insertion_blocked:"+r)
        observations[r]=dict(status="PASS_2D" if ok and not blockers else "FAIL",face=face,
            basis=basis,gap_nm=distance,channel_nm=channel,blockers=blockers,
            gap_limits_nm=[minimum,maximum],requested_side=c["sides"].get(r))
    return dict(ports=observations,errors=issues,support_pct=support.get("support_pct"),
                enclosure_and_height="UNVERIFIED")

def has_terminals(d):
    return any(is_terminal(it) for it in d["items"].values())


def access_report(d,p):
    if d.get("exploration_version")==26:
        return inspect(d,p)
    if has_terminals(d):
        return inspect(d,p,terminals_only=True)


def terminal_rows(d,p,readback=None):
    """Recheck sealed jobs, including ones accepted before the wire-entry gate."""
    if not has_terminals(d):
        return {}
    if readback is not None:
        actual=readback["items"]
        if (set(actual)!=set(d["items"]) or set(actual)!=set(p["poses"]) or
            any(it["pose"]!=p["poses"][r] or it["fp"]!=d["items"][r]["fp"] or
                it["layer"]!="F.Cu" for r,it in actual.items())):
            raise ValueError("WIRE_ENTRY: component readback mismatch")
        p=dict(size=p["size"],poses={r:it["pose"] for r,it in actual.items()})
    return inspect(d,p,terminals_only=True)["ports"]


def require_terminals(d,p,readback=None):
    rows=terminal_rows(d,p,readback)
    failed=[f"{ref} {v['face']} gap={v['gap_nm']/1e6:g}mm blockers={v['blockers']} requested={v['requested_side']}"
            for ref,v in rows.items() if v["status"]=="FAIL"]
    if failed:
        raise ValueError("WIRE_ENTRY: "+" | ".join(failed))
    return rows
