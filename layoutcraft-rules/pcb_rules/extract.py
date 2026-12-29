"""Runs only inside KiCad's Python interpreter. All geometry is from a working copy."""
import json
import sys
import pcbnew as p


def pt(v):
    return [v.x, v.y]


def ring(chain):
    return [pt(chain.CPoint(i)) for i in range(chain.PointCount())]


def polys(shape):
    return [[ring(shape.COutline(i))] +
            [ring(shape.CHole(i, j)) for j in range(shape.HoleCount(i))]
            for i in range(shape.OutlineCount())]


def extract(filename):
    b = p.LoadBoard(filename)
    if not b:
        raise ValueError("KiCad cannot read input")
    layers = [i for i in b.GetEnabledLayers().Seq() if p.IsCopperLayer(i)]
    names = {i: b.GetLayerName(i) for i in layers}
    pads, parts, tracks, vias, planes, keepouts = [], [], [], [], [], []
    outline = p.SHAPE_POLY_SET()
    closed = b.GetBoardPolygonOutlines(outline, False)
    for f in b.GetFootprints():
        f.BuildCourtyardCaches()
        ref = f.GetReference()
        face = f.GetLayer()
        courtyard = f.GetCourtyard(p.B_CrtYd if face == p.B_Cu else p.F_CrtYd)
        parts.append(dict(ref=ref, id=f.m_Uuid.AsString(), layer=names[face],
                          value=f.GetValue(), fp=f.GetFPIDAsString(), locked=f.IsLocked(),
                          at=pt(f.GetPosition()), angle=f.GetOrientationDegrees()%360,
                          polygons=polys(courtyard)))
        for pad in f.Pads():
            graphics = {}
            for layer in layers:
                if not pad.IsOnLayer(layer):
                    continue
                geom = p.SHAPE_POLY_SET()
                pad.TransformShapeToPolygon(geom, layer, 0, 1000, p.ERROR_INSIDE)
                graphics[names[layer]] = polys(geom)
            pads.append(dict(id=pad.m_Uuid.AsString(), ref=ref, pin=pad.GetNumber(),
                             net=pad.GetNetname(), at=pt(pad.GetPosition()), shapes=graphics,
                             drill=pt(pad.GetDrillSize()), smd=pad.GetAttribute()==p.PAD_ATTRIB_SMD))
    for t in b.GetTracks():
        width = min(t.GetWidth(i) for i in layers if t.IsOnLayer(i)) if isinstance(t,p.PCB_VIA) else t.GetWidth()
        row = dict(id=t.m_Uuid.AsString(), net=t.GetNetname(), width=width, locked=t.IsLocked())
        if isinstance(t,p.PCB_VIA):
            vias.append(dict(row, at=pt(t.GetPosition()), drill=t.GetDrillValue(),
                             widths={names[i]:t.GetWidth(i) for i in layers if t.IsOnLayer(i)},
                             layers=[names[i] for i in layers if t.IsOnLayer(i)]))
        else:
            arc = isinstance(t,p.PCB_ARC)
            tracks.append(dict(row, layer=names[t.GetLayer()], a=pt(t.GetStart()), b=pt(t.GetEnd()),
                               arc=arc, mid=pt(t.GetMid()) if arc else None, length=t.GetLength()))
    for zone in b.Zones():
        for i in layers:
            if not zone.IsOnLayer(i):
                continue
            if zone.GetIsRuleArea():
                keepouts.append(dict(id=zone.m_Uuid.AsString(),layer=names[i], tracks=zone.GetDoNotAllowTracks(),
                                     vias=zone.GetDoNotAllowVias(), polygons=polys(zone.Outline())))
            elif zone.HasFilledPolysForLayer(i):
                planes.append(dict(net=zone.GetNetname(),layer=names[i],
                                   polygons=polys(zone.GetFilledPolysList(i))))
    return dict(layers=list(names.values()), version=p.GetBuildVersion(), units="nm",
                outline=polys(outline) if closed else [], parts=parts, pads=pads,
                tracks=tracks, vias=vias, planes=planes, keepouts=keepouts)


if __name__ == "__main__":
    print(json.dumps(extract(sys.argv[1]), ensure_ascii=False))
