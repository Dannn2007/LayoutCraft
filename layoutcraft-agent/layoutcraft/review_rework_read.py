"""KiCad subprocess for read-only, post-refill terminal connectivity."""
import json
from collections import defaultdict
import sys


def read(pcb):
    import pcbnew as k
    board = k.LoadBoard(str(pcb))
    k.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    parts, poses, groups, tracks, zones = {}, {}, {}, defaultdict(list), defaultdict(int)
    edges = []
    for d in board.GetDrawings():
        if d.GetLayer() == k.Edge_Cuts:
            mid = list(d.GetArcMid()) if d.GetShape() == k.SHAPE_T_ARC else []
            edges.append([int(d.GetShape()), list(d.GetStart()), list(d.GetEnd()), mid])
    def label(p):
        return p.GetParentFootprint().GetReference() + "." + p.GetNumber()
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        if ref in parts:
            raise ValueError("duplicate reference")
        poses[ref] = [*fp.GetPosition(), fp.GetOrientationDegrees(), fp.GetLayerName()]
        parts[ref] = [fp.GetValue(), fp.GetFPIDAsString(), bool(fp.IsDNP()),
                      sorted([p.GetNumber(), p.GetNetname(), *p.GetSize(), *p.GetDrillSize(),
                              int(p.GetShape())] for p in fp.Pads())]
        for p in fp.Pads():
            net = p.GetNetname()
            if not net or not p.GetNumber():
                continue
            pin = label(p)
            links = {label(q) for q in conn.GetConnectedItems(p)
                     if isinstance(q, k.PAD) and q.GetNetname() == net and q.GetNumber()}
            # A repeated logical number must not bridge two physical islands.
            group = groups.setdefault(net, {})
            group.setdefault(pin, []).append(sorted(links | {pin}))
    for z in board.Zones():
        if not z.GetIsRuleArea():
            zones[z.GetNetname()] += 1
    for t in board.GetTracks():
        if not isinstance(t, k.PCB_VIA):
            tracks[t.GetNetname()].append(t.GetWidth())
    return dict(contract=[board.GetCopperLayerCount(), sorted(edges), parts], poses=poses,
                groups=groups, zones=dict(zones), min_width_um={n:min(v)/1000 for n,v in tracks.items()})


if __name__ == "__main__":
    print(json.dumps(read(sys.argv[1])))
