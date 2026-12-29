"""Measured facts. Unknown scope and missing evidence never count as a pass."""
from collections import Counter
from itertools import combinations
from math import dist
from shapely import Point, MultiPoint, box, unary_union, STRtree
from .catalog import NATIVE
from .topology import analyze, polygon, straight, MM


class Pending(Exception):
    pass


def require(condition, why):
    if not condition:
        raise Pending(why)


def one(items, label):
    require(len(items)==1, "对象缺失或不唯一 · "+label)
    return items[0]


def rectangle(v):
    x,y,X,Y=v
    if x>=X or y>=Y: raise ValueError("Invalid rectangle")
    return box(x*MM,y*MM,X*MM,Y*MM)


def located(a,b=None):
    return {"ids":[p["id"] for p in (a,b) if p is not None],
            "xy_nm":a.get("at",a.get("a")), "net":a.get("net"),"layer":a.get("layer")}


class Inspector:
    def __init__(self,b,base=None):
        self.b=b
        self.base=base
        self.f=analyze(b)
        self.outline=polygon(b["outline"])
        self.courts={r["id"]:polygon(r["polygons"]) for r in b["parts"]}
        self.pads=[(q,l,polygon(s)) for q in b["pads"] for l,s in q["shapes"].items()]
        self.nets={q["net"] for key in ("tracks","vias","pads","planes") for q in b[key]}-{""}
        self.tracks=b["tracks"]
        self.vias=b["vias"]

    def baseline(self,k):
        """Return status, evidence, measured count or short explanation."""
        data=self.b["native"]
        bad=[]
        if k in NATIVE or k in ("drc","open","parity"):
            require("error" in data.get("included_severities",[]),"原生检查缺少错误级结果")
            ignored={v.get("key") for v in data["ignored_checks"]}
            if k!="drc":
                require("warning" in data["included_severities"],"原生检查缺少警告级结果")
        if k in NATIVE or k=="drc":
            if k in NATIVE:
                require(not ignored.intersection(NATIVE[k]),"项目忽略了此原生检查")
                bad=[s for s in data["violations"] if s.get("type") in NATIVE[k]]
            else:
                bad=[s for s in data["violations"] if s.get("severity")!="warning"]
        elif k=="open":
            require("unconnected_items" not in ignored,"项目忽略了未连通检查")
            bad=data["unconnected_items"]
        elif k=="parity":
            require(self.b["parity"],"缺同名原理图或多页工程未展开")
            bad=data["schematic_parity"]
        elif k=="refs":
            bad=[{"ref":r,"count":n} for r,n in Counter(p["ref"] for p in self.b["parts"]).items()
                 if n!=1 or not r or "?" in r]
        elif k=="outline":
            if self.outline.is_empty or not self.outline.is_valid: bad=[{"detail":"无有效闭合板框"}]
        elif k=="court_missing":
            bad=[located(p) for p in self.b["parts"] if self.courts[p["id"]].is_empty]
        elif k=="courtyard":
            parts=self.b["parts"]
            tree=STRtree([self.courts[p["id"]] for p in parts])
            missing=False
            for i,p in enumerate(parts):
                geom=self.courts[p["id"]]
                missing |= geom.is_empty
                for j in tree.query(geom,predicate="intersects"):
                    q=parts[j]
                    if j<=i or p["layer"]!=q["layer"]: continue
                    area=geom.intersection(self.courts[q["id"]]).area
                    if area>0: bad.append(dict(located(p,q),overlap_mm2=area/MM**2))
            if not bad: require(not missing,"有封装缺少有效装配边界")
        elif k in ("keepout","via_keepout"):
            for r in self.b["keepouts"]:
                key="tracks" if k=="keepout" else "vias"
                if not r[key]: continue
                shape=polygon(r["polygons"])
                for t in self.b[key]:
                    if r["layer"] not in t.get("layers",[t.get("layer")]): continue
                    if t.get("arc"): raise Pending("圆弧禁布需补查")
                    g=straight(t) if k=="keepout" else Point(t["at"])
                    width=t.get("widths",{}).get(r["layer"],t["width"])
                    if shape.distance(g)<=width/2: bad.append(located(t,r))
        else:
            bad=self.f[k]
            if k in ("branch","pad_turn","via_joint","arc") and bad:
                return ("INFO" if k=="pad_turn" else "PENDING"),bad,len(bad)
            if k in ("zero","duplicate","overlap","direction","turn","collinear") and not bad:
                require(not self.f["arc"],"存在圆弧，需另验")
                require(bool(self.tracks),"无可核验走线")
        return ("FAIL" if bad else "PASS"),bad,len(bad)

    def measure(self,k,x):
        """All nm inputs stay in board coordinates. Values reported in declared units."""
        b=self.b
        net=x.get("net")
        if net is not None:
            require(net in self.nets,"未找到指定网络 "+str(net))
        if "layer" in x: require(x["layer"] in b["layers"],"未找到目标层")
        if "layers" in x: require(set(x["layers"])<=set(b["layers"]),"指定的允许层在本板不存在")
        if "span" in x: require(set(x["span"])<=set(b["layers"]),"指定的参考层在本板不存在")
        if "pairs" in x: require(all(set(s)<=set(b["layers"]) for s in x["pairs"]),"过孔允许层不在本板")
        ts=[t for t in self.tracks if net is None or t["net"]==net]
        vs=[v for v in self.vias if net is None or v["net"]==net]
        def lines(rows):
            require(rows and not any(t["arc"] for t in rows),"没有直线段或含未支持的圆弧")
            return rows
        def pad(name):
            return one([p for p in b["pads"] if p["ref"]+"."+p["pin"]==name],name)
        def ref(name,obj=b):
            return one([p for p in obj["parts"] if p["ref"]==name],name)
        def court(r):
            geom=self.courts[r["id"]]
            require(not geom.is_empty,"缺少 courtyard")
            return geom
        def rect(): return rectangle(x["box"])
        def require_frame():
            require(self.outline.is_valid and not self.outline.is_empty,"缺少有效板框")
        def witness(values,func=min):
            rows=list(values)
            require(rows,"当前范围没有可测量对象")
            v,t=func(rows,key=lambda z:z[0])
            return v,[t]
        def paired():
            n,m=x["nets"]
            if n==m: raise ValueError("Two distinct nets required")
            return (lines([q for q in self.tracks if q["net"]==key]) for key in (n,m))
        if k in ("width","segment_min","via_drill","via_size","via_ring"):
            rows=vs if k.startswith("via") else lines(ts) if k=="segment_min" else ts
            def size(q):
                if k=="via_ring": return (q["width"]-q["drill"])/2
                return q[{"segment_min":"length","via_drill":"drill"}.get(k,"width")]
            return witness((size(q)/MM,located(q)) for q in rows)
        if k in ("track_gap","net_gap"):
            allrows=lines(self.tracks)
            targets=set(x["nets"]) if k=="net_gap" else None
            if targets: require(len(targets)==2 and targets<=self.nets,"缺少两条指定网络")
            segs=[straight(t) for t in allrows]
            tree=STRtree(segs)
            margin=max(t["width"] for t in allrows)+x["limit"]*MM
            violations=[]
            for i,t in enumerate(allrows):
                for j in tree.query(segs[i],predicate="dwithin",distance=margin):
                    q=allrows[j]
                    if i>=j or t["net"]==q["net"] or t["layer"]!=q["layer"]: continue
                    if targets and {t["net"],q["net"]}!=targets: continue
                    gap=segs[i].distance(segs[j])-(t["width"]+q["width"])/2
                    if gap < x["limit"]*MM:
                        violations.append((gap/MM,located(t,q)))
            if violations: return witness(violations)
            if targets:
                aa,bb=paired()
                require({t["layer"] for t in aa}&{t["layer"] for t in bb},"无共层段")
            return x["limit"],[{"bound":"≥","detail":"净距半径内无冲突，仅给下界"}]
        if k=="pad_gap":
            return witness(((straight(t).distance(g)-t["width"]/2)/MM,located(t,q))
                        for t in lines(ts) for q,l,g in self.pads if not g.is_empty and
                        l==t["layer"] and q["net"]!=t["net"])
        if k=="track_edge":
            require_frame()
            return witness(
                ((self.outline.boundary.distance(s)-t["width"]/2)/MM if self.outline.covers(s) else -t["width"]/2/MM,located(t))
                for t in lines(ts) for s in [straight(t)])
        if k=="hole_gap":
            return witness(((dist(a["at"],v["at"])-(a["drill"]+v["drill"])/2)/MM,located(a,v)) for a,v in combinations(vs,2))
        if k=="vip":
            hits=[located(v,p) for v in vs for p,l,g in self.pads if p["smd"] and l in v["layers"] and
                  g.distance(Point(v["at"]))<=v["drill"]/2]
            return not hits,hits
        if k=="via_span":
            require(bool(vs),"无适用过孔")
            bad=[located(v) for v in vs if not any(set(v["layers"])==set(pair) for pair in x["pairs"])]
            return not bad,bad
        if k in ("bends","branches","bend_density"):
            lines(ts)
            hits=[row for row in self.f["branch" if k=="branches" else "bends"] if net is None or row["net"]==net]
            if k=="bend_density":
                length=sum(t["length"] for t in ts)/MM
                require(length>0,"走线总长为零")
                return len(hits)/length,hits
            return len(hits),hits
        if k in ("length","stretch","layers","width_types"):
            require(ts,"无指定走线")
            total=sum(t["length"] for t in ts)/MM
            if k=="length": return total,[{"segments":len(ts)}]
            if k=="width_types": return len({t["width"] for t in ts}),[]
            if k=="layers":
                bad=[located(t) for t in ts if t["layer"] not in x["layers"]]
                return not bad,bad
            lines(ts)
            a,bp=map(pad,x["pads"])
            direct=dist(a["at"],bp["at"])/MM
            require(net and a["net"]==bp["net"]==net and direct and
                    sum(q["net"]==net for q in b["pads"])==2,"只比较单一两焊盘网络")
            return total/direct,[dict(direct_mm=direct,planar_mm=total)]
        if k in ("skew","pair_layer","via_diff"):
            aa,bb=paired()
            if k=="skew":
                vals=[sum(t["length"] for t in z)/MM for z in (aa,bb)]
                return abs(vals[0]-vals[1]),[{"planar_mm":vals}]
            if k=="via_diff":
                vals=[sum(v["net"]==n for v in self.vias) for n in x["nets"]]
                return abs(vals[0]-vals[1]),[{"counts":vals}]
            return len({t["layer"] for t in aa+bb})==1,[]
        if k in ("vias","via_min","via_box_min","via_align","via_types"):
            if k in ("via_box_min","via_align"):
                vs=[v for v in vs if rect().covers(Point(v["at"]))]
            if k=="via_types": return len({(v["width"],v["drill"]) for v in vs}),[]
            if k=="via_align":
                require(len(vs)>=2,"阵列不足两个过孔")
                vals=[v["at"]["xy".index(x["axis"])] for v in vs]
                return (max(vals)-min(vals))/MM,[]
            return len(vs),[located(v) for v in vs]
        if k in ("plane","zone_area_min","zone_area_max","coverage"):
            layer=x["layer"]
            refnet=x["return_net"] if k=="coverage" else x["net"]
            union=unary_union([polygon(s["polygons"]) for s in b["planes"] if s["net"]==refnet and s["layer"]==layer])
            if k=="plane": return not union.is_empty,[{"mm2":union.area/MM**2}]
            require(not union.is_empty,"缺少实际重填的参考铜")
            if k!="coverage": return union.area/MM**2,[]
            lines(ts)
            require(all(t["layer"]!=layer for t in ts),"信号层与参考层不能相同")
            path=unary_union([straight(t).buffer(t["width"]/2) for t in ts])
            require(path.area,"空路径")
            return path.intersection(union).area/path.area,[{"proxy":"面积投影，未验证回流阻抗"}]
        if k=="return_via":
            require(vs,"无指定信号孔")
            grounds=[q for q in self.vias if q["net"]==x["return_net"]]
            values=[]
            for v in vs:
                others=[q for q in grounds if set(x["span"])<=set(q["layers"]) and q!=v]
                require(others,"缺少符合层对的回流孔")
                q=min(others,key=lambda a:dist(a["at"],v["at"]))
                values.append((dist(q["at"],v["at"])/MM,located(v,q)))
            return witness(values,max)
        if k in ("pad_net","pad_dist","via_near","hull"):
            pp=[pad(key) for key in x["pads"]]
            if k=="hull":
                require(len(pp)>=3,"不足三个回路端点")
                return MultiPoint([q["at"] for q in pp]).convex_hull.area/MM**2,[{"proxy":"端点凸包"}]
            if k=="pad_dist":
                a,q=pp
                return dist(a["at"],q["at"])/MM,[located(a,q)]
            q,=pp
            if k=="pad_net": return q["net"]==x["net"],[located(q)]
            return witness((dist(q["at"],v["at"])/MM,located(v,q)) for v in vs if v["net"]==q["net"])
        if k=="board_size":
            require_frame()
            a,c,u,v=self.outline.bounds
            w,h=x["size"]
            return u-a<=w*MM and v-c<=h*MM,[dict(measured_mm=[(u-a)/MM,(v-c)/MM])]
        if k=="freeze_net":
            require(self.base,"未提供原板")
            def signatures(board):
                return (sorted((tuple(sorted((tuple(t["a"]),tuple(t["b"])))),t["layer"],t["width"],t["arc"],t["length"],t.get("mid"))
                               for t in board["tracks"] if t["net"]==net),
                        sorted((v["at"],v["width"],v["drill"],v["layers"],sorted(v.get("widths",{}).items())) for v in board["vias"] if v["net"]==net))
            require(any(q["net"]==net for group in ("tracks","pads","vias","planes")
                        for q in self.base[group]),"原板无指定网络")
            return signatures(b)==signatures(self.base),[]
        rs=[ref(n) for n in x["refs"]]
        if k in ("distance_min","distance_max","court_gap"):
            a,q=rs
            if k=="court_gap":
                require(a["layer"]==q["layer"],"需同面器件")
                return court(a).distance(court(q))/MM,[located(a,q)]
            return dist(a["at"],q["at"])/MM,[located(a,q)]
        if k=="envelope":
            return unary_union([court(q) for q in rs]).envelope.area/MM**2,[]
        if k=="orient": return len({q["angle"] for q in rs}),[]
        if k in ("align","order","pitch"):
            vals=[q["at"]["xy".index(x["axis"])] for q in rs]
            require(len(vals)>=(3 if k=="pitch" else 2),"器件数不足")
            if k=="order": return all(a<c for a,c in zip(vals,vals[1:])),[{"nm":vals}]
            if k=="pitch":
                vals=sorted(vals)
                vals=[c-a for a,c in zip(vals,vals[1:])]
            return (max(vals)-min(vals))/MM,[]
        r,=rs
        if k=="position": return dist(r["at"],[n*MM for n in x["at"]])/MM,[located(r)]
        if k=="rotation": return r["angle"] in x["angles"],[{"deg":r["angle"]}]
        if k=="locked": return r["locked"],[located(r)]
        if k=="face": return r["layer"]==x["layer"],[located(r)]
        if k=="window": return rect().covers(court(r)),[located(r)]
        if k=="avoid": return rect().disjoint(court(r)),[located(r)]
        if k=="inside":
            require_frame()
            return self.outline.covers(court(r)),[located(r)]
        if k=="freeze_ref":
            require(self.base,"缺少基准板")
            q=ref(r["ref"],self.base)
            return all(r[s]==q[s] for s in ("id","fp","at","angle","layer","locked")),[located(r)]
        raise ValueError("Unknown metric "+k)
