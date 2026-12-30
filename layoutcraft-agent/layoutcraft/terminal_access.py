"""Local wire-entry axes, in KiCad top-view coordinates. Never infer a mouth from pad order."""
from .geometry import rotate
from .project import MM

SIDES = {(0, 1): "bottom", (1, 0): "right", (0, -1): "top", (-1, 0): "left"}
# Full library ID -> (unrotated entry vector, pin pitch in nm, pole count, evidence).
PROFILES = {
    "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal":
        ((0, 1), 5080000, 2, "KiCad MKDS-1,5-2-5.08 STEP wire openings"),
    "TerminalBlock:TerminalBlock_MaiXu_MX126-5.0-03P_1x03_P5.00mm":
        ((0, 1), 5000000, 3, "MX126-5.0-03P C5188435 mechanical drawing and KiCad front"),
}


def is_terminal(item):
    fp = item.get("fp", "").lower()
    return any(name.startswith(("terminalblock", "screw_terminal", "screwterminal", "bornier"))
               for name in fp.split(":"))


def profile(item):
    row = PROFILES.get(item.get("fp"))
    if row:
        vector, pitch, count, basis = row
        # A local replacement or an incomplete import can reuse the same name.
        pads = item.get("pads", [])
        if len(pads) == count and {(p.get("pin"), p.get("x"), p.get("y")) for p in pads} == {
                (str(i+1), i*pitch, 0) for i in range(count)}:
            return vector, basis
    return None, "no verified wire-entry profile for this footprint and pad geometry"


def facing(item, angle):
    vector, _ = profile(item)
    return SIDES[rotate(*vector, angle)] if vector else None


def limits(contract):
    return [contract["edge"], contract["edge"] + MM]
