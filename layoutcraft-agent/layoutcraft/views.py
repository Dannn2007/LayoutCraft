"""Compact text-only observations. The numeric index is authoritative."""
from collections import defaultdict
from math import ceil
from .geometry import transform,pads,feasible,mst,MM
from .project import digest

def spatial(d,p,refs=(),net=None,zoom=1,pin=None,mobile=None,copper=None,layer=0):
    w,h=p["size"]
    poses=p["poses"]
    focus=set(refs)
    if net:
        focus.update(r for r,_ in d["nets"][net])
    pp=list(pads(d,poses))
    boxes={r:transform(d["items"][r]["bbox"],pose) for r,pose in poses.items()}
    if focus-set(poses): raise ValueError("Unknown focus")
    selected=[q for q in pp if not focus or q["ref"] in focus]
    if pin:
        selected=[q for q in selected if q["pin"]==pin]
        if not selected: raise ValueError("Unknown pad")
    dx=[2*MM,MM,400000,150000,100000][zoom]
    cols,rows=[(40,20),(40,30),(40,30),(40,25),(40,25)][zoom]
    if zoom<2:
        dx=max(dx,ceil(w/cols),ceil(h/(rows*2)))
    if zoom>=3 and selected:
        dims=[min(q["bbox"][2]-q["bbox"][0],q["bbox"][3]-q["bbox"][1]) for q in selected]
        dx=max(20000,min(dx,min(dims)//3))
    dy=dx*2
    cols,rows=min(cols,ceil(w/dx)),min(rows,ceil(h/dy))
    cx,cy=w//2,h//2
    if focus and zoom>=2:
        cx=sum(poses[r][0] for r in focus)//len(focus)
        cy=sum(poses[r][1] for r in focus)//len(focus)
    if pin: cx,cy=selected[0]["x"],selected[0]["y"]
    ox=max(0,min(cx-cols*dx//2,w-cols*dx))
    oy=max(0,min(cy-rows*dy//2,h-rows*dy))
    grid=[list("."*cols) for _ in range(rows)]
    def loc(x,y):
        return (x-ox)//dx,(y-oy)//dy
    def push(x,y,s):
        i,j=loc(x,y)
        if 0<=i<cols and 0<=j<rows: grid[j][i]=s
    def fill(b,s):
        i,j=loc(*b[:2]); u,v=loc(*b[2:])
        for y in range(max(0,j),min(v+1,rows)):
            for x in range(max(0,i),min(u+1,cols)):
                grid[y][x]=s
    def line(a,b,s):
        m=max(1,abs(a[0]-b[0])//dx,abs(a[1]-b[1])//dy)
        for i in range(m+1):
            push(a[0]+(b[0]-a[0])*i//m,a[1]+(b[1]-a[1])*i//m,s)
    if mobile:
        for j,row in enumerate(grid):
            for i in range(cols):
                b=transform(d["items"][mobile]["bbox"],[ox+i*dx,oy+j*dy,poses[mobile][2]])
                if mobile not in d["c"]["fixed"] and not feasible(d["c"],p["size"],mobile,b,boxes):
                    row[i]="+"
    if layer==2:
        if not d["c"]["planes"]: raise ValueError("No plane layer")
        fill([0,0,w,h],"~")
    if layer==0:
        for r,b in boxes.items():
            if r!=mobile: fill(b,"," if focus and r not in focus else r[0] if r[0].isascii() else "?")
    for b in d["c"]["keepouts"]: fill(b,"#")
    if copper is not None:
        for name,z,a,b,width in copper["tracks"]:
            if layer==z: line(a,b,"=" if net is None or net==name else ",")
        for name,xy in copper["vias"]: push(*xy,"V")
    elif net:
        for a,b in mst([(q["x"],q["y"]) for q in pp if q["net"]==net]): line(a,b,":")
    index=[]
    collisions=defaultdict(list)
    for q in pp:
        if layer and not q["through"]: continue
        i,j=loc(q["x"],q["y"])
        if not (0<=i<cols and 0<=j<rows): continue
        key=q["ref"]+"."+q["pin"]
        hot=(not focus or q["ref"] in focus) and (not net or net==q["net"])
        collisions[i,j].append(key)
        if zoom>=2 or net:
            grid[j][i]="@" if len(collisions[i,j])>1 else "*" if hot else ","
        if hot and (zoom>=2 or net):
            index.append(dict(pad=key,net=q["net"],ij=[i,j],xy_nm=[q["x"],q["y"]],bbox_nm=q["bbox"]))
    out=dict(zoom="Z"+str(zoom),layer=["F.Cu","B.Cu","In1.Cu"][layer],origin_nm=[ox,oy],cell_nm=[dx,dy],
             axes="+x right, +y down, zero based",window_cells=[cols,rows],
             legend="ref initial=body ,=other #=keepout :=airwire ==track V=via *=pad @=overlap +=possible origin",
             ascii_map="\n".join(f"{j:02} "+''.join(row) for j,row in enumerate(grid)),
             index=index,components={r:{"pose_nm_deg":poses[r],"bbox_nm":boxes[r]} for r in sorted(poses)
                                   if (not focus or r in focus) and zoom>0})
    out["legend"]+=" ~=planned inner plane"
    out["x_ticks_mm"]={str(i):round((ox+dx*i)/MM,5) for i in range(0,cols,5)}
    out["map_hash"]=digest(out)
    out["view_hash"]=out["map_hash"]
    return out

def facts(d):
    from .rulebook import public_constraints
    return {"active_rules":public_constraints(d),"parts":{r:{k:t[k] for k in ("fp","value","pins","functions","bbox")}
                     for r,t in d["items"].items()}, "nets":d["nets"],
            "contract":d["c"], "units":"integer nm, XY origin at top left; Y increases down"}

def review_bundle(d,p,stage,copper=None):
    # Construct anew, never forward an A message, ranking, tool history or plan.
    evidence={"net:"+k:v for k,v in d["nets"].items()}
    evidence.update({"part:"+r:{"fp":it["fp"],"value":it["value"],"pins":it["pins"],
                                 "functions":it["functions"],"pose":p["poses"][r]}
                     for r,it in d["items"].items()})
    evidence.update({"measure:"+k:v for k,v in p["nets"].items()})
    c=d["c"]
    evidence["outline"]=p["size"]
    evidence["layout"]=spatial(d,p,zoom=1,copper=copper)
    evidence["pads"]=[[q["ref"],q["pin"],q["net"],q["x"],q["y"]] for q in pads(d,p["poses"])]
    return {"stage":stage,"units":"nm. +Y down","objectives":c["objectives"],
            "constraints":{k:c[k] for k in ("fixed","sides","keepouts","limits","critical","roles","near")},
            "evidence":evidence}
