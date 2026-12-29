"""Pure candidate filters for single-layer ordinary straight track expansion.
Coordinates, clearances and width in integer nanometres. Callers supply actual
copper outlines of obstacles, not their bounding boxes or centre lines.
"""
from shapely import LineString
from .catalog import DIRECTIONS, solver_contract
from .topology import MM

def heading(a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    if dx==dy==0 or (dx and dy and abs(dx)!=abs(dy)): return None
    return DIRECTIONS.index(((dx>0)-(dx<0),(dy>0)-(dy<0)))

def allowed_turn(incoming,outgoing):
    """0 = east, 1 = south-east in KiCad coordinates. None starts a trace."""
    return (type(outgoing)==int and 0<=outgoing<8 and
            (incoming is None or (type(incoming)==int and 0<=incoming<8 and
                                  (outgoing-incoming)%8 in (0,1,7))))

def limits(profile,net):
    """Intersect hard layer domains and take maxima of applicable lower bounds."""
    result={"layers":None,"width":0,"track_gap":0,"track_edge":0,"pad_gap":0,"pending":[]}
    for row in solver_contract(profile)["constraints"]:
        params=row["parameters"]
        if params.get("net",net)!=net: continue
        metric=row["metric"]
        if metric not in result or metric=="pending": continue
        if row["level"]=="UNRESOLVED":
            result["pending"].append(row["rule"])
        if row["level"]!="MUST":continue
        if metric=="layers":
            layers=set(params["layers"])
            if result["layers"] is not None: layers.intersection_update(result["layers"])
            result["layers"]=sorted(layers)
        else:
            from decimal import Decimal, ROUND_CEILING
            lower=int((Decimal(str(params["limit"]))*MM).to_integral_value(rounding=ROUND_CEILING))
            result[metric]=max(result[metric],lower)
    return result

def reject_step(start,end,incoming,layer,width,policy,outline,obstacles):
    """Returns reasons, empty only for the local checks this function covers.
    Each obstacle is (layer, 'keepout' | 'track_gap' | 'pad_gap', actual_polygon).
    Only pass tracks/pads that require separation, plus hard track keepouts.
    """
    if any(type(x)!=int for p in (start,end) for x in p) or len(start)!=2 or len(end)!=2:
        raise ValueError("Integer nm coordinates required")
    if type(width)!=int or width<=0: raise ValueError("Positive width required")
    if start[0]==end[0] and start[1]==end[1]:return ["GEO-003"]
    direction=heading(start,end)
    if direction is None:return ["GEO-001"]
    if not allowed_turn(incoming,direction):return ["GEO-002"]
    reasons=set(policy["pending"])
    if policy["layers"] is not None and layer not in policy["layers"]:reasons.add("layers")
    if width<policy["width"]:reasons.add("width")
    line=LineString([start,end])
    if outline.is_empty or not outline.is_valid or not outline.covers(line) or (
            outline.boundary.distance(line)<width/2+policy["track_edge"]):
        reasons.add("track_edge")
    for face,key,shape in obstacles:
        if face!=layer:continue
        if shape.is_empty or not shape.is_valid or key not in ("keepout","track_gap","pad_gap"):
            raise ValueError("Missing or invalid obstacle description")
        gap=line.distance(shape)-width/2
        if key=="keepout":
            if gap<=0:reasons.add("GEO-011")
        elif gap<policy[key] or gap<=0:reasons.add(key)
    return sorted(reasons)
