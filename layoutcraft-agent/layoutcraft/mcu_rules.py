"""Project hard rules. All distances are in KiCad nanometres."""
import re
from .geometry import transform
from .project import nm

BODY = "MCU-BODY-NO-VIA"
CLOCK = "MCU-XTAL-ONE-FACE"


def body_rect(item):
    """Local to the footprint anchor. Prefer explicit bounds for offset packages."""
    if "body_box_nm" in item:
        x, y, u, v = item["body_box_nm"]
        if x >= u or y >= v:
            raise ValueError("Invalid MCU body bounds")
        return [x, y, u, v], "body_box_nm"
    # These KiCad package families have a centred body and a size in the name.
    name = item.get("fp", "").split(":")[-1]
    match = re.match(r"[^_]*(?:QFP|QFN|BGA|SOIC|SSOP)[^_]*_(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm(?:_|$)", name, re.I)
    if match:
        x, y = (nm(float(v)/2) for v in match.groups())
        if min(x, y) > 0:
            return [-x, -y, x, y], "package_mm"
    # Keep unknown footprints protected until their body drawing is supplied.
    if item.get("bbox"):
        return list(item["bbox"]), "conservative_footprint"
    raise ValueError("Missing MCU body geometry for "+name)


def identify(d):
    items = d.get("items", {})
    bodies, pairs = {}, []
    crystal = {r for r, it in items.items() if
               re.search(r"crystal|quartz", it.get("fp", "")+" "+it.get("description", ""), re.I)}
    for ref, item in sorted(items.items()):
        if not (re.search(r"\b(?:MCU|microcontroller)\b", item.get("description", ""), re.I)
                or re.match(r"(?:STM32|STM8|ATMEGA|ATTINY|RP2040|RP2350|ESP32|MSP430|NRF52)", item.get("value", ""), re.I)
                or item.get("role", "").lower() == "mcu"):
            continue
        bounds, basis = body_rect(item)
        bodies[ref] = dict(box=bounds, basis=basis)
        nets = set(item.get("pins", {}).values())
        for other in sorted(crystal - {ref}):
            shared = nets.intersection(items[other].get("pins", {}).values())
            signals = sorted(n for n in shared if n and not re.fullmatch(
                r"(?:[ADP]?GND|VSS[A-Z]*|0|VCC|VDD|\+.*)", n.split("/")[-1], re.I))
            if signals:
                pairs.append(dict(mcu=ref, crystal=other, nets=signals))
    return dict(bodies=bodies, pairs=pairs, version=1)


def bind(d):
    rules = identify(d)
    if not rules["bodies"]:
        d.pop("mcu_rules", None)
        return
    d["mcu_rules"] = rules
    # LayoutCraft places components on F.Cu. Never relax another layer constraint.
    for pair in rules["pairs"]:
        for net in pair["nets"]:
            p = d["policy"][net]
            if (p["layers"] is not None and "F.Cu" not in p["layers"]) or net in d["c"]["planes"]:
                raise ValueError(CLOCK+" incompatible layer constraint: "+net)
            p.update(layers=["F.Cu"], via_allowed=False, max_vias=0)


def regions(d, candidate):
    for ref, body in d.get("mcu_rules", {}).get("bodies", {}).items():
        yield ref, transform(body["box"], candidate["poses"][ref])


def audit(d, board):
    """Re-derive from source items and measured copper, never from a router verdict."""
    rules = identify(d)
    parts = {t["ref"]: t for t in board["parts"]}
    issues, bodies, paths = [], {}, []
    aliases = d.get("net_aliases", {})
    for r, spec in rules["bodies"].items():
        m = parts.get(r)
        if not m or m["angle"] % 90:
            issues.append(dict(id=BODY, ref=r, reason="missing or unsupported pose"))
            continue
        x, y, u, v = transform(spec["box"], [*m["at"], m["angle"] % 360])
        bodies[r] = dict(box_nm=[x,y,u,v], basis=spec["basis"])
        for via in board["vias"]:
            i, j = via["at"]
            diameter = max([via["width"], *via.get("widths", {}).values()])
            # Exact disk vs rectangle, including tangency and the rounded corners.
            if 4*(max(x-i, 0, i-u)**2 + max(y-j, 0, j-v)**2) <= diameter**2:
                issues.append(dict(id=BODY, ref=r, net=via["net"], at_nm=[i,j], diameter_nm=diameter))
    for pair in rules["pairs"]:
        a, b = pair["mcu"], pair["crystal"]
        face = parts.get(a, {}).get("layer")
        if face not in ("F.Cu","B.Cu") or parts.get(b, {}).get("layer") != face:
            issues.append(dict(id=CLOCK, ref=a, crystal=b, reason="component faces differ or missing"))
        for net in pair["nets"]:
            name = aliases.get(net, net)
            layers = {t["layer"] for t in board["tracks"] if t["net"] == name}
            zones = {z["layer"] for z in board.get("planes", []) if z["net"] == name}
            vias = [v["at"] for v in board["vias"] if v["net"] == name]
            row = dict(ref=a, crystal=b, net=net, face=face, tracks_on=sorted(layers),
                       planes_on=sorted(zones), vias_nm=vias)
            paths.append(row)
            if layers != {face} or zones - {face} or vias:
                issues.append(dict(id=CLOCK, **row))
    return dict(status="FAIL" if issues else ("PASS" if rules["bodies"] else "N/A"),
                bodies=bodies, paths=paths, violations=issues)
