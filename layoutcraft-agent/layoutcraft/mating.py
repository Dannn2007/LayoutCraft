"""Two-dimensional connector access. This cannot certify enclosure or mating fit."""
from .geometry import transform, rotate, overlap
from .protection import ports, mechanical
from .project import MM

SIDES={(0,1):"bottom",(1,0):"right",(0,-1):"top",(-1,0):"left"}

def axis(item):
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

def inspect(d,p):
    w,h=p["size"]
    boxes={r:transform(d["items"][r]["bbox"],q) for r,q in p["poses"].items()}
    c=d["c"]
    issues=[]
    observations={}
    support=mechanical(d,p)
    if support["clustered"]:issues.append("support_distribution")
    for r in ports(d):
        v=axis(d["items"][r])
        if not v:
            observations[r]=dict(status="UNVERIFIED",reason="no lateral mating vector")
            continue
        face=SIDES[rotate(*v,p["poses"][r][2])]
        l,t,u,b=boxes[r]
        distance,channel=dict(left=(l,[0,t,l,b]),right=(w-u,[u,t,w,b]),
            top=(t,[l,0,u,t]),bottom=(h-b,[l,b,u,h]))[face]
        blockers=sorted(k for k,box in boxes.items() if k!=r and overlap(channel,box))
        blockers.extend("keepout-"+str(i) for i,box in enumerate(c["keepouts"]) if overlap(channel,box))
        ok=c["edge"]<=distance<=c["edge"]+MM and c["sides"].get(r,face)==face
        if not ok:issues.append("mouth_direction:"+r)
        if blockers:issues.append("insertion_blocked:"+r)
        observations[r]=dict(status="PASS_2D" if ok and not blockers else "FAIL",face=face,
            basis="opposite USB data pad row",gap_nm=distance,channel_nm=channel,blockers=blockers)
    return dict(ports=observations,errors=issues,support_pct=support["support_pct"],
                enclosure_and_height="UNVERIFIED")
