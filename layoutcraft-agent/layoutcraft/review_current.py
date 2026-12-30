"""Evidence for prospective terminal pairs, independent of board identity or reviewer prose."""
from collections import defaultdict
from itertools import product
import math

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import factorized

from .power_metrics import Network, STEP, MM
from .rulebook import OFFSET
from . import review_terminals as pins
from .project import digest


def enabled(w):
    return getattr(w, "manifest", {}).get("phase6", {}).get("version", 1) >= 3


def control_on_return(d, key):
    ref, pin = key.rsplit(".", 1)
    item = d["items"][ref]
    return pins.role(item, pin) in ("signal","switch_candidate") and any(
        pins.role(item, j) in ("return","power_return") and n == item["pins"][pin]
        for j,n in item["pins"].items())


def validate(d, row):
    from .review_intent import pin
    amount = row.get("current_ma")
    if "current_ma" in row and (type(amount) not in (float,int) or not 0 < amount <= 50000):
        raise ValueError("current_ma must be a positive finite assumed branch current up to 50000")
    sense = row.get("sense")
    if "sense" in row:
        if (not isinstance(sense,list) or len(sense)!=2 or sense[0]==sense[1]
                or pin(d,sense[0])!=pin(d,sense[1]) or pin(d,sense[0]) not in row["nets"]):
            raise ValueError("sense must name two distinct contacts on one declared link net")
    # Signal straps may be checked for connectivity, never used for load injection.
    if amount or sense:
        for pair in row["links"]:
            for key in pair:
                if control_on_return(d,key):
                    raise ValueError(f"{key} is a control strap. Declare it separately, use functional returns for current.")


def _network(g, anchors, profile=False):
    """One sparse factorization per connected net. Contract ideal barrels only."""
    e=g.graph.tocoo()
    if g.graph.shape[0]>300000:
        raise ValueError("oversized sheet")
    tie=e.data<.1
    short=sparse.coo_matrix((np.ones(tie.sum()),(e.row[tie],e.col[tie])),shape=e.shape)
    count,idx=connected_components(short,directed=False)
    u,v=idx[e.row[~tie]],idx[e.col[~tie]]
    mat=sparse.coo_matrix((np.ones(len(u)),(u,v)),shape=(count,count)).tocsr()
    _,labels=connected_components(mat,directed=False)
    base=idx[anchors[0]]
    connected=labels==labels[base]
    # For v4 declared paths, use the existing 300k full-graph memory bound.
    # Preserve the lower historical connected limit for non-profiled calls.
    if not profile and connected.sum()>230000:
        raise ValueError("oversized connected sheet")
    free=connected.copy()
    free[base]=False
    lap=sparse.csgraph.laplacian(mat+mat.T).tocsr()
    solve=factorized(lap[free][:,free].tocsc())
    if profile:
        # Each non-barrel edge occurs once. Bin I²R by its midpoint on the actual layer.
        xy=np.empty((g.graph.shape[0],3),dtype=np.int32)
        layers=list(g.ids)
        for level,z in enumerate(layers):
            ids=g.ids[z]
            yy,xx=np.nonzero(ids>=0)
            xy[ids[yy,xx]]=np.column_stack((xx+g.x0,yy+g.y0,np.full(len(xx),level)))
        axy=xy[e.row[~tie]]
        grid=round(2*MM/STEP)
        # Network uses KiCad page coordinates. Align midpoints with the model's
        # placement origin before grouping, including tiles straddling an edge.
        midpoint2=axy[:,:2]+xy[e.col[~tie],:2]-2*round(OFFSET/STEP)
        cells=np.column_stack((axy[:,2],midpoint2//(2*grid)))
        tiles,group=np.unique(cells,axis=0,return_inverse=True)
        group=group.reshape(-1)
    def volts(i,j):
        a,b=idx[i],idx[j]
        if a==b or not (connected[a] and connected[b]):
            raise ValueError("disconnected or aliased terminal")
        rhs=np.zeros(count)
        rhs[a],rhs[b]=1.,-1.
        x=np.zeros(count)
        x[free]=solve(rhs[free])
        if not np.isfinite(x).all() or x[a]<=x[b] or np.max(np.abs(lap@x-rhs))>1e-6:
            raise ValueError("bad copper solve")
        def at(p):
            if not connected[idx[p]]:
                raise ValueError("sense outside component")
            return float(x[idx[p]])*(17.24/35)
        if profile:
            def loss_tiles():
                energy=np.bincount(group,weights=(x[u]-x[v])**2)
                total=energy.sum()
                if not np.isclose(total,x[a]-x[b],rtol=1e-6):
                    raise ValueError("Sheet energy mismatch")
                return [dict(layer=layers[int(tiles[k,0])],
                             center_mm=[int(y)*2+1 for y in tiles[k,1:]],
                             loss_pct=round(float(100*energy[k]/total),3))
                        for k in np.argsort(-energy,kind="stable")[:3] if energy[k]>0]
            at.loss_tiles=loss_tiles
        return at
    return volts


def measure(m,d,net,box,links,senses,focus=()):
    """Return worst per-pair mΩ and optional transfer mΩ, never silently drop bad contacts."""
    g=Network(m,net,box,diagonal=False)
    def nodes(key):
        ref,num=key.rsplit(".",1)
        ps=sorted(m.pins[ref,num],key=lambda p:tuple(p["at"]))
        if not ps or len(ps)!=len(pins.contacts(d["items"][ref],num)):
            return []
        out=[]
        for p in ps:
            if p["net"]!=d["net_aliases"].get(net,net):
                return []
            j=next((g.point(z,p["at"]) for z in m.faces if z in p["shapes"] and g.point(z,p["at"])>=0),-1)
            if j<0:return []
            out.append(j)
        return out
    active=[pair for pair in links if not any(control_on_return(d,k) for k in pair)]
    dest={k:nodes(k) for pair in active for k in pair}
    anchors=[x for arr in dest.values() for x in arr]
    if not anchors:return {}
    profile=any(pair in focus for pair in active)
    solve=_network(g,anchors,profile)
    monitors={}
    if profile and net in d.get("joint",{}).get("groups",{}).get("ground",[]):
        for ref,num in sorted(d["nets"][net])[:128]:
            key=ref+"."+num
            if not control_on_return(d,key):
                monitors[key]=nodes(key)
    out={}
    for a,b in active:
        probes=senses.get((a,b),[])
        ends=list(product(dest[a],dest[b]))
        if not 1<=len(ends)<=32:continue
        try:
            resist=[];transfer=defaultdict(list);worst=None
            for i,j in ends:
                at=solve(i,j)
                resist.append(round(at(i)-at(j),7))
                if (a,b) in focus and (worst is None or resist[-1]>worst[0]):
                    worst=resist[-1],at
                for pair in probes:
                    if any(d["items"][k.rsplit(".",1)[0]]["pins"][k.rsplit(".",1)[1]]!=net for k in pair):
                        continue
                    u,v=map(nodes,pair)
                    if not u or not v or len(u)*len(v)>32:continue
                    transfer[tuple(pair)].extend(round(abs(at(x)-at(y)),7) for x,y in product(u,v))
            out[a,b]=dict(max_mohm=max(resist),contacts_mohm=resist,
                          transfer=[dict(sense=list(key),abs_mohm=max(v)) for key,v in sorted(transfer.items()) if v])
            if worst is not None:
                probe=worst[1]
                out[a,b]["loss_tiles"]=probe.loss_tiles()
                # Other return pads are an exploratory screen, never a declared sense pair.
                potentials=[]
                for key,ids in monitors.items():
                    if key in (a,b) or not ids:continue
                    try:potentials.append((float(np.mean([probe(k) for k in ids])),key))
                    except ValueError:continue
                if len(potentials)>1:
                    hi,lo=max(potentials),min(potentials)
                    out[a,b]["return_span"]=dict(pair=[hi[1],lo[1]],mohm=round(hi[0]-lo[0],7),
                                                   observed=len(potentials))
        except (ValueError,IndexError):
            continue
    return out


def annotate(rows, rel, measured,d):
    for key,row in rows.items():
        cfg=rel.get(key,{})
        values=[]
        for a,b in row["links"]:
            leg=dict(start=a,end=b)
            if control_on_return(d,a) or control_on_return(d,b):
                leg["unverified"]="CONTROL_STRAP_NOT_RETURN"
            elif (a,b) in measured:
                leg.update(measured[a,b])
                leg["transfer"]=[dict(q) for q in leg["transfer"] if q["sense"]==cfg.get("sense")]
                if "current_ma" in cfg:
                    leg["drop_mv"]=round(leg["max_mohm"]*cfg["current_ma"]/1000,7)
                    leg["assumed_ma"]=cfg["current_ma"]
                    for q in leg["transfer"]:
                        q["abs_uv"]=round(q["abs_mohm"]*cfg["current_ma"],7)
            else:
                leg["unverified"]="NO_SHEET_SOLUTION"
            values.append(leg)
        row["sheet"]=values


def changes(old,new):
    out=[]
    for k,row in new.items():
        prev=old.get(k,{})
        if row.get("links")!=prev.get("links"):continue
        for x,y in zip(prev.get("sheet",[]),row.get("sheet",[])):
            pair=[y["start"],y["end"]]
            if pair!=[x["start"],x["end"]]:continue
            def record(a,b,metric,probe=None):
                if a is None or a==b:return
                out.append(dict(relation=k,pair=pair,metric=metric,before=a,after=b,
                                trend="unknown" if b is None else "up" if b>a else "down",
                                **({"sense":probe} if probe else {})))
            record(x.get("max_mohm"),y.get("max_mohm"),"max_mohm")
            for u in x.get("transfer",[]):
                v=next((p for p in y.get("transfer",[]) if p["sense"]==u["sense"]),{})
                record(u["abs_mohm"],v.get("abs_mohm"),"transfer_mohm",u["sense"])
    return out


def limits(brief,record):
    """Bind unresolved facts to the exact prospective terminals, regardless of free text."""
    goals={x["id"]:x for x in brief["checks"]}
    rows=[]
    for x in record["checks"]:
        if x["outcome"]=="MET":continue
        spec=goals[x["id"]]
        rows.append(dict(check=x,targets={k:spec[k] for k in ("a","b","ref","net") if k in spec}))
    sheet=record["circuit"]["measurements"]["rows"]
    missing=[]
    for key,rel in brief["circuit"]["relations"].items():
        legs=sheet[key].get("sheet",[])
        if "sense" in rel and not any(q["sense"]==rel["sense"] for v in legs for q in v.get("transfer",[])):
            missing.append(dict(relation=key,sense=rel["sense"]))
        for v in legs:
            if "unverified" in v and (v["unverified"]!="CONTROL_STRAP_NOT_RETURN" or "current_ma" in rel):
                missing.append(dict(relation=key,leg=v))
    return dict(unresolved=rows,missing=missing,board=record["circuit"]["measurements"]["board"],
                conditions=digest(brief["circuit"]["relations"]),rule="Unresolved facts cannot be waived or replaced by same-net endpoints.")



def highlights(sheet):
    def rank(x):
        return (x["trend"]=="unknown",not x["relation"].startswith("@"),x["trend"]=="up",
                abs((x["after"] or 0)-x["before"]))
    return {b:dict(changes=len(seq),adverse=sum(v["trend"]!="down" for v in seq),
                   examples=sorted(seq,key=rank,reverse=True)[:6]) for b,seq in sheet.items()}


def concise(record):
    """Return a short view, leaving the full sealed assessment unchanged."""
    c=record["circuit"]
    m=c["measurements"]
    own={k:v for k,v in m["rows"].items() if not k.startswith("@")}
    auto={k:v for k,v in m["rows"].items() if k.startswith("@")}
    budget={}
    if "strengths" in record.get("alternatives",{}):
        from .review_inherit import compact as shortlist
        record=dict(record,alternatives={**record["alternatives"],**shortlist(record["alternatives"])})
    if "affected_by_job" in c:
        from .review_impact import compact
        budget["impact"]=compact(c["impact"])
        if "challenge" in c:budget["challenge"]=c["challenge"]
    if "dc_paths" in c:
        from .review_tradeoffs import brief_paths
        budget["dc_paths"]=brief_paths(c["dc_paths"])
    return dict(record,circuit=dict(**budget,metric=c["metric"],model=c["sheet_model"],declared=own,
                                    inferred_count=len(auto),inferred_examples=dict(list(auto.items())[:3]),
                                    dc_changes=c["balanced_dc"] if "balanced_dc" in c else highlights(c["sheet_delta"]),review_order=c["review_order"],
                                    predictions=c["predictions"],affected_modules=c["affected_modules"],
                                    deltas={b:{k:x for k,x in v.items() if k in own} for b,v in c["deltas"].items()},
                                    flags=c["flags"],limits=c["limits"]))
