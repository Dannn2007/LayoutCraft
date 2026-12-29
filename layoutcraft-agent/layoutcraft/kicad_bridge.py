"""Isolated pcbnew adapter, run only in KiCad's bundled interpreter."""
import json
import sys
from pathlib import Path
import pcbnew as p

OFFSET = 90000000

def point(x, y):
    return p.VECTOR2I(OFFSET+x, OFFSET+y)

def xy(v):
    return [v.x - OFFSET, v.y - OFFSET]

def box(obj):
    return [obj.GetLeft(), obj.GetTop(), obj.GetRight(), obj.GetBottom()]

def load_fp(item, libroot):
    binding=item.get("land_binding",{})
    lib, name = binding.get("land",item["fp"]).split(":", 1)
    libroot=binding.get("root",libroot)
    if any(s in ("", ".", "..") or "/" in s or "\\" in s for s in (lib, name)):
        raise ValueError("Invalid footprint ID")
    directory = Path(libroot) / (lib + ".pretty")
    if not (directory / (name + ".kicad_mod")).is_file():
        raise ValueError("Missing footprint " + item["fp"])
    if binding:
        import hashlib
        fp_file=directory/(name+".kicad_mod")
        if fp_file.resolve()!=fp_file or hashlib.sha256(fp_file.read_bytes()).hexdigest()!=binding["sha256"]:
            raise ValueError("Library geometry changed")
    fp = p.FootprintLoad(str(directory), name)
    if not fp:
        raise ValueError("Cannot read " + item["fp"])
    if binding.get("rename"):
        labels=[pad.GetNumber() for pad in fp.Pads()]
        if sorted(labels)!=["1","2","3","4","SH","SH"]:raise ValueError("Shield pad mismatch")
        for pad in fp.Pads():
            if pad.GetNumber()=="SH":pad.SetNumber("5")
    fp.SetFPID(p.LIB_ID(*item["fp"].split(":",1)))
    fp.SetPosition(p.VECTOR2I(0,0))
    return fp

def copper(pad,layer):
    # Outward approximation is conservative for routing around curved pads.
    shape=p.SHAPE_POLY_SET()
    pad.TransformShapeToPolygon(shape,layer,0,1000,p.ERROR_OUTSIDE)
    def ring(chain):
        return [[chain.CPoint(j).x,chain.CPoint(j).y] for j in range(chain.PointCount())]
    return [[ring(shape.COutline(i))]+[ring(shape.CHole(i,j)) for j in range(shape.HoleCount(i))]
            for i in range(shape.OutlineCount())]

def describe(items, root):
    results = {}
    for item in items.values():
        if item["fp"] in results:
            continue
        fp = load_fp(item, root)
        pads = []
        for pad in fp.Pads():
            c = pad.GetCenter()
            shapes={str(z):copper(pad,l) for z,l in enumerate((p.F_Cu,p.B_Cu)) if pad.IsOnLayer(l)}
            stencil=(not shapes and not pad.GetNumber() and not pad.GetDrillSize().x and
                     not pad.GetDrillSize().y and pad.GetAttribute()!=p.PAD_ATTRIB_PTH and
                     bool(set(pad.GetLayerSet().Seq())) and
                     set(pad.GetLayerSet().Seq())<={p.F_Paste,p.B_Paste})
            pads.append(dict(paste_only=stencil,pin=pad.GetNumber(), x=c.x, y=c.y, shapes=shapes,
                             bbox=box(pad.GetBoundingBox()), through=bool(pad.IsOnLayer(p.B_Cu)),
                             plated=pad.GetAttribute()==p.PAD_ATTRIB_PTH))
        bounds=box(fp.GetBoundingBox(False))
        # Copper keepouts embedded in the library move and rotate with the part.
        # Use their conservative outer box, leaving KiCad in charge of exact DRC.
        areas=[]
        for zone in fp.Zones():
            if not zone.GetIsRuleArea():continue
            layers=[i for i,z in enumerate((p.F_Cu,p.B_Cu)) if zone.IsOnLayer(z)]
            if layers:
                areas.append(dict(box=box(zone.GetBoundingBox()),faces=layers,
                    tracks=bool(zone.GetDoNotAllowTracks()),vias=bool(zone.GetDoNotAllowVias())))
        for graphic in fp.GraphicalItems():
            if isinstance(graphic,p.PCB_TEXT) and graphic.GetLayer() in (p.F_SilkS,p.B_SilkS):
                x=box(graphic.GetBoundingBox())
                bounds=[fn(u,v) for u,v,fn in zip(bounds,x,(min,min,max,max))]
        results[item["fp"]] = {"pads":pads, "bbox":bounds}
        if areas:results[item["fp"]]["rule_areas"]=areas
    return results

def create(data, output):
    board = p.BOARD()
    board.SetCopperLayerCount(data.get("layers",2))
    nets = {}
    for name in sorted(data["nets"]):
        net = p.NETINFO_ITEM(board, name)
        board.Add(net)
        nets[name] = net
    for ref,item in sorted(data["items"].items()):
        fp = load_fp(item, data["libroot"])
        fp.SetReference(ref)
        fp.SetValue(item["value"])
        if "description" in item:fp.GetField(p.FIELD_T_DESCRIPTION).SetText(item["description"])
        if "dnp" in item:fp.SetDNP(item["dnp"])
        if "excluded_bom" in item:fp.SetExcludedFromBOM(item["excluded_bom"])
        if item.get("datasheet"):fp.GetField(p.FIELD_T_DATASHEET).SetText(item["datasheet"])
        for field,value in item.get("symbol_fields",{}).items():
            fp.SetField(field,value or " ")
            if not value:fp.GetField(field).SetText("")
            fp.GetField(field).SetVisible(False)
            fp.GetField(field).SetLayer(p.F_Fab)
        fp.SetPath(p.KIID_PATH(item["path"]))
        fp.SetLocked(ref in data["fixed"])
        # References remain editable in the fabrication layer.
        fp.Reference().SetLayer(p.F_Fab)
        x,y,ang = data["poses"][ref]
        fp.SetOrientationDegrees(ang)
        fp.SetPosition(point(x,y))
        board.Add(fp)
        for pad in fp.Pads():
            n = item["pins"].get(pad.GetNumber())
            if n:
                pad.SetNet(nets[n])
    w,h = data["size"]
    corners = [(0,0),(w,0),(w,h),(0,h),(0,0)]
    for a,b in zip(corners,corners[1:]):
        s = p.PCB_SHAPE(board)
        s.SetShape(p.SHAPE_T_SEGMENT)
        s.SetLayer(p.Edge_Cuts)
        s.SetWidth(50000)
        s.SetStart(point(*a))
        s.SetEnd(point(*b))
        board.Add(s)
    for net,layer,a,b,width in data["tracks"]:
        tr = p.PCB_TRACK(board)
        tr.SetStart(point(*a))
        tr.SetEnd(point(*b))
        tr.SetWidth(width)
        tr.SetLayer([p.F_Cu,p.B_Cu][layer])
        tr.SetNet(nets[net])
        board.Add(tr)
    for net,coord in data["vias"]:
        via = p.PCB_VIA(board)
        via.SetPosition(point(*coord))
        diameter,drill=data.get("via_nm",[700000,350000])
        via.SetWidth(diameter)
        via.SetDrill(drill)
        via.SetLayerPair(p.F_Cu,p.B_Cu)
        via.SetNet(nets[net])
        board.Add(via)
    for idx,n in enumerate(data.get("planes",[])):
        zone=p.ZONE(board)
        zone.SetLayer([p.In1_Cu,p.In2_Cu][idx])
        zone.SetNet(nets[n])
        zone.SetPadConnection(p.ZONE_CONNECTION_FULL)
        zone.SetLocalClearance(data["clearance"])
        zone.SetMinThickness(200000)
        margin=data["edge"]
        outer=p.VECTOR_VECTOR2I()
        for x,y in [(margin,margin),(w-margin,margin),(w-margin,h-margin),(margin,h-margin)]:
            outer.append(point(x,y))
        zone.AddPolygon(outer)
        for l,t,r,u in data["keepouts"]:
            if not (margin<l<r<w-margin and margin<t<u<h-margin):
                raise ValueError("Plane cutout must be internal")
            hole=zone.Outline().NewHole()
            for x,y in [(l,t),(l,u),(r,u),(r,t)]:
                zone.Outline().Append(point(x,y),0,hole)
        board.Add(zone)
    for local in data.get("local_zones",[]):
        zone=p.ZONE(board)
        zone.SetLayer({"F.Cu":p.F_Cu,"B.Cu":p.B_Cu}[local["layer"]])
        zone.SetNet(nets[local["net"]])
        zone.SetAssignedPriority(local["priority"])
        zone.SetPadConnection(p.ZONE_CONNECTION_FULL)
        zone.SetIslandRemovalMode(p.ISLAND_REMOVAL_MODE_ALWAYS)
        zone.SetLocalClearance(local["clearance"])
        zone.SetMinThickness(local["minimum"])
        outer=p.VECTOR_VECTOR2I()
        for x,y in local["outline"]:outer.append(point(x,y))
        zone.AddPolygon(outer)
        board.Add(zone)
    for old,new in data.get("net_aliases",{}).items():
        nets[old].SetNetname(new)
    if not p.SaveBoard(str(output), board):
        raise RuntimeError("KiCad save failed")

def read(path):
    board = p.LoadBoard(str(path))
    items, tracks, vias, edges = {}, [], [], []
    for f in board.GetFootprints():
        pads = [[q.GetNumber(), q.GetNetname(), *xy(q.GetCenter())] for q in f.Pads()]
        if f.GetReference() in items:
            raise ValueError("Duplicate reference")
        items[f.GetReference()] = dict(fp=f.GetFPIDAsString(), value=f.GetValue(),
             pose=[*xy(f.GetPosition()),round(f.GetOrientationDegrees(),5)%360],
             locked=f.IsLocked(), layer=f.GetLayerName(), pads=sorted(pads))
        if f.IsDNP():items[f.GetReference()]["dnp"]=True
    for t in board.GetTracks():
        if isinstance(t, p.PCB_VIA):
            vias.append([t.GetNetname(),xy(t.GetPosition()),t.GetWidth(p.F_Cu),t.GetDrillValue()])
        elif t.GetLayer() in (p.F_Cu,p.B_Cu) and type(t)==p.PCB_TRACK:
            tracks.append([t.GetNetname(),int(t.GetLayer()==p.B_Cu),xy(t.GetStart()),xy(t.GetEnd()),t.GetWidth()])
        else:
            raise ValueError("Unexpected track type")
    for s in board.GetDrawings():
        if s.GetLayer()!=p.Edge_Cuts or s.GetShape()!=p.SHAPE_T_SEGMENT:
            raise ValueError("Unexpected board drawing")
        edges.append([xy(s.GetStart()),xy(s.GetEnd())])
    local=[]
    for z in board.Zones():
        if z.GetLayer() not in (p.F_Cu,p.B_Cu):continue
        outline=z.Outline()
        if (outline.OutlineCount()!=1 or outline.HoleCount(0) or z.GetIsRuleArea() or
            z.GetPadConnection()!=p.ZONE_CONNECTION_FULL or z.GetIslandRemovalMode()!=p.ISLAND_REMOVAL_MODE_ALWAYS):
            raise ValueError("Unexpected zone settings")
        poly=outline.COutline(0)
        local.append(dict(net=z.GetNetname(),layer=board.GetLayerName(z.GetLayer()),priority=z.GetAssignedPriority(),
               clearance=z.GetLocalClearance(),minimum=z.GetMinThickness(),
               outline=[xy(poly.CPoint(i)) for i in range(poly.PointCount())]))
    extra={"local_zones":sorted(local,key=lambda z:z["priority"])} if local else {}
    return dict(**extra,items=items,tracks=sorted(tracks),vias=sorted(vias),edges=sorted(edges),
                layers=board.GetCopperLayerCount(),zones=sorted([[board.GetLayerName(z.GetLayer()),z.GetNetname(),
                bool(z.HasFilledPolysForLayer(z.GetLayer()))] for z in board.Zones()]))

if __name__=="__main__":
    data=json.load(sys.stdin)
    if data["op"]=="describe":
        result=describe(data["items"],data["libroot"])
    elif data["op"]=="fabrication":
        board=p.BOARD()
        settings=board.GetDesignSettings()
        result=dict(defaults=dict(drill=settings.m_MinThroughDrill,via=settings.m_ViasMinSize,
                 annulus=settings.m_ViasMinAnnularWidth,trace=settings.m_TrackMinWidth,
                 clearance=settings.m_MinClearance),holes={})
        for key in data["footprints"]:
            fp=load_fp(dict(fp=key,land_binding=data.get("bindings",{}).get(key,{})),data["libroot"])
            result["holes"][key]=[dict(pin=q.GetNumber(),at=[q.GetPosition().x,q.GetPosition().y],
                axes=[q.GetDrillSize().x,q.GetDrillSize().y],plated=q.GetAttribute()==p.PAD_ATTRIB_PTH)
                for q in fp.Pads() if q.GetDrillSize().x or q.GetDrillSize().y]
    elif data["op"]=="create":
        create(data, data["file"])
        result={"saved":True}
    elif data["op"]=="export_dsn":
        pcb=p.LoadBoard(data["file"])
        if not pcb or not p.ExportSpecctraDSN(pcb,data["dsn"]):
            raise RuntimeError("DSN export failed")
        result={"exported":True}
    elif data["op"]=="session":
        original=read(data["file"])
        pcb=p.LoadBoard(data["file"])
        if not pcb or not p.ImportSpecctraSES(pcb,data["session"]):
            raise RuntimeError("SES import failed")
        if not p.SaveBoard(data["imported"],pcb):raise RuntimeError("SES save failed")
        result=read(data["imported"])
        # DSN resolution um 10 rounds placement to 100 nm. Accept only this
        # quantization in the scratch copy. Regenerate final poses from the snapshot.
        max_delta=0
        for ref,item in original["items"].items():
            after=result["items"][ref]
            for u,v in [(item["pose"],after["pose"])]+[(a[2:],b[2:]) for a,b in zip(item["pads"],after["pads"])]:
                max_delta=max(max_delta,abs(u[0]-v[0]),abs(u[1]-v[1]))
            if max_delta>50 or item["pose"][2]!=after["pose"][2] or len(item["pads"])!=len(after["pads"]):
                raise ValueError("SES changed placement")
            if [q[:2] for q in after["pads"]]!=[q[:2] for q in item["pads"]]:
                raise ValueError("SES changed pads")
            for key in ("fp","value","layer","locked"):
                if item[key]!=after[key]:raise ValueError("SES changed "+key)
        result["scratch_rounding_nm"]=max_delta
        if set(original["items"])!=set(result["items"]):raise ValueError("SES changed components")
        for key in ("layers","edges"):
            if result[key]!=original[key]:raise ValueError("Session changed "+key)
    else:
        result=read(data["file"])
    print(json.dumps(result, ensure_ascii=False))
