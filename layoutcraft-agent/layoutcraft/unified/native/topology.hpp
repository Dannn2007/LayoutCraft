// Post-connect optimization in the uniform two-layer profile. Every trial
// starts from a complete tree. No changes are made to other owners here.
namespace topology {
struct Measure {
  int vias = 0;
  double mm = 0;
  Measure &operator+=(Measure rhs) {
    vias += rhs.vias;
    mm += rhs.mm;
    return *this;
  }
  double price(double lambda) const { return mm + lambda * vias; }
};
Measure measure(const Net &n) { return {int(n.holes.size()), refine::length(n)}; }
Measure total() {
  Measure a;
  for (int i : members(active))
    a += measure(nets[i]);
  return a;
}
int joins = 0;
vector<int> targets;
int serial = 0;

// A link is a maximal path with no intermediate pin or junction. Plated
// pads are fixed zero-cost connections, never removable drilled vias.
struct Skeleton {
  map<int, VI> adj;
  set<int> pins;
  vector<Path> links;
  static void insert(VI &v, int x) {
    if (find(v.begin(), v.end(), x) == v.end())
      v.push_back(x);
  }
  bool end(int v) const { return pins.count(v) || adj.at(v).size() != 2; }
  explicit Skeleton(const Net &n) {
    for (auto p : n.pins) {
      int u = p.y * W + p.x;
      for (int l = 0; l < 2; l++)
        if (p.mask & bit(l))
          pins.insert(u + l * N);
    }
    for (const auto &p : n.paths)
      for (size_t j = 1; j < p.size(); j++) {
        int u = p[j - 1], v = p[j];
        insert(adj[u], v);
        insert(adj[v], u);
      }
    for (auto &[v, nb] : adj)
      if (end(v))
        for (int to : nb) {
          Path p{v, to};
          while (!end(p.back())) {
            auto &b = adj.at(p.back());
            p.push_back(b[0] == p[p.size() - 2] ? b[1] : b[0]);
          }
          if (p.front() < p.back())
            links.push_back(std::move(p));
        }
  }
};
struct Groups {
  unordered_map<int, int> parent;
  int root(int x) {
    int z = x;
    while (parent.at(z) != z)
      z = parent.at(z);
    while (x != z) {
      int t = parent[x];
      parent[x] = z;
      x = t;
    }
    return z;
  }
  void join(int u, int v) {
    parent.emplace(u, u);
    parent.emplace(v, v);
    parent[root(u)] = root(v);
  }
  explicit Groups(const Net &n) {
    for (auto p : n.pins) {
      int u = p.y * W + p.x;
      if (p.mask & 1)
        parent.emplace(u, u);
      if (p.mask & 2)
        parent.emplace(u + N, u + N);
      if (p.mask == 3)
        join(u, u + N);
    }
    for (auto &p : n.paths)
      for (size_t k = 1; k < p.size(); ++k)
        join(p[k - 1], p[k]);
  }
  bool complete() {
    int u = root(parent.begin()->first);
    for (auto [v, _] : parent)
      if (root(v) != u)
        return false;
    return true;
  }
};

// Weighted, multi-source A* to *any* contact on the opposite component.
// Bounding boxes on each layer give lower bounds, not fixed anchor points.
bool bridge(Net &a, const Path &src, const Path &dst, int viaPrice, int limit) {
  ++joins;
  ++stamp;
  ++serial;
  int x0[] = {W, W}, x1[] = {-1, -1}, y0[] = {H, H}, y1[] = {-1, -1};
  for (int v : dst) {
    int l = v / N, x = v % W, y = pos(v) / W;
    targets[v] = serial;
    x0[l] = min(x0[l], x);
    y0[l] = min(y0[l], y);
    x1[l] = max(x1[l], x);
    y1[l] = max(y1[l], y);
  }
  priority_queue<Item> pq;
  auto add = [&](int v, int cost, int prev) {
    auto &s = trees[v];
    if (cost > limit || (s.stage == stamp && s.dist <= cost))
      return;
    int x = v % W, y = pos(v) / W, h = limit + 1;
    for (int l = 0; l < 2; l++)
      if (x1[l] >= 0) {
        int dx = max({0, x0[l] - x, x - x1[l]}), dy = max({0, y0[l] - y, y - y1[l]});
        h = min(h, oct(dx, dy) + (l == v / N ? 0 : viaPrice));
      }
    if (cost + h > limit)
      return;
    s = {stamp, cost, prev};
    pq.push({cost + h, cost, v});
  };
  for (int v : src)
    add(v, 0, -1);
  int end = -1;
  while (!pq.empty()) {
    auto c = pq.top();
    pq.pop();
    int v = c.node;
    if (trees[v].dist != c.cost)
      continue;
    if (targets[v] == serial) {
      end = v;
      break;
    }
    int last = trees[v].prev;
    for (int j = 0; j < 8; j++) {
      int b = v + moves[j];
      if (!allowed(a.id, b) || b == last)
        continue;
      int d = c.cost + (j < 4 ? 10 : 14);
      if (trees[b].stage == stamp && trees[b].dist <= d)
        continue;
      int turn = (last >= 0 && v - last != moves[j] && abs(v - last) != N) ? 7 : 0;
      add(b, d + turn, v);
    }
    int u = pos(v), b = v < N ? v + N : v - N;
    if (!a.front && c.cost + viaPrice <= limit && allowed(a.id, NN + u) && allowed(a.id, b) &&
        !board[NN + u].self)
      add(b, c.cost + viaPrice, v);
  }
  if (end < 0)
    return false;
  Path line;
  for (int v = end; v != -1; v = trees[v].prev)
    line.push_back(v);
  a.paths.push_back(std::move(line));
  return true;
}
void markDrills(const Net &a, int value) {
  for (int u : a.holes)
    for (int d : vv)
      if (u + d >= 0 && u + d < N)
        board[NN + u + d].self = value;
}
bool valid(Net &a) {
  if (a.paths.empty() || blockers(a) & ~released)
    return false;
  for (int i = 0; i < int(a.holes.size()); i++)
    for (int j = 0; j < i; j++) {
      int v = a.holes[i], u = a.holes[j];
      if (hypot(u % W - v % W, u / W - v / W) <= 16)
        return false;
    }
  return Groups(a).complete();
}
void installOne(Net &a) {
  int i = a.id;
  paint(a);
  update(a, -1);
  for (int u : nets[i].shadow)
    owner[u] &= ~bit(i);
  for (int u : a.shadow)
    owner[u] |= bit(i);
  nets[i] = std::move(a);
}

int edits = 0;
void exchange(int i, double lambda, double &slack) {
  released = bit(i);
  bool changed = true;
  for (int round = 0; changed && round < 9 && !over(); round++) {
    changed = false;
    const Net &base = nets[i];
    Measure before = measure(base);
    Skeleton graph(base);
    // Fully reconstruct the two residual components after cutting a link.
    // Rebuild junctions after every accepted exchange.
    for (size_t k = 0; k < graph.links.size() && !over(); k++) {
      auto &e = graph.links[k];
      if (e.size() < 6 && abs(e.front() - e.back()) != N)
        continue;
      Net n;
      n.id = i;
      n.pins = base.pins;
      n.front = base.front;
      n.paths = graph.links;
      n.paths.erase(n.paths.begin() + k);
      Groups g(n);
      if (!g.parent.count(e.front()) || !g.parent.count(e.back()))
        continue;
      int head = g.root(e.front());
      occupy(n);
      if (g.root(e.back()) != head) {
        VI s, d;
        for (int v : n.tracks)
          (g.root(v) == head ? s : d).push_back(v);
        if (s.size() > d.size())
          s.swap(d);
        int price = int(200 * lambda);
        int limit = int(200 * (before.price(lambda) - measure(n).price(lambda))) + 200;
        markDrills(n, 1);
        bool ok = bridge(n, s, d, price, limit);
        markDrills(n, 0);
        if (!ok)
          continue;
        occupy(n);
      }
      Measure m = measure(n);
      if (m.vias > before.vias || m.mm - before.mm > slack + 1e-8 ||
          m.price(lambda) >= before.price(lambda) - 1e-5 || !valid(n))
        continue;
      slack += before.mm - m.mm;
      installOne(n);
      changed = true;
      edits++;
      break;
    }
  }
  released = 0;
}
// Whole-tree conflict domains. Minimize via count under a hard length cap.
// Losing all alternatives of another net is an immediate rejection.
// For any nonnegative p, sum min(mm + p*via) bounds every completion.
// The bounds also apply to coupled candidates, which can only cost more.
using ViaCaps = array<int, 64>;
struct Portfolio {
  Bank bank{2, 0};
  using Pick = array<int, 64>;
  array<vector<Measure>, 64> cost;
  Pick best{}, take{};
  Measure score;
  double limit;
  int visits = 0, prunes = 0, improvements = 0, collisions = 0;
  bool stop = false;
  const ViaCaps *caps;
  Portfolio(double budget, const ViaCaps *limits = nullptr)
      : score(total()), limit(budget), caps(limits) {
    for (int i = 1; i <= M; i++)
      add(nets[i]);
  }
  void add(Net &n) {
    // A hard per-net cap is applied before building the conflict matrix.
    // The incumbent is feasible by construction and remains option zero.
    if (caps && int(n.holes.size()) > (*caps)[n.id])
      return;
    if (n.paths.empty() || bank.options[n.id].size() >= 62)
      return;
    paint(n);
    bank.offer(n);
    update(n, -1);
    if (bank.options[n.id].size() > cost[n.id].size())
      cost[n.id].push_back(measure(n));
  }
  bool accept(Measure q) const {
    return q.mm <= limit + 1e-8 &&
           (q.vias < score.vias || (q.vias == score.vias && q.mm < score.mm - 1e-6));
  }
  void visit(const Domains &dom, Bits todo, Measure partial) {
    ++visits;
    if (visits > 65000 || (!(visits % 128) && over())) {
      stop = true;
      return;
    }
    if (!todo) {
      if (accept(partial)) {
        score = partial;
        best = take;
        ++improvements;
      }
      return;
    }
    constexpr double p[] = {0, 3, 8, 16, 40};
    double lb[5];
    for (int t = 0; t < 5; t++)
      lb[t] = partial.price(p[t]);
    int first = 0, impact = -1, small = 100, via = partial.vias;
    for (Bits f = todo; f; f &= f - 1) {
      int i = indexOf(f);
      int cnt = pop(dom[i]), v = 10000;
      double low[5] = {1e20, 1e20, 1e20, 1e20, 1e20};
      for (Bits g = dom[i]; g; g &= g - 1) {
        auto q = cost[i][indexOf(g)];
        v = min(v, q.vias);
        for (int t = 0; t < 5; t++)
          low[t] = min(low[t], q.price(p[t]));
      }
      via += v;
      for (int t = 0; t < 5; t++)
        lb[t] += low[t];
      int priority = cost[i][0].vias - v;
      if (cnt < small || (cnt == small && priority > impact)) {
        first = i;
        small = cnt;
        impact = priority;
      }
    }
    if (via > score.vias || lb[0] > limit + 1e-8) {
      prunes++;
      return;
    }
    bool fewer = via < score.vias, shorter = true;
    for (int t = 0; t < 5; t++) {
      if (lb[t] > limit + p[t] * (score.vias - 1) + 1e-8)
        fewer = false;
      if (lb[t] >= score.price(p[t]) - 1e-6)
        shorter = false;
    }
    if (!fewer && !shorter) {
      ++prunes;
      return;
    }
    int i = first;
    todo &= ~bit(i);
    vector<pair<double, int>> rank;
    for (Bits g = dom[i]; g; g &= g - 1) {
      int k = indexOf(g);
      auto &ban = bank.options[i][k].ban;
      double lost = 0;
      bool impossible = false;
      for (Bits h = todo; h; h &= h - 1) {
        int j = indexOf(h);
        auto cut = dom[j] & ban[j];
        if (cut == dom[j]) {
          impossible = true;
          break;
        }
        if (cut)
          lost += double(pop(cut)) / pop(dom[j]);
      }
      if (!impossible)
        rank.emplace_back(cost[i][k].price(9) + 1.6 * lost, k);
      else
        collisions++;
    }
    sort(rank.begin(), rank.end());
    for (auto [key, k] : rank) {
      Domains rest = dom;
      for (Bits h = todo; h; h &= h - 1) {
        int j = indexOf(h);
        rest[j] &= ~bank.options[i][k].ban[j];
      }
      take[i] = k;
      auto next = partial;
      next += cost[i][k];
      visit(rest, todo, next);
      if (stop)
        return;
    }
  }
  void solve() {
    auto d = bank.root;
    // Remove choices unsupported by ANY compatible choice for another net.
    bool changed = true;
    while (changed) {
      changed = false;
      for (int i = 1; i <= M; i++)
        for (Bits a = d[i]; a; a &= a - 1) {
          int k = indexOf(a);
          for (int j = 1; j <= M; j++)
            if (i != j && !(d[j] & ~bank.options[i][k].ban[j])) {
              d[i] &= ~bit(k);
              changed = true;
              collisions++;
              break;
            }
        }
    }
    visit(d, active, {});
    if (!improvements)
      return;
    for (int i = 1; i <= M; i++)
      if (best[i])
        for (int u : nets[i].shadow)
          owner[u] &= ~bit(i);
    for (int i = 1; i <= M; i++)
      if (best[i]) {
        auto &n = nets[i];
        n.paths = bank.options[i][best[i]].paths;
        occupy(n);
        assert(!blockers(n) && Groups(n).complete());
        paint(n);
        update(n, -1);
        for (int u : n.shadow)
          owner[u] |= bit(i);
      }
  }
};

// Add the nearest reachable physical terminal, measured along legal copper.
// Existing labels are upper bounds after adding zero-distance sources. Restart
// when installing a via: its drill exclusion can invalidate old labels.
vector<int> pinAt;
bool prim(Net &n, int first, int penalty, double cutoff) {
  int i = n.id, count = int(n.pins.size());
  Path seeds;
  auto nodes = [&](int k, auto fn) {
    auto p = n.pins[k];
    int u = p.x + p.y * W;
    if (p.mask & 1)
      fn(u);
    if (p.mask & 2)
      fn(u + N);
  };
  for (int k = 0; k < count; k++)
    nodes(k, [&](int v) { pinAt[v] = k; });
  priority_queue<Item> pq;
  ++stamp;
  auto add = [&](int u, int cost, int parent) {
    auto &t = trees[u];
    if (t.stage == stamp && t.dist <= cost)
      return;
    t = {stamp, cost, parent};
    pq.push({cost, cost, u});
  };
  auto attach = [&](int k) {
    nodes(k, [&](int u) {
      pinAt[u] = -1;
      seeds.push_back(u);
      add(u, 0, -1);
    });
    --count;
  };
  attach(first);
  int steps = 0;
  while (count && !pq.empty()) {
    if ((++steps & 16383) == 0 && elapsed() >= cutoff)
      break;
    auto c = pq.top();
    pq.pop();
    int u = c.node;
    if (trees[u].dist != c.cost)
      continue;
    int j = pinAt[u];
    if (j >= 0) {
      Path p;
      bool drill = false;
      for (int v = u; v != -1; v = trees[v].prev) {
        p.push_back(v);
        seeds.push_back(v);
        int b = trees[v].prev;
        if (b != -1 && abs(b - v) == N) {
          n.holes.push_back(pos(v));
          drill = true;
        }
      }
      if (p.size() > 1)
        n.paths.push_back(p);
      if (drill) {
        markDrills(n, 1);
        ++stamp;
        pq = {};
        for (int v : seeds)
          add(v, 0, -1);
      } else
        for (int v : p)
          add(v, 0, -1);
      attach(j);
      continue;
    }
    int last = trees[u].prev;
    for (int k = 0; k < 8; k++) {
      int v = u + moves[k];
      if (!allowed(i, v) || v == last)
        continue;
      int d = c.cost + (k < 4 ? 10 : 14);
      if (trees[v].stage == stamp && trees[v].dist <= d)
        continue;
      add(v, d + ((last >= 0 && u - last != moves[k]) ? 12 : 0), u);
    }
    int z = pos(u), v = u < N ? u + N : u - N;
    if (!n.front && !board[z + NN].self && allowed(i, z + NN) && allowed(i, v))
      add(v, c.cost + penalty, u);
  }
  for (int k = 0; k < int(n.pins.size()); k++)
    nodes(k, [&](int v) { pinAt[v] = -1; });
  markDrills(n, 0);
  if (count || n.paths.empty())
    return false;
  occupy(n);
  return valid(n);
}
void localPlans(Portfolio &pool, int pass, double cutoff) {
  auto order = members(active);
  stable_sort(order.begin(), order.end(),
              [](int a, int b) { return nets[a].holes.size() > nets[b].holes.size(); });
  conflict = -1;
  turn_cost = 1;
  greed = 1.01;
  for (int i : order) {
    if (elapsed() >= cutoff)
      break;
    auto &base = nets[i];
    if (base.pins.size() < 3)
      continue;
    released = bit(i);
    Net t;
    t.id = i;
    t.front = base.front;
    t.pins = base.pins;
    int seed = pass == 0 ? int(base.pins.size() / 2) : gen() % base.pins.size();
    if (prim(t, seed, pass == 0 ? 1250 : 2600, cutoff))
      pool.add(t);
  }
  released = 0;
}

// Generate competing complete trees. Old owners are released for this sandbox
// only. Occupancy, negotiation history and forbidden drills are removed again
// before a single compatible assignment can be installed.
void propose(Portfolio &pool, int pass, int rounds, double cutoff) {
  auto order = members(active);
  released = active;
  clearHistory();
  for (int i : order) {
    work[i] = nets[i];
    update(work[i], 1);
  }
  stable_sort(order.begin(), order.end(),
              [](int i, int j) { return nets[i].pins.size() > nets[j].pins.size(); });
  for (int r = 0; r < rounds && elapsed() < cutoff; r++) {
    if (r)
      shuffle(order.begin(), order.end(), gen);
    conflict = min(52, 6 + r * 3);
    via_cost = pass == 0 ? 168 : 245;
    turn_cost = pass == 0 ? 2 : 1;
    greed = 1.11;
    for (int i : order) {
      if (elapsed() >= cutoff)
        break;
      if (r && !work[i].clash)
        continue;
      auto &old = work[i];
      if (!r && pass == 0 && int(old.holes.size()) == refine::minimum(old))
        continue;
      Net t;
      t.id = i;
      t.front = old.front;
      t.pins = old.pins;
      update(old, -1);
      if (route(t, gen() % t.pins.size()) && !t.paths.empty() && Groups(t).complete()) {
        pool.add(t);
        old = std::move(t);
      }
      update(old, 1);
    }
    int clashes = 0;
    for (int i : order) {
      work[i].clash = numClashes(i, true);
      clashes += work[i].clash;
    }
    if (!clashes)
      break;
  }
  for (int i : order)
    drop(i);
  clearHistory();
  released = 0;
}

void run(double until, bool joint = true, bool guarded = false) {
  assert(active == ((bit(M + 1) - 1) & ~bit(0)) && released == 0);
  ofstream report(folder + "/topology.csv");
  report << "stage,candidates,nodes,prunes,conflicts,improvements,capped,transfers,searches,vias,"
            "mm,seconds\n";
  report.precision(12);
  auto record = [&](string name, Portfolio *pool = nullptr) {
    auto m = total();
    report << name << ",";
    if (pool)
      report << pool->bank.volume() << "," << pool->visits << "," << pool->prunes << ","
             << pool->collisions << "," << pool->improvements << "," << pool->stop;
    else
      report << "0,0,0,0,0,0";
    report << "," << edits << "," << joins << "," << m.vias << "," << m.mm << "," << elapsed()
           << endl;
  };
  record("input");
  secondsCap = until;
  targets.assign(NN, 0);
  pinAt.assign(NN, -1);
  auto order = members(active);
  stable_sort(order.begin(), order.end(),
              [](int i, int j) { return nets[i].pins.size() > nets[j].pins.size(); });
  ViaCaps caps{};
  for (int i : order)
    caps[i] = int(nets[i].holes.size());
  double limit = total().mm, slack = 0;
  for (int stage = 0; stage < 3 && !over(); stage++) {
    if (stage) {
      Portfolio pool(limit, guarded ? &caps : nullptr);
      localPlans(pool, stage - 1, min(until - .5, elapsed() + 5.));
      if (joint)
        propose(pool, stage - 1, 12, min(until - 1., elapsed() + 7.));
      pool.solve();
      slack = limit - total().mm;
      record("pool-" + to_string(stage), &pool);
    }
    for (int i : order)
      if (!over())
        exchange(i, stage ? 16. : 3., slack);
    assert(total().mm <= limit + 1e-6);
    record("exchange-" + to_string(stage));
  }
}
} // namespace topology
