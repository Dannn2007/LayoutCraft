"""Two-sided single-net maze router. Costs suggest candidates, never certify them."""
from math import sqrt, ceil, floor

import numpy as np
import shapely as sh
from scipy import ndimage, sparse
from scipy.sparse.csgraph import dijkstra
from shapely.geometry import Point, Polygon


def shape(polys):
    return sh.union_all([Polygon(p[0], p[1:]).buffer(0) for p in polys if len(p[0]) > 2])


def graph(mask, via=None, cost=None, change=1.0, via_cost=None):
    """Upper triangle only. Return compact IDs to avoid edges for blocked cells."""
    ids = np.full(mask.shape, -1, np.int32)
    pos = np.flatnonzero(mask)
    ids.flat[pos] = np.arange(len(pos), dtype=np.int32)
    rows, cols, vals = [], [], []

    def edge(u, v, w, prices=None):
        valid = (u >= 0) & (v >= 0)
        a, b = u[valid], v[valid]
        rows.append(a)
        cols.append(b)
        if prices is not None:
            vals.append(prices[valid].astype(np.float32))
            return
        val = np.full(len(a), w, np.float32)
        if cost is not None:
            val *= (cost.flat[pos[a]] + cost.flat[pos[b]]) * 0.5
        vals.append(val)

    edge(ids[..., :-1], ids[..., 1:], 1)
    edge(ids[..., :-1, :], ids[..., 1:, :], 1)
    edge(ids[..., :-1, :-1], ids[..., 1:, 1:], sqrt(2))
    edge(ids[..., :-1, 1:], ids[..., 1:, :-1], sqrt(2))
    if via is not None:
        edge(ids[0][via], ids[1][via], change, None if via_cost is None else via_cost[via])
    adj = sparse.coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                            shape=(len(pos), len(pos))).tocsr()
    return adj, ids, pos


def backtrack(previous, node):
    path = []
    while node >= 0:
        path.append(node)
        node = previous[node]
    return path[::-1]


def compact(path, allowed):
    """Collapse grid staircases to two octilinear runs in a clear bounding box."""
    def direction(a, b):
        return tuple(np.sign(np.subtract(b, a)))
    result = [path[0]]
    i = 0
    while i + 1 < len(path):
        l, y, x = path[i]
        j = i + 1
        while j + 1 < len(path) and direction(path[i], path[j]) == direction(path[j], path[j+1]):
            j += 1
        if path[j][0] == l:
            # Only shorten same-layer subpaths. No shortcuts across a blocked cell.
            k = j
            while k + 1 < len(path) and path[k+1][0] == l:
                _, a, b = path[k+1]
                if not allowed[l, min(y,a):max(y,a)+1, min(x,b):max(x,b)+1].all():
                    break
                k += 1
            if k > j:
                _, a, b = path[k]
                n = min(abs(a-y), abs(b-x))
                if n and abs(a-y) != abs(b-x):
                    result.append((l, y+n*np.sign(a-y), x+n*np.sign(b-x)))
                j = k
        result.append(path[j])
        i = j
    return result


class Maze:
    def __init__(self, facts, net, rules, step):
        self.load(facts, net, rules, step)
        self.pads = {}
        for kind, l, n, pin, g in self.items:
            if kind == "pad" and n == net:
                if not pin or pin in self.pads:
                    raise ValueError("Route requires distinct single-sided target pads")
                self.pads[pin] = (l, g)
        if not 2 <= len(self.pads) <= 24:
            raise ValueError("Expected 2-24 single-sided terminals")
        self.paths = {}

    def load(self, facts, net, rules, step):
        self.step, self.net, self.r = step, net, rules
        self.outline = shape(facts["outline"])
        x, y, u, v = self.outline.bounds
        x, y = floor(x/step)*step, floor(y/step)*step
        w, h = ceil((u-x)/step)+1, ceil((v-y)/step)+1
        if w*h > 3_000_000:
            raise ValueError("Board exceeds repair grid budget")
        self.x = np.arange(w)*step + x
        self.y = np.arange(h)*step + y
        self.size = (h, w)
        self.items = [(kind, layer, name, pin,
                       Point(g[0]).buffer(g[1]) if kind == "drill" else shape(g))
                      for kind, layer, name, pin, g in facts["items"]]
        self.zones = [(n, l, shape(g), gap, thickness) for n,l,g,gap,thickness in facts["zones"]]
        self.paths = {}

    def burn(self, grid, g, value=True):
        if g.is_empty:
            return
        a,b,c,d = g.bounds
        i,j = np.searchsorted(self.x, [a-1e-7,c+1e-7])
        m,n = np.searchsorted(self.y, [b-1e-7,d+1e-7])
        sh.prepare(g)
        grid[m:n,i:j][sh.intersects_xy(g, self.x[None,i:j], self.y[m:n,None])] = value

    def masks(self, width, protected):
        gap = self.r["clearance"]
        rad, vr, dr = width/2, self.r["diameter"]/2, self.r["drill"]/2
        eps = .002
        allowed = np.zeros((2,*self.size), bool)
        via = np.zeros(self.size, bool)
        self.burn(allowed[0], self.outline.buffer(-self.r["edge"]-rad-eps))
        allowed[1] = allowed[0]
        self.burn(via, self.outline.buffer(-self.r["edge"]-vr-eps))
        for kind,l,n,pin,g in self.items:
            if n == self.net:
                self.burn(via, g.buffer(vr+eps), False)
                continue
            hole = l < 0
            hit = g.buffer((self.r["hole"] if hole else gap)+rad+eps)
            for layer in ((0,1) if hole else (l,)):
                self.burn(allowed[layer], hit, False)
            sep = (max(self.r["holes"]+dr, self.r["hole"]+vr) if hole else
                   max(gap+vr, self.r["hole"]+dr))
            self.burn(via, g.buffer(sep+eps), False)
        for n,l,g,c,_ in self.zones:
            if n in protected:
                self.burn(allowed[l], g.buffer(max(c,gap)+rad+eps), False)
                self.burn(via, g.buffer(max(c,gap)+vr+eps), False)
        return allowed, via

    def preserve(self, net, a, b):
        """Find a high-clearance baseline copper path for a lost pair, if planar."""
        key = (net, a, b)
        if key in self.paths:
            return self.paths[key]
        found = []
        for l in range(2):
            copper = np.zeros(self.size, bool)
            pins = {}
            for kind, layer, n, ref, g in self.items:
                if layer != l or n != net:
                    continue
                self.burn(copper, g)
                if ref in (a,b):
                    pins[ref] = g
            if len(pins) != 2:
                continue
            gap, thickness = self.r["clearance"], 0.
            for n, layer, g, c, t in self.zones:
                if layer == l and n == net:
                    self.burn(copper, g)
                    gap = max(gap, c)
                    thickness = max(t, thickness)
            radius = ndimage.distance_transform_edt(copper)*self.step
            adj, ids, pos = graph(copper, cost=1+(.25/(radius+.025))**2)
            def near(ref):
                p = pins[ref].centroid
                return ids[np.argmin(abs(self.y-p.y)), np.argmin(abs(self.x-p.x))]
            src, dst = near(a), near(b)
            if min(src,dst) < 0:
                continue
            dist, prev = dijkstra(adj, directed=False, indices=src, return_predecessors=True)
            if np.isfinite(dist[dst]):
                mask = np.zeros(self.size, bool)
                mask.flat[pos[backtrack(prev,dst)]] = True
                found.append((l, ndimage.distance_transform_edt(~mask)*self.step, gap+thickness/2))
        self.paths[key] = found
        return found

    def route(self, width, protected, pairs, seed, via_price, margin, penalties):
        allowed, via = self.masks(width, protected)
        for conflict in pairs:
            for l, distance, limit in self.preserve(*conflict):
                allowed[l, distance < limit + width/2 + margin] = False
                via[distance < limit + self.r["diameter"]/2 + margin] = False
        for l, a, b, radius in penalties:
            from shapely.geometry import LineString
            hole = Point(a).buffer(radius) if a == b else LineString([a,b]).buffer(radius)
            if l != 2:
                self.burn(allowed[l], hole, False)
            self.burn(via, hole, False)
        access = {}
        for ref,(l,g) in self.pads.items():
            p = g.centroid
            grid = np.zeros(self.size, bool)
            self.burn(grid, g.buffer(-min(width/2, self.step)))
            yy, xx = np.where(grid & allowed[l])
            if not len(xx):
                return [], "pad entry blocked: "+ref
            k = np.argmin((self.x[xx]-p.x)**2+(self.y[yy]-p.y)**2)
            access[ref] = (l, yy[k], xx[k])
        adj, ids, pos = graph(allowed, via, change=via_price/self.step)
        sources = {int(ids[access.pop(seed)])}
        result = []
        while access:
            dist, prev, _ = dijkstra(adj, indices=sorted(sources), min_only=True,
                                      return_predecessors=True, directed=False)
            price, pin = min((dist[ids[p]], r) for r,p in access.items())
            if not np.isfinite(price):
                return [], "unreachable: "+", ".join(sorted(access))
            steps = backtrack(prev, ids[access.pop(pin)])
            path = list(zip(*np.unravel_index(pos[steps], allowed.shape)))
            # Add the actual grid nodes of each emitted run, not the discarded staircase.
            path = compact(path, allowed)
            def xy(p):
                return [round(float(self.x[p[2]]),6), round(float(self.y[p[1]]),6)]
            for a, b in zip(path,path[1:]):
                if a[0] != b[0]:
                    result.append([2,xy(a),xy(a),self.r["diameter"],self.r["drill"]])
                    sources.update([int(ids[a]),int(ids[b])])
                    # Prevent the next branch from drilling almost on top of this hole.
                    via[(self.x[None,:]-xy(a)[0])**2+(self.y[:,None]-xy(a)[1])**2 <
                        (self.r["holes"]+self.r["drill"])**2] = False
                else:
                    result.append([int(a[0]),xy(a),xy(b),width,0])
                    count = max(abs(a[1]-b[1]),abs(a[2]-b[2]))
                    run = np.linspace(a,b,count+1).round().astype(int)
                    sources.update(map(int, ids[tuple(run.T)]))
            if access and any(a[0]!=b[0] for a,b in zip(path,path[1:])):
                adj, ids, pos = graph(allowed, via, change=via_price/self.step)
        return result, "tree"
