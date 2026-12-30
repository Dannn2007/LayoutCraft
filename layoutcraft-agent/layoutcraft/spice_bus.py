"""Schematic-bound DC-link charge bench, deliberately independent of layout scoring."""
import math
import re
from . import spice
from .project import digest, save

LIMIT = ("Assumed NET current into parallel DC link capacitors after source/load/clamp currents. "
         "No drive model, ESR/ESL, voltage derating curve, switching overshoot or safety rating.")


def capacitor_bank(items, hi, lo):
    if not all(isinstance(n,str) and n for n in (hi,lo)) or hi==lo:
        raise ValueError("Choose distinct bus nets")
    result = {}
    for ref,c in items.items():
        if (not re.fullmatch(r"C[0-9]+[a-zA-Z]*",ref) or c.get("dnp") or
                set(c["pins"].values())!={hi,lo} or len(c["pins"])!=2):
            continue
        m = re.fullmatch(r"\s*(\d*\.?\d+)\s*([pnuµμm])[Ff]?(?:\s+\d+(?:\.\d+)?\s*[Vv])?\s*",c["value"])
        if not m or c.get("excluded_bom"):
            raise ValueError("Unresolved bus capacitance or population")
        uf = float(m[1])*{"p":1e-6,"n":1e-3,"u":1,"μ":1,"µ":1,"m":1000}[m[2]]
        if not 1e-6<=uf<=1e6:
            raise ValueError("Unsupported capacitance")
        result[ref]=uf
    if not result:
        raise ValueError("No directly connected capacitor bank")
    return result


def from_review(schematic):
    return {c["reference"]:dict(pins=c.get("pin_nets",{}),value=c["value"],dnp=c.get("dnp"),
               excluded_bom=not c.get("in_bom")) for c in schematic["components"]}


def bench(items,case,source,directory):
    limits = dict(voltage_v=(.1,100),current_a=(.001,500),pulse_us=(.1,100000),cap_fraction=(.01,1))
    if not isinstance(case,dict) or set(case)!=(set(limits)|{"positive_net","negative_net"}):
        raise ValueError("Use positive_net, negative_net, voltage_v, current_a, pulse_us, cap_fraction")
    for k,(lo,hi) in limits.items():
        if type(case[k]) not in (int,float) or not lo<=case[k]<=hi:
            raise ValueError("Unsupported "+k)
    record = dict(status="UNVERIFIED",case=case,source=source,scope="schematic_charge_only",
                  limits=LIMIT,layout_comparison=False,hardware="UNVERIFIED",engine=spice.engine())
    try:
        bank = capacitor_bank(items,case["positive_net"],case["negative_net"])
        nominal = math.fsum(bank.values())
        effective = nominal*case["cap_fraction"]
        values,proof=spice.regeneration(case["voltage_v"],case["current_a"],case["pulse_us"],effective,record["engine"])
    except (ValueError,OSError) as exc:
        return dict(record,reason=str(exc)[:140] if isinstance(exc,ValueError) else "Simulation unavailable")
    record.update(status="COMPUTED",capacitors=len(bank),nominal_uf=nominal,effective_uf=effective,**values)
    data=dict(result=record,capacitors_uf=bank,trace=proof)
    token=digest(data)
    directory.mkdir(parents=True,exist_ok=True)
    save(directory/(token+".json"),data)
    return dict(record,evidence=token)
