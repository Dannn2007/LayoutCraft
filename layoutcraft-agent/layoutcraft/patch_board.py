"""KiCad Python worker for frozen-board single-net routing (mm, two copper layers)."""
import json
import sys
from pathlib import Path

import pcbnew as k

LAYERS = (k.F_Cu, k.B_Cu)


def point(q):
    return [x / 1e6 for x in q]


def polygons(s):
    def ring(r):
        return [point(r.CPoint(i)) for i in range(r.PointCount())]
    return [[ring(s.COutline(i))] + [ring(s.CHole(i, j)) for j in range(s.HoleCount(i))]
            for i in range(s.OutlineCount())]


def pad_name(p):
    return p.GetParentFootprint().GetReference() + "." + p.GetNumber()


def refill(b):
    k.ZONE_FILLER(b).Fill(b.Zones())
    b.BuildConnectivity()


def facts(b, net, geometry=False, incremental=False):
    """Physical pads underneath one logical pin can still be on different islands."""
    conn = b.GetConnectivity()
    pads = [p for fp in b.GetFootprints() for p in fp.Pads()]
    groups, members, pours = {}, {}, {}
    roots = {}
    for p in pads:
        n = p.GetNetname()
        if not n or not p.GetNumber():
            continue
        connected = list(conn.GetConnectedItems(p))
        linked = [q for q in connected
                  if isinstance(q, k.PAD) and q.GetNumber() and q.GetNetname() == n]
        logical = sorted({pad_name(q) for q in linked} | {pad_name(p)})
        groups.setdefault(n, {}).setdefault(pad_name(p), []).append(logical)
        members.setdefault(n, {})[p.m_Uuid.AsString()] = sorted(
            {q.m_Uuid.AsString() for q in linked} | {p.m_Uuid.AsString()})
        if incremental:
            root = members[n][p.m_Uuid.AsString()][0]
            roots[p.m_Uuid.AsString()] = root
            for q in connected:
                if isinstance(q, k.PCB_TRACK) and q.GetNetname() == n:
                    roots[q.m_Uuid.AsString()] = root
    zones = []
    for z in b.Zones():
        if z.GetIsRuleArea():
            raise ValueError("Custom rule areas require a separate routing policy")
        for i, layer in enumerate(LAYERS):
            if not z.IsOnLayer(layer):
                continue
            shape = polygons(z.GetFilledPolysList(layer))
            n = z.GetNetname()
            pours.setdefault(n, []).append([i, shape])
            if geometry:
                zones.append([n, i, shape, z.GetLocalClearance()/1e6, z.GetMinThickness()/1e6])
    result = dict(groups=groups, physical=members, pours=pours, route=extract(b, net))
    if not geometry:
        return result
    outline = k.SHAPE_POLY_SET()
    if not b.GetBoardPolygonOutlines(outline, False):
        raise ValueError("Missing closed outline")
    items, anchors = [], []
    for o in list(b.GetTracks()) + pads + [d for d in b.GetDrawings() if d.GetLayer() in LAYERS]:
        start = len(items)
        n = o.GetNetname() if hasattr(o, "GetNetname") else ""
        pad, via = isinstance(o, k.PAD), isinstance(o, k.PCB_VIA)
        ref = pad_name(o) if pad else ""
        if via:
            items.append(["drill", -1, n, ref, [point(o.GetPosition()), o.GetDrillValue()/2e6]])
        if pad and max(o.GetDrillSize()):
            hole = k.SHAPE_POLY_SET()
            o.TransformHoleToPolygon(hole, 0, 1000, k.ERROR_OUTSIDE)
            items.append(["hole", -1, n, ref, polygons(hole)])
        for i, layer in enumerate(LAYERS):
            if o.IsOnLayer(layer):
                g = k.SHAPE_POLY_SET()
                o.TransformShapeToPolygon(g, layer, 0, 1000, k.ERROR_OUTSIDE)
                items.append(["pad" if pad else "via" if via else "copper", i, n, ref, polygons(g)])
        if incremental:
            uid = o.m_Uuid.AsString()
            ends = ([point(o.GetStart()), point(o.GetEnd())] if isinstance(o, k.PCB_TRACK)
                    else [point(o.GetPosition())] if pad else [])
            anchors.extend([[roots.get(uid), ends, uid]] * (len(items)-start))
    if incremental:
        result["anchors"] = anchors
    result.update(items=items, outline=polygons(outline), zones=zones)
    return result


def extract(b, net):
    result = []
    for t in b.GetTracks():
        if t.GetNetname() != net:
            continue
        via = isinstance(t, k.PCB_VIA)
        if isinstance(t, k.PCB_ARC):
            raise ValueError("Target arcs unsupported")
        result.append([2 if via else LAYERS.index(t.GetLayer()), point(t.GetStart()),
                       point(t.GetEnd()), (t.GetWidth(k.F_Cu) if via else t.GetWidth()) / 1e6,
                       t.GetDrillValue()/1e6 if via else 0])
    return result


def place(b, net, route):
    def vec(p):
        return k.VECTOR2I(*(round(c*1e6) for c in p))
    for layer, u, v, width, drill in route:
        if layer == 2:
            t = k.PCB_VIA(b)
            t.SetPosition(vec(u))
            t.SetLayerPair(*LAYERS)
            t.SetViaType(k.VIATYPE_THROUGH)
            t.SetDrill(round(drill*1e6))
        else:
            t = k.PCB_TRACK(b)
            t.SetLayer(LAYERS[layer])
            t.SetStart(vec(u))
            t.SetEnd(vec(v))
        t.SetNet(b.FindNet(net))
        t.SetWidth(round(width*1e6))
        b.Add(t)


def main(req):
    b = k.LoadBoard(req["pcb"])
    net, op = req["net"], req["op"]
    if not b or b.GetCopperLayerCount() != 2 or (op not in ("islands","append") and b.FindNet(net) is None):
        raise ValueError("Expected a two-layer PCB and a known target")
    if op == "islands":
        from unified.clearance import local_mm
        refill(b)
        state = facts(b, "", True, True)
        state.update(clearances={}, footprints={}, inner_pads=[], tracks={})
        for f in b.GetFootprints():
            name = f.GetReference()
            if name in state["footprints"]:
                raise ValueError("Ambiguous reference: "+name)
            state["footprints"][name] = [point(f.GetPosition()), f.GetOrientationDegrees()]
            for p in f.Pads():
                key = pad_name(p)
                state["clearances"][key] = max(local_mm(p), state["clearances"].get(key, 0))
                if p.IsOnLayer(k.F_Cu):
                    g = k.SHAPE_POLY_SET()
                    p.TransformShapeToPolygon(g, k.F_Cu, 0, 1000, k.ERROR_INSIDE)
                    state["inner_pads"].append([p.GetNetname(),key,polygons(g)])
            for drawing in f.GraphicalItems():
                if drawing.GetLayer() in LAYERS:
                    g = k.SHAPE_POLY_SET()
                    drawing.TransformShapeToPolygon(g, drawing.GetLayer(), 0, 1000, k.ERROR_OUTSIDE)
                    state["items"].append(["graphic", LAYERS.index(drawing.GetLayer()), "", "", polygons(g)])
                    state["anchors"].append([None, [], drawing.m_Uuid.AsString()])
        for t in b.GetTracks():
            if isinstance(t, k.PCB_ARC):
                continue  # Still frozen by the serialized board comparison.
            via = isinstance(t, k.PCB_VIA)
            state["tracks"][t.m_Uuid.AsString()] = [t.GetNetname(), 2 if via else LAYERS.index(t.GetLayer()),
                point(t.GetStart()), point(t.GetEnd()), (t.GetWidth(k.F_Cu) if via else t.GetWidth())/1e6,
                t.GetDrillValue()/1e6 if via else 0]
        return state
    if op == "append":
        for name, rows in req["routes"].items():
            if not name or not b.FindNet(name):
                raise ValueError("Missing net")
            place(b, name, rows)
        refill(b)
        if not k.SaveBoard(req["file"], b):
            raise ValueError("KiCad save failed")
        return True
    if op == "dsn":
        if not k.ExportSpecctraDSN(b, req["file"]):
            raise ValueError("DSN export failed")
        return True
    if op == "ses":
        if not k.ImportSpecctraSES(b, req["file"]):
            raise ValueError("SES import failed")
        return extract(b, net)
    if op == "apply":
        place(b, net, req["route"])
        refill(b)
        k.SaveBoard(req["file"], b)
        if not Path(req["file"]).is_file():
            raise ValueError("Missing output board")
        return True
    if op not in ("inspect", "read"):
        raise ValueError(op)
    refill(b)
    return facts(b, net, op == "inspect")


if __name__ == "__main__":
    print(json.dumps(main(json.load(sys.stdin)), ensure_ascii=False, separators=(",", ":")))
