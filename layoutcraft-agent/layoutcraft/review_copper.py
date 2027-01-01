"""Model-supplied copper and native routes share a local candidate graph."""
import time
from shapely import STRtree
from . import coupled, geometry, router, routing_loss
from .incremental_bank import Bank
from .incremental_maze import primitive, spacing
from .project import MM, nm
from .review_repair import signatures
from .unified import electrical


def protect(d, config, inherited=None):
    """Accumulate restrictions on this branch. Never relax project rules."""
    if not isinstance(config, dict):
        raise ValueError("Expected protect object")
    inherited = inherited or {}
    guard = electrical.parse(config, d["nets"])
    guard["top_only"] = sorted(set(guard["top_only"]) | set(inherited.get("top_only", [])))
    links = {}
    for link in inherited.get("path_limits", []) + guard["path_limits"]:
        n = link["net"]
        ends = {f"{r}.{pin}" for r, pin in d["nets"][n]}
        key = (n, *sorted((link["source"], link["sink"])))
        if not set(key[1:]) <= ends or type(link["max_mm"]) not in (float, int):
            raise ValueError("Use endpoints on this net and a numeric length")
        if key not in links or link["max_mm"] < links[key]["max_mm"]:
            links[key] = link
    guard["path_limits"] = list(links.values())
    for n in guard["top_only"]:
        p = d["policy"][n]
        if (p["layers"] is not None and "F.Cu" not in p["layers"]) or n in d["c"]["planes"]:
            raise ValueError("Incompatible top_only: " + n)
        p.update(layers=["F.Cu"], via_allowed=False, max_vias=0)
    d["protect"] = guard
    return guard


def _centre_witnesses(net, centers, raw_tracks):
    """Split at a centre projection only where the actual front track covers it.

    Add the radial distance to the centreline, even for a pad located along the
    middle of a segment. Do not infer bridges across gaps, pads or planes.
    """
    extra=[]
    for x,y in centers:
        options=[]
        for n,layer,(ax,ay),(bx,by),width in raw_tracks:
            if n!=net or layer!=0:continue
            dx,dy=bx-ax,by-ay
            length=dx*dx+dy*dy
            if not length:continue
            dot=max(0,min(length,(x-ax)*dx+(y-ay)*dy))
            # Compare exact squared distances in integer nanometres before converting.
            xx,yy=(x-ax)*length-dot*dx,(y-ay)*length-dot*dy
            if 4*(xx*xx+yy*yy) > width*width*length*length:continue
            px,py=ax+dx*dot/length,ay+dy*dot/length
            options.append(((px-x)**2+(py-y)**2,px,py))
        if not options:return None
        _,px,py=min(options)
        extra.append((net,0,(x/MM,y/MM),(px/MM,py/MM)))
    return extra


def audit(config, pads, wire):
    def mm(p):
        return [x / MM for x in p]

    try:
        from itertools import product
        # The existing centreline witness accepts exactly one source and sink.
        # Require a witness for EVERY contact pair of a repeated pin.
        points = [(ref,n,tuple(pt)) for ref,n,pt in pads]
        tracks = [(n,2*z,mm(a),mm(b)) for n,z,a,b,_ in wire["tracks"]]
        holes = [(n,mm(pt)) for n,pt,*_ in wire["vias"]]
        result = electrical.audit(dict(config,path_limits=[]),[],tracks,holes)
        for spec in config.get("path_limits",[]):
            net=spec["net"]
            start,end=spec["source"],spec["sink"]
            def coordinates(label):
                return sorted({tuple(xy) for ref,n,xy in points if n==net and ref==label})
            sources,sinks=coordinates(start),coordinates(end)
            size=len(sources)*len(sinks)
            if not size or size>256:
                result["passed"]=False
                result["failures"].append("unverified contacts:"+start+" to "+end)
                result["links"].append(dict(spec,measured=None,status="UNVERIFIED"))
                continue
            samples=[]
            for a,b in product(sources,sinks):
                extra=_centre_witnesses(net,(a,b),wire["tracks"])
                measured=None
                if extra is not None:
                    one=electrical.audit(dict(path_limits=[spec]),[(start,net,mm(a)),(end,net,mm(b))],tracks+extra,holes)
                    measured=one["links"][0]["measured"]
                samples.append(dict(source_mm=mm(a),sink_mm=mm(b),measured=measured))
            if any(z["measured"] is None for z in samples):
                result["passed"]=False
                result["failures"].append("unverified centreline:"+start+" to "+end)
            if any(z["measured"] and z["measured"]["mm"]>spec["max_mm"]+1e-6 for z in samples):
                result["passed"]=False
                result["failures"].append("length:"+net)
            measured=[s["measured"] for s in samples if s["measured"] is not None]
            worst=max(measured,key=lambda v:v["mm"]) if len(measured)==size else None
            row=dict(spec,measured=worst,status="COMPUTED" if worst else "UNVERIFIED")
            if size>1:
                row.update(contact_pairs=samples,policy="all pairs",status="COMPUTED" if worst else "UNVERIFIED")
            result["links"].append(row)
        for layer, net, *_ in wire.get("zones", []):
            if net in result["top_only"] and layer != "F.Cu":
                result["failures"].append("top_only_zone:" + net)
                result["passed"] = False
        return result
    except ValueError as exc:
        return dict(passed=False, failures=[str(exc)], links=[], top_only={})


def edit(n, patch, parent):
    if not isinstance(patch, dict) or set(patch) - {"replace", "remove_tracks", "remove_vias", "tracks", "vias"}:
        raise ValueError("Unknown copper edit")
    replace = patch.get("replace", False)
    if type(replace) is not bool:
        raise ValueError("replace must be boolean")

    def keep(kind):
        old = [] if replace else [t for t in parent[kind] if t[0] == n]
        ids = patch.get("remove_" + kind, [])
        if not isinstance(ids, list) or any(type(i) != int or not 0 <= i < len(old) for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("Invalid parent indices for " + kind)
        return [t for i, t in enumerate(old) if i not in ids]

    def point(pt):
        if not isinstance(pt, list) or len(pt) != 2:
            raise ValueError("Expected [x_mm,y_mm]")
        return [nm(v) for v in pt]

    ts, vs = keep("tracks"), keep("vias")
    for row in patch.get("tracks", []):
        if not isinstance(row, list) or len(row) < 4 or type(row[0]) != int or row[0] not in (0, 1):
            raise ValueError("Expected [0|1,width_mm,[x,y],[x,y],...]")
        pts = [point(pt) for pt in row[2:]]
        ts.extend([n, row[0], a, b, nm(row[1])] for a, b in zip(pts, pts[1:]))
    vs.extend([n, point(pt)] for pt in patch.get("vias", []))
    return ts, vs


def rows(pair, via):
    ts, vs = pair
    return ([[z, a, b, w, 0] for _, z, a, b, w in ts] +
            [[2, pt, pt, *via] for _, pt in vs])


def plan(d, p, report, layout, seed, parent, copper, deadline, promote=()):
    """All coordinates and distances in this conflict graph are integer nm."""
    def check():
        if time.monotonic() >= deadline:
            raise TimeoutError("Local candidate budget ended")

    if not isinstance(copper, dict) or set(copper) - {"edit", "auto"}:
        raise ValueError("Expected copper={edit:{net:[...]},auto:[net,...]}")
    edits, auto = copper.get("edit", {}), copper.get("auto", [])
    if not isinstance(edits, dict) or not isinstance(auto, list) or not all(isinstance(n, str) for n in auto):
        raise ValueError("Invalid copper request")
    names = list(dict.fromkeys([*edits, *auto]))
    if not 1 <= len(names) <= 8 or any(n not in d["nets"] or len(d["nets"][n]) < 2 for n in names):
        raise ValueError("Choose 1..8 routable nets")
    # Resolve ties by the declared design priority, independent of JSON key order.
    priority = list(dict.fromkeys([*promote, *d["c"].get("critical", [])]))
    names.sort(key=lambda n: (priority.index(n) if n in priority else len(priority), n))
    if len(set(auto)) != len(auto) or any(not isinstance(v, list) or not 1 <= len(v) <= 4 for v in edits.values()):
        raise ValueError("Use 1..4 alternatives per edited net and distinct auto nets")
    fixed = {n: v for n, v in seed.items() if n not in names}
    for bundle in coupled.bundles(d):
        legs = {n for pair in bundle for n in pair}
        if legs.intersection(auto) or (legs.intersection(names) and not legs <= set(fixed) | set(names)):
            raise ValueError("Keep differential channels together or use paired routing")
    c = d["c"]
    # A local choice on a new board must see the designer's higher-priority
    # routes. Never rip up existing copper to manufacture this context.
    context = []
    if not seed and auto:
        boundary = min((priority.index(n) for n in names if n in priority), default=len(priority))
        prefix = priority[:boundary]
        if prefix:
            try:
                base = router._route(d, p, report, layout, 0, deadline, priority=prefix,
                                     skip=set(d["nets"])-set(prefix), step=router.routing_step(d,p))
            except router.NoRoute as exc:
                raise ValueError("Higher priority search failed: " + str(exc)) from exc
            context = base["routing"]["order"]
            for n in context:
                fixed[n] = tuple([t for t in base[k] if t[0] == n] for k in ("tracks", "vias"))
    gap = c["clearance"]
    rules = dict(clearance=gap, hole=gap, holes=gap)
    bank = Bank(rules)
    clearance = max([gap] + [value for pol in d["policy"].values() for value in
                    (pol.get("track_gap", 0), pol.get("hole_gap", 0), *pol.get("pair_gaps", {}).values())])

    def indexed(obstacles):
        index = STRtree([primitive(r) for _, r in obstacles])
        radius = max((r[3]/2 for _, r in obstacles), default=0)
        def collision(n, candidate):
            pol = d["policy"][n]
            for i, row in enumerate(candidate):
                if i % 32 == 0:check()
                z, a, b, w, h = row
                g = primitive(row)
                for j in index.query(g, predicate="dwithin", distance=w/2+radius+clearance):
                    other, r = obstacles[j]
                    if z != r[0] and 2 not in (z,r[0]):continue
                    q = d["policy"][other]
                    local = dict(clearance=max(gap,pol.get("track_gap",0),q.get("track_gap",0),
                                               pol.get("pair_gaps",{}).get(other,0),q.get("pair_gaps",{}).get(n,0)),
                                 hole=max(gap,pol.get("hole_gap",0),q.get("hole_gap",0)),holes=gap)
                    need = spacing(local,w,h,*r[3:])
                    if g.distance(index.geometries[j])+1e-8 < need:
                        return other
            return None
        return collision

    occupied = indexed([(net, row) for net, pair in fixed.items() for row in rows(pair, c["via_nm"])])
    pads = [(q["ref"]+"."+q["pin"], q["net"], (q["x"], q["y"])) for q in geometry.pads(d, p["poses"])]
    options, labels, payload, rejected = {}, {}, {}, []

    def submit(n, label, pair):
        check()
        ts, vs = pair
        pol = d["policy"][n]
        if not 1 <= len(ts)+len(vs) <= 512:
            raise ValueError("Need 1..512 copper primitives per alternative")
        if any(a == b or not pol["width"] <= w <= max(p["size"]) for _, z, a, b, w in ts):
            raise ValueError(f"Degenerate segment or width outside contract (minimum {pol['width']} nm)")
        if pol["layers"] is not None and any(router.FACES[z] not in pol["layers"] for _, z, *_ in ts):
            raise ValueError("Layer excluded")
        if vs and (not pol["via_allowed"] or (pol["max_vias"] is not None and len(vs) > pol["max_vias"])):
            raise ValueError("Via limit exceeded")
        guard = d.get("protect", {})
        links = [link for link in guard.get("path_limits", []) if link["net"] == n]
        if links and not audit(dict(path_limits=links), pads, dict(tracks=ts, vias=vs))["passed"]:
            raise ValueError("Missing or excessive protected path")
        candidate = rows(pair, c["via_nm"])
        for _, a, b, _, _ in candidate:
            if any(not 0 <= xy[i] <= p["size"][i] for xy in (a, b) for i in (0, 1)):
                raise ValueError("Point outside outline")
        other = occupied(n, candidate)
        if other is not None:
            raise ValueError("Fixed copper conflict: " + other)
        key = bank.add(n, candidate, 1, 2, incompatible=indexed([(n,row) for row in candidate]))
        if key not in payload:
            payload[key] = pair
            options[n].append(key)
            labels[key] = label

    def generate(n, label, attempt, step, frozen):
        check()
        try:
            wire = router._route(d, p, report, layout, attempt, deadline, step=step,
                                 skip=set(d["nets"])-{n}, resume=frozen)
            submit(n, label, tuple([t for t in wire[k] if t[0] == n] for k in ("tracks", "vias")))
        except (router.NoRoute, ValueError) as exc:
            rejected.append(dict(net=n, choice=label, reason=str(exc)))

    for n in names:
        options[n] = []
        for i, patch in enumerate(edits.get(n, [])):
            try:
                submit(n, i, edit(n, patch, parent))
            except (TypeError, ValueError) as exc:
                rejected.append(dict(net=n, choice=i, reason=str(exc)))
        if n in auto:
            for attempt, step in enumerate((100000, 50000)):
                generate(n, f"native:{attempt}", attempt, step, fixed)
    selected, result = routing_loss.resolve(options, bank.edges, check)
    # A missing witness is a reason to generate new geometry, not to give up
    # or silently drop a net. One bounded pass, only on authorized auto nets.
    if selected and result["missing"] and auto:
        before = result
        for n in before["missing"]:
            if n in auto and options[n]:
                frozen = {**fixed, **{m: payload[k] for m, k in selected.items()}}
                generate(n, "native:detour", 0, 100000, frozen)
        selected, result = routing_loss.resolve(options, bank.edges, check)
        result["before_detour"] = {k: before[k] for k in ("coverage", "missing", "loss", "first_conflicts")}
    check()
    result.update(order=names, priority_context=context,
                  choices={n: [labels[k] for k in opts] for n, opts in options.items()},
                  selected={n: labels[k] for n, k in selected.items()}, rejected=rejected)
    if result["missing"]:
        return None, result
    chosen = {n: payload[k] for n, k in selected.items()}
    result["signatures"] = signatures(dict(tracks=[t for ts, _ in chosen.values() for t in ts],
                                          vias=[v for _, vs in chosen.values() for v in vs]))
    return {**fixed, **chosen}, result
