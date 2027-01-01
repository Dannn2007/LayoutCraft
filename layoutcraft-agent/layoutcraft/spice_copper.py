"""Two-terminal sheet model of the actual refilled PCB, including optional ground transfer."""
import math
import re

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve

from .power_metrics import Metal, Network, STEP, MM
from .spice import Unverified

DEFAULTS = dict(esr_mohm=30., esl_nh=1., source_mohm=100., source_nh=20., copper_um=35.)
RANGES = dict(voltage_v=(.1,100), step_ma=(.1,50000), rise_ns=(2,10000),
              esr_mohm=(.01,5000), esl_nh=(.01,100), source_mohm=(.1,5000),
              source_nh=(.1,2000), copper_um=(9,210))
REQUIRED = {"supply","return_pin","capacitor","voltage_v","step_ma","rise_ns"}
SLOPES = (.3,.8)  # nH per projected mm of conductor. Sensitivity scenarios only.


def pin(d, key):
    if not isinstance(key,str) or "." not in key:
        raise ValueError("Expected ref.pin")
    ref, num = key.rsplit(".",1)
    net = d["items"].get(ref,{}).get("pins",{}).get(num)
    if not net:
        raise ValueError("Missing or unconnected pin")
    return net


def normalize(d, probes, *, physical=False):
    if not isinstance(probes,list) or not 1 <= len(probes) <= 4:
        raise ValueError("Choose 1..4 load probes")
    out = []
    for raw in probes:
        if (not isinstance(raw,dict) or not REQUIRED <= set(raw)
                or set(raw)-REQUIRED-set(DEFAULTS)-{"sense_pair"}):
            raise ValueError("Expected supply, return_pin, capacitor, voltage_v, step_ma, rise_ns")
        for k,(low,high) in RANGES.items():
            v = raw.get(k,DEFAULTS.get(k))
            if type(v) not in (int,float) or not low <= v <= high:
                raise ValueError(f"{k} outside [{low}, {high}]")
        r = {**DEFAULTS, **raw}
        hi,lo = pin(d,r["supply"]),pin(d,r["return_pin"])
        if physical:
            from .review_terminals import validate_port
            validate_port(d,r["supply"],r["return_pin"])
        ref = r["capacitor"]
        if not isinstance(ref,str) or not re.fullmatch(r"C[0-9]+[a-zA-Z]*",ref):
            raise ValueError("Expected a capacitor reference")
        cap = d["items"].get(ref,{})
        pins = cap.get("pins",{})
        if (lo==hi or len(pins)!=2 or set(pins.values())!={lo,hi}
                or any(x.rsplit(".",1)[0]==ref for x in [r['supply'],r['return_pin']])):
            raise ValueError("Capacitor must bridge the two distinct port nets")
        match = re.fullmatch(r"\s*(\d*\.?\d+)\s*([pnuµμm])\s*[Ff]?\s*",cap["value"])
        if not match:
            raise ValueError("Unknown nominal capacitance, use explicit p/n/u/m units")
        farads = float(match[1])*{'p':1e-12,'n':1e-9,'u':1e-6,'μ':1e-6,'m':1e-3}[match[2].replace('µ','μ')]
        if not 1e-12 <= farads <= .1:
            raise ValueError("Unsupported capacitance")
        if "sense_pair" in r:
            pair = r["sense_pair"]
            if (not isinstance(pair,list) or len(pair)!=2 or pair[0]==pair[1]
                    or any(pin(d,v)!=lo for v in pair)):
                raise ValueError("sense_pair needs two distinct pins on the return net")
        ends = {net:ref+"."+k for k,net in pins.items()}
        out.append(dict(r, cap_f=farads, forward=[hi,ends[hi],r["supply"]],
                        return_leg=[lo,r["return_pin"],ends[lo]], assumed=sorted(DEFAULTS.keys()-raw.keys())))
    if physical:
        from .review_terminals import contacts
        from itertools import product
        expanded=[]
        for cfg in out:
            keys=sorted(set(cfg["forward"][1:]+cfg["return_leg"][1:]+cfg.get("sense_pair",[])))
            counts={key:len(contacts(d["items"][key.rsplit(".",1)[0]],key.rsplit(".",1)[1])) for key in keys}
            if not all(counts.values()) or math.prod(counts.values())>16:
                raise ValueError("Missing contact or more than 16 physical port cases")
            if max(counts.values())==1:
                expanded.append(cfg)
                continue
            for indices in product(*(range(n) for n in counts.values())):
                selected={key:[i,counts[key]] for key,i in zip(keys,indices) if counts[key]>1}
                expanded.append(dict(cfg,contacts=selected))
        return expanded
    return out


def unit_sheet(graph, a, b, sense):
    """Contract ideal plated barrels, solve 1 A from a to b. Four-neighbour cells only."""
    edges = graph.tocoo()
    short = edges.data < .1
    links = sparse.coo_matrix((np.ones(short.sum()),(edges.row[short],edges.col[short])),
                              shape=graph.shape).tocsr()
    n, idx = connected_components(links,directed=False)
    u,v = idx[edges.row[~short]],idx[edges.col[~short]]
    conductance = sparse.coo_matrix((np.ones(len(u)),(u,v)),shape=(n,n)).tocsr()
    a,b = idx[a],idx[b]
    nodes = [idx[j] for j in sense]
    _,labels = connected_components(conductance,directed=False)
    mask = labels==labels[b]
    if a==b or not all(mask[j] for j in [a,*nodes]) or mask.sum()>230000:
        raise Unverified("Ambiguous, disconnected or oversized copper component")
    mask[b] = False
    lap = sparse.csgraph.laplacian(conductance+conductance.T).tocsr()
    load = np.zeros(n)
    load[a],load[b] = 1.,-1.
    volts = np.zeros(n)
    volts[mask] = spsolve(lap[mask][:,mask],load[mask])
    if not np.isfinite(volts).all() or volts[a]<=0 or np.max(abs(lap@volts-load)) > 1e-6:
        raise Unverified("Copper solve residual")
    return float(volts[a]), (float(volts[nodes[0]]-volts[nodes[1]]) if nodes else None)


def leg(m, aliases, route, copper_um, sense=(), *, contacts=None):
    net,src,dst = route
    regions = [m.image(net,z)[0] for z in m.faces]
    bounds = [p.bounds for p in regions if not p.is_empty]
    if not bounds:
        raise Unverified("Missing copper on port net")
    window = tuple(int(op(vals)) for op,vals in zip((min,min,max,max),zip(*bounds)))
    def terminal(g, key):
        parts = key.rsplit(".",1)
        pads = m.pins[tuple(parts)]
        if contacts and key in contacts:
            index,expected=contacts[key]
            if len(pads)!=expected or any(p["net"]!=aliases.get(net,net) for p in pads):
                raise Unverified("Physical contact count/net mismatch")
            pads=[sorted(pads,key=lambda p:tuple(p["at"]))[index]]
        if len(pads)!=1 or pads[0]["net"]!=aliases.get(net,net):
            raise Unverified("PCB and schematic port mismatch or duplicate pad")
        pad = pads[0]
        for z in m.faces:
            if z in pad["shapes"] and (j:=g.point(z,pad["at"]))>=0:
                return j
        raise Unverified("Off-grid port")
    g = Network(m, net, window,diagonal=False)
    a,b = terminal(g,src),terminal(g,dst)
    squares,transfer = unit_sheet(g.graph,a,b,[terminal(g,k) for k in sense])
    del g
    diag = Network(m, net, window,diagonal=True)
    from scipy.sparse.csgraph import dijkstra
    mm = float(dijkstra(diag.graph,directed=False,indices=a)[b])*STEP/MM
    if not math.isfinite(mm) or mm<=0:
        raise Unverified("Missing projected path")
    sheet_mohm = 1.724e-8 * 1e9 / copper_um
    r = dict(net=net, start=src, end=dst, mm=round(mm,6), mohm=round(squares*sheet_mohm,7))
    if transfer is not None:
        r["ground_transfer_mohm"] = round(transfer*sheet_mohm,7)
    return r


def extract(m, aliases, c):
    x = leg(m,aliases,c["forward"],c["copper_um"],contacts=c.get("contacts"))
    y = leg(m,aliases,c["return_leg"],c["copper_um"],c.get("sense_pair",()),contacts=c.get("contacts"))
    return dict(forward=x, return_leg=y, series_mohm=round(x["mohm"]+y["mohm"],7),
                projected_mm=round(x["mm"]+y["mm"],6))
