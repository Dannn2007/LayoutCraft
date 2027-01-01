"""Append-only incremental routing from a sealed, partially routed KiCad project."""

import json
import math
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path

from .guarded_route import Session, issue_ids, lost_pairs, project_rules, worker
from .incremental_bank import Bank
from .incremental_exchange import pivot
from .incremental_power import reservation, screen
from .incremental_joint import repair
from .incremental_return import alternatives, split_faces
from .incremental_maze import IslandMaze, check_windows, metrics
from .project import digest, save, sha
from .unified.acceptance import lost_pairs as physical_loss
from .unified import electrical
from .patch_maze import shape
from .unified.boundary import witnesses

COPPER = re.compile(r"(?ms)^\t\((?:segment|via)\n.*?^\t\)\n")
CACHE = re.compile(r"(?ms)^\t\t\(filled_polygon\n.*?^\t\t\)\n")


def frozen(pcb):
    """Unknown KiCad serialization changes fail closed. Retain entire track records."""
    text = pcb.read_text()
    copper = {}
    for block in COPPER.findall(text):
        (uid,) = re.findall(r'\(uuid "([^"]+)"\)', block)
        if uid in copper:
            raise ValueError("Duplicate track UUID")
        copper[uid] = digest(block)
    return digest(CACHE.sub("", COPPER.sub("", text))), copper


def delta_rows(before, after, routes):
    if any(after.get(k) != v for k, v in before.items()):
        raise ValueError("Original track changed")
    new = {k: v for k, v in after.items() if k not in before}

    def key(row):
        n, l, a, b, w, h = row
        return n, l, tuple(sorted((tuple(a), tuple(b)))), round(w, 6), round(h, 6)

    if Counter(map(key, new.values())) != Counter(
        key([n, *r]) for n, rows in routes.items() for r in rows
    ):
        raise ValueError("Unexpected addition or changed route")
    return new


def components(data):
    return {n: len(set(map(tuple, data["physical"][n].values()))) for n in data["groups"]}


def summary(data):
    c = components(data)
    return dict(
        board=data["board"],
        total=len(c),
        complete=sum(v == 1 and not data["opens"].get(n) for n, v in c.items()),
        remaining={n: v for n, v in c.items() if v > 1 or data["opens"].get(n)},
        unconnected=len(data["unconnected_items"]),
        errors=sum(data["errors"].values()),
        warnings=sum(v["severity"] == "warning" for v in data["violations"]),
        parity=len(data["schematic_parity"]),
        tracks=data["tracks"],
        vias=data["vias"],
    )


def evaluate(before, after, targets, exact):
    if before["physical"].keys() != after["physical"].keys() or any(
        pads.keys() != after["physical"][n].keys() for n, pads in before["physical"].items()
    ):
        raise ValueError("Physical pin identity changed")
    old, new = components(before), components(after)
    losses = physical_loss(before["physical"], after["physical"])
    split = lost_pairs(before["groups"], after["groups"])
    changed = [n for n in exact if before["pour_hash"][n] != after["pour_hash"].get(n)]
    extra = {
        k: list((issue_ids(after[k]) - issue_ids(before[k])).elements())
        for k in ("violations", "schematic_parity")
    }

    # Ratsnest endpoints can move on a repaired net. Require a strict reduction
    # on every target, no new endpoint pairs elsewhere and no physical split.
    def others(data):
        return [
            o
            for o in data["unconnected_items"]
            if not any("[" + n + "]" in it["description"] for it in o["items"] for n in targets)
        ]

    # Ratsnest edges are a drawing of a spanning forest, not terminal identities.
    # Only reclassify a changed edge when its net and both UUIDs are accounted for.
    shifts = list((issue_ids(others(after)) - issue_ids(others(before))).elements())
    extra["other_opens"] = []
    reassigned = []

    def owner_table(data):
        return {uid: n for n, pads in data["physical"].items() for uid in pads} | data.get(
            "track_nets", {}
        )

    old_owner, new_owner = owner_table(before), owner_table(after)
    for edge in shifts:
        ids = edge[2]
        names = {new_owner.get(uid) for uid in ids}
        if (
            len(names) != 1
            or None in names
            or len(ids) != 2
            or any(old_owner.get(uid) != new_owner[uid] for uid in ids)
        ):
            extra["other_opens"].append(edge)
            continue
        n = next(iter(names))
        if (
            n not in old
            or n in targets
            or n not in before["opens"]
            or after["opens"].get(n, 0) > before["opens"][n]
        ):
            extra["other_opens"].append(edge)
            continue
        # A move of a reported edge cannot by itself prove a new break.
        # Unanchored track-only islands have no equivalence proof here.
        if any(
            uid not in before["physical"][n] and uid not in before.get("attached", {})
            for uid in ids
        ):
            extra["other_opens"].append(edge)
            continue
        reassigned.append(dict(net=n, objects=ids))
    detached = []
    for uid, root in before.get("attached", {}).items():
        net = old_owner[uid]
        next_root = after.get("attached", {}).get(uid)
        if next_root is None or root not in after["physical"][net][next_root]:
            detached.append(uid)
    gain = {n: old[n] - new[n] for n in targets}
    stalled = [
        n
        for n in targets
        if gain[n] <= 0
        or after["opens"].get(n, 0) >= before["opens"].get(n, 0)
        or (new[n] == 1 and after["opens"].get(n))
    ]
    increased = [n for n, count in after["opens"].items() if count > before["opens"].get(n, 0)]
    passed = bool(gain) and not (
        losses or split or detached or stalled or increased or changed or any(extra.values())
    )
    return dict(
        passed=passed,
        merges=gain,
        stalled=stalled,
        increased=increased,
        lost_physical_pairs=losses,
        lost_pairs=split,
        detached_tracks=detached,
        reassigned_ratsnest=reassigned,
        changed_pours=changed,
        new_issues=extra,
    )


def policy_for(config, geo, rules):
    cfg = dict(config)
    unknown = set(cfg) - {
        "protected",
        "exact_pours",
        "power_sheets",
        "top_only",
        "path_limits",
        "no_via_bodies",
        "mask_windows",
        "rear_copper",
        "min_width",
        "project_sha256",
        "input_sha256",
    }
    if unknown:
        raise ValueError("Unknown incremental policy fields: " + str(sorted(unknown)))
    for key in ("protected", "top_only", "exact_pours"):
        names = cfg.setdefault(key, sorted(geo["pours"]) if key == "exact_pours" else [])
        if not isinstance(names, list) or any(not n or n not in geo["groups"] for n in names):
            raise ValueError("Unknown net for " + key)
    power = cfg.get("power_sheets", [])
    if not isinstance(power, list) or any(
        not isinstance(n, str) or n not in cfg["protected"]
        or not any(pg for _, pg in geo["pours"].get(n, []))
        for n in power
    ):
        raise ValueError("Power sheets require protected nets with copper fills")
    for n in cfg["exact_pours"]:
        if not any(pg for _, pg in geo["pours"].get(n, [])):
            raise ValueError("Missing protected fill: " + n)
    for body in cfg.get("no_via_bodies", []):
        x, y = body["size_mm"]
        if body["ref"] not in geo["footprints"] or not all(
            math.isfinite(v) and v > 0 for v in (x, y)
        ):
            raise ValueError("Invalid no-via body")
    for key in ("mask_windows", "rear_copper"):
        for x, y, u, v in cfg.get(key, []):
            if not (x < u and y < v and all(map(math.isfinite, (x, y, u, v)))):
                raise ValueError("Invalid window")
    width = cfg.setdefault("min_width", rules["width"])
    if not (
        0 < width <= rules["width"]
        and width >= rules["minimum"]
        and abs(width - round(width, 6)) < 1e-10
    ):
        raise ValueError("Invalid minimum width")
    electrical.parse({k: cfg[k] for k in ("top_only", "path_limits") if k in cfg}, geo["groups"])
    cfg["gap"] = rules["clearance"]
    return cfg


def attachments(geo, data):
    data["track_nets"] = {uid: row[0] for uid, row in geo["tracks"].items()}
    data["attached"] = {
        uid: root for root, _, uid in geo["anchors"] if root is not None and uid in geo["tracks"]
    }


def review_risk(before, after, cfg):
    """Copper loss on a protected plane requires review even if no pair was split."""
    rows = []
    for n in sorted(set(cfg["protected"]) & before["pours"].keys()):
        if before["pours"][n] == after["pours"].get(n):
            continue
        for l in (0, 1):

            def region(g):
                return shape(
                    [
                        polygon
                        for layer, polys in g["pours"].get(n, [])
                        if layer == l
                        for polygon in polys
                    ]
                )

            a, b = region(before), region(after)
            removed = a.difference(b).area
            if removed > 1e-12:
                rows.append(
                    dict(net=n, layer=l, removed_mm2=removed, before_mm2=a.area, after_mm2=b.area)
                )
    return rows


def feedback(geo, data, search, pending, timeout):
    """Return physical witnesses, including repeated logical pads, bound to the final parent."""
    labels = {}
    for (kind, _, _, pin, _), (_, ends, uid) in zip(geo["items"], geo["anchors"]):
        if kind == "pad":
            labels[uid] = dict(pin=pin, mm=ends[0], uuid=uid)
    out = {}
    for n in pending:
        records = [r for r in search if r["net"] == n and r["parent"] == data["board"]]
        pins = sorted(set(map(tuple, data["physical"][n].values())))
        reason = "NO_ACCEPTED_COMBINATION" if any(r["key"] for r in records) else "NO_PATH_FOUND"
        if not records:
            reason = "NOT_SEARCHED"
        out[n] = dict(
            status="TIMEOUT" if timeout else reason,
            tried_grids_mm=sorted({r["step"] for r in records}),
            groups=[[labels[uid] for uid in part] for part in pins],
        )
    return out


class Incremental(Session):
    def __init__(self, pcb, out, policy, nets, seconds, strategy="joint"):
        if strategy not in ("joint", "exchange", "certified", "negotiated", "pool", "legacy"):
            raise ValueError("Unknown incremental strategy")
        self.strategy = strategy
        self.joint = []
        self.exchange = []
        self.start = time.monotonic()
        self.deadline = self.start + seconds
        pcb = Path(pcb).resolve()
        pro = pcb.with_suffix(".kicad_pro")
        if (
            pcb.suffix != ".kicad_pcb"
            or not pcb.is_file()
            or not pcb.with_suffix(".kicad_sch").is_file()
            or not 10 <= seconds <= 3600
        ):
            raise ValueError(
                "Expected a KiCad project with matching root schematic and 10–3600 seconds"
            )
        if pcb.with_suffix(".kicad_dru").exists():
            raise ValueError("Custom rules require separate verification")
        if (
            not isinstance(policy, dict)
            or type(seconds) not in (int, float)
            or not math.isfinite(seconds)
        ):
            raise ValueError("Bad incremental routing parameters")
        self.rules = project_rules(pro)
        if (
            min(self.rules["diameter"], self.rules["drill"], self.rules["width"]) <= 0
            or min(self.rules.values()) < 0
        ):
            raise ValueError("Incomplete or negative routing rules")
        self.input = [pcb, pro, *sorted(pcb.parent.glob("*.kicad_sch"))]
        self.input.extend(
            p
            for p in pcb.parent.iterdir()
            if p.is_file()
            and p.name.lower() in ("license", "license.txt", "license.md", "license-cern-ohl-p")
        )
        self.hashes = {p.name: sha(p) for p in self.input}
        self.root = Path(out).resolve()
        self.root.mkdir(parents=True, exist_ok=False)
        self.base = self.stage("baseline")
        if self.hashes[pro.name] != policy.get(
            "project_sha256", self.hashes[pro.name]
        ) or self.hashes[pcb.name] != policy.get("input_sha256", self.hashes[pcb.name]):
            raise ValueError("Source changed while opening project")
        self.context, self.original = frozen(self.base)
        self.trace = []
        self.review_candidates = []
        self.before, self.geo = self.measure(self.base, True)
        self.cfg = policy_for(policy, self.geo, self.rules)
        if self.cfg.get("power_sheets") and strategy != "exchange":
            raise ValueError("Power sheet protection requires exchange strategy")
        self.initial_geo = self.geo
        self.initial_electrical = electrical.incremental(self.cfg, self.geo)
        save(self.root / "baseline" / "electrical.json", self.initial_electrical)
        self.protect = (
            set(self.cfg["protected"]) | set(self.cfg["exact_pours"]) | set(self.geo["pours"])
        )
        if (
            isinstance(nets, str)
            or set(nets) - self.before["groups"].keys()
            or set(nets) & self.protect
        ):
            raise ValueError("Requested unknown or protected target")
        self.requested = set(nets) if nets else self.before["groups"].keys() - self.protect
        self.targets = self.opened(self.before)
        self.current, self.parent = self.before, self.base
        self.search = []
        self.attempt = 0
        self.stage_no = 0
        save(
            self.root / "scope.json",
            dict(
                input=self.hashes,
                seconds=seconds,
                strategy=strategy,
                policy=self.cfg,
                rules=self.rules,
                targets=self.targets,
                protected=sorted(self.protect),
                fixed=self.context,
                frozen_tracks=len(self.original),
            ),
        )
        isolation = []
        for body in self.cfg.get("no_via_bodies", []):
            center, angle = self.geo["footprints"][body["ref"]]
            geo = dict(self.geo, body=dict(center=center, angle=angle, size=body["size_mm"]))
            minimum = json.loads(pro.read_text())["board"]["design_settings"]["rules"][
                "min_clearance"
            ]
            if minimum > 0.001:
                # Diagnostic only. A blank-board witness cannot rule out existing bridges.
                isolation.extend(witnesses(geo, minimum))
        self.enclosures = isolation
        save(self.root / "pad-enclosures.json", isolation)

    def opened(self, state):
        return sorted(n for n, c in components(state).items() if c > 1 and n in self.requested)

    def read_geometry(self, pcb, initial):
        context, records = frozen(pcb)
        if context != self.context or any(records.get(k) != v for k, v in self.original.items()):
            raise ValueError("Frozen geometry or serialized old track changed")
        g = worker(pcb, "", "islands", self.left())
        if g["tracks"].keys() != records.keys():
            raise ValueError("Serialized track inventory mismatch")
        return g

    def measure(self, pcb, initial=False):
        data, g = super().measure(pcb, initial)
        v = sum(t[1] == 2 for t in g["tracks"].values())
        data.update(tracks=len(g["tracks"]) - v, vias=v)
        attachments(g, data)
        save(pcb.parent / "summary.json", summary(data))
        return data, g

    def trial(self, bank, keys):
        # Keep the original review branch as fallback. A correction is a sibling
        # of it, never an edit to the old copper or an automatic publication.
        parent = self.parent, self.current, self.geo
        initial = self._trial(bank, keys)
        check = initial[0]
        losses = check.get("face_splits", [])
        if (not check["passed"] and not check.get("blocked_face")) or not losses or not all(
            bank.rows[k]["full"] for k in keys
        ):
            return initial
        fallback = self.parent, self.current, self.geo
        audit = dict(
            parent=parent[1]["board"], initial=self.parent.parent.name, splits=losses, tries=[]
        )
        file = self.root / f"return-{self.attempt:02d}.json"
        try:
            for new_keys, meta in alternatives(parent[2], self.cfg, bank, keys, losses, self.left):
                self.parent, self.current, self.geo = parent
                result = self._trial(bank, new_keys)
                meta.update(
                    branch=f"try-{self.attempt:02d}",
                    passed=result[0]["passed"],
                    splits=result[0].get("face_splits", []),
                )
                audit["tries"].append(meta)
                if meta["passed"] and not meta["splits"]:
                    fallback = self.parent, self.current, self.geo
                    return result
                if len(audit["tries"]) >= 3:
                    break
            return initial
        finally:
            self.parent, self.current, self.geo = fallback
            audit["selected"] = self.parent.parent.name
            save(file, audit)

    def _trial(self, bank, keys):
        self.attempt += 1
        name = f"try-{self.attempt:02d}"
        pcb = self.stage(name)
        routes = {bank.rows[k]["net"]: bank.rows[k]["route"] for k in keys}
        if routes.keys() - set(self.opened(self.current)):
            raise ValueError("Unexpected target")
        # Check all proposals before starting a writer. KiCad/DRC will adjudicate the actual geometry again.
        if any(
            w < self.cfg["min_width"] - 1e-9
            for rows in routes.values()
            for layer, _, _, w, _ in rows
            if layer != 2
        ):
            raise ValueError("Below authorized trace width")
        save(pcb.parent / "routes.json", routes)
        if sha(self.parent) != self.current["board"]:
            raise ValueError("Rollback parent changed")
        shutil.copyfile(self.parent, pcb)
        worker(pcb, "", "append", self.left(), file=str(pcb), routes=routes)
        shutil.copyfile(self.base.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_pro"))
        after, geo = self.measure(pcb)
        added = delta_rows(self.geo["tracks"], geo["tracks"], routes)
        verified = {n: [] for n in routes}
        for n, *row in added.values():
            verified[n].append(row)
        check = evaluate(self.current, after, routes, self.cfg["exact_pours"])
        try:
            check_windows(geo, self.cfg, verified)
        except ValueError as exc:
            check.update(passed=False, window_violation=str(exc))
        guard = electrical.incremental(self.cfg, geo)
        check["electrical"] = guard
        check["protected_fill_loss"] = review_risk(self.initial_geo, geo, self.cfg)
        check["requires_review"] = bool(check["protected_fill_loss"] or guard["failures"])
        if set(guard["failures"]) - set(self.initial_electrical["failures"]):
            check["passed"] = False
        if self.cfg.get("power_sheets"):
            check["power"] = screen(self.initial_geo, geo, self.cfg["power_sheets"], self.left)
            if not all(item["passes"] for item in check["power"]):
                check.update(passed=False, blocked_power=True)
        if (self.strategy == "exchange" or (self.strategy == "joint" and check["passed"])) and check["protected_fill_loss"]:
            check["face_splits"] = split_faces(self.initial_geo, geo, check["protected_fill_loss"])
            if self.strategy == "exchange" and check["face_splits"]:
                check.update(passed=False, blocked_face=check["passed"])
        # A board with unresolved issues may be useful evidence. Never select it as a parent.
        if (
            not check["passed"]
            and not check["lost_physical_pairs"]
            and not check["lost_pairs"]
            and not check["detached_tracks"]
            and not check["stalled"]
            and not check["increased"]
            and not check["changed_pours"]
            and not check["new_issues"]["other_opens"]
            and not check["new_issues"]["schematic_parity"]
            and check["new_issues"]["violations"]
            and all(r[1] == "warning" for r in check["new_issues"]["violations"])
            and not check.get("window_violation")
            and not check.get("blocked_power")
            and not check.get("face_splits")
        ):
            self.review_candidates.append(
                dict(
                    branch=name,
                    board=after["board"],
                    after=summary(after),
                    reason="UNRESOLVED_DRC_WARNINGS",
                    warnings=check["new_issues"]["violations"],
                    changed_ground=check["protected_fill_loss"],
                    electrical=guard,
                )
            )
        save(pcb.parent / "check.json", check)
        if sha(self.parent) != self.current["board"]:
            raise ValueError("Rollback parent changed")
        self.log(
            dict(
                branch=name,
                parent=self.current["board"],
                candidate=after["board"],
                status=("REVIEW_BRANCH" if check["requires_review"] else "ACCEPT")
                if check["passed"]
                else "ROLLBACK",
                reassigned_ratsnest=len(check["reassigned_ratsnest"]),
                nets=sorted(routes),
                keys=list(keys),
                bank=bank.describe(),
                lost=check["lost_physical_pairs"],
                changed_pours=check["changed_pours"],
                new_issues={k: len(v) for k, v in check["new_issues"].items()},
                merges=check["merges"],
                metrics={n: metrics(rows) for n, rows in routes.items()},
                after=summary(after),
            )
        )
        if check["passed"]:
            self.parent, self.current, self.geo = pcb, after, geo
        else:
            # Exact combination only. Refilled pours are not generally monotone.
            bank.rejected.add(frozenset(keys))
        return check, after, added

    def optimize(self, targets):
        bank = Bank(self.rules)
        pairs = set()
        blocked = {n: [] for n in targets}
        grids = {}
        reserves = {}
        pitches = {}
        # Limit simultaneous search to two physical groups per signal.
        counts = components(self.current)
        pooled = (
            self.strategy != "legacy"
            and len(targets) > 1
            and self.left() > 30
            and all(counts[n] == 2 for n in targets)
        )
        parent = self.current["board"]

        def propose(net, step, seed, price, width, avoid=()):
            self.left()
            cache = (net, step)
            if cache not in grids:
                try:
                    grid = IslandMaze(self.geo, net, self.rules, self.cfg, step)
                    if self.cfg.get("power_sheets"):
                        if step not in reserves:
                            reserves[step] = reservation(grid, self.cfg["power_sheets"], width)
                        wires, holes = reserves[step]
                        allowed, via = grid.layers(width)
                        grid.cache[width] = (allowed & ~wires, via & ~holes)
                    grids[cache] = grid
                except ValueError as exc:
                    if "grid budget" not in str(exc):
                        raise
                    return
            maze = grids[cache]
            route, why = maze.propose(
                width, seed, price, sorted(pairs), avoid, blocked[net], self.left
            )
            key = bank.add(net, route, maze.gain, len(maze.roots)) if route else None
            if key:
                pitches[key] = step
            self.search.append(
                dict(
                    parent=parent,
                    net=net,
                    step=step,
                    width=width,
                    seed=seed,
                    via_price=price,
                    status=why,
                    groups=len(maze.roots),
                    gain=maze.gain if route else 0,
                    avoid=len(avoid),
                    key=key,
                    witnesses=sorted(pairs),
                    blocked=list(blocked[net]),
                )
            )
            save(self.root / "search.json", self.search)

        def submit(keys):
            if self.strategy == "exchange" and pooled:
                proposed = pivot(self.cfg, bank, keys, grids, self.left, self.exchange)
                save(self.root / "exchange.json", self.exchange)
                if proposed:
                    trial = self.attempt + 1
                    result = self.trial(bank, proposed)
                    self.exchange[-1].update(first_attempt=trial, passed=result[0]["passed"])
                    save(self.root / "exchange.json", self.exchange)
                    if result[0]["passed"]:
                        return result
            return self.trial(bank, keys)

        low = self.cfg["min_width"]
        for turn, (pitch, price) in enumerate(((0.05, 3), (0.05, 5), (0.04, 2), (0.025, 3))):
            full = {row["net"] for row in bank.rows.values() if row["full"]}
            for n in targets:
                if not pooled and n in full and not bank.rejected and turn > 0:
                    continue
                propose(n, pitch, turn, price, low)
            keys = bank.choose(self.left)
            # Negotiate around the actual routes that removed the last options.
            selected = {bank.rows[k]["net"] for k in keys}
            for n in targets:
                if n in selected:
                    continue
                rivals = [k for k in keys if any(bank.rows[v]["net"] == n for v in bank.edges[k])]
                if rivals:
                    propose(
                        n,
                        pitch,
                        turn,
                        price,
                        low,
                        [r for k in rivals for r in bank.rows[k]["route"]],
                    )
                    alternative = next((row for row in bank.rows.values() if row["net"] == n), None)
                    if alternative:
                        for k in rivals[:2]:
                            propose(
                                bank.rows[k]["net"], pitch, turn, price, low, alternative["route"]
                            )
            # Domains without a single complete tree do not disable conflict
            # resolution for the remaining two-island signals.
            scope = targets
            if pooled and self.strategy == "exchange" and turn == 3:
                scope = sorted({r["net"] for r in bank.rows.values() if r["full"]})
            if pooled and len(bank.choose(self.left)) < len(scope):
                if turn < 3 and self.left() > 22:
                    continue
                if (
                    turn == 3
                    and self.strategy != "pool"
                    and self.left() > 14
                    and len(scope) <= 8
                    and {row["net"] for row in bank.rows.values()} == set(scope)
                    and all(row["full"] for row in bank.rows.values())
                    and not pairs
                    and not any(blocked.values())
                ):
                    by_net = {n: {s: m for (k, s), m in grids.items() if k == n} for n in scope}
                    log = dict(
                        parent=parent,
                        bank=bank.describe(),
                        width=low,
                        cost_scope="off-catalog signals before same-face review",
                        proof_scope="fixed static grids, two physical groups per signal",
                    )
                    started = time.monotonic()
                    witness = repair(
                        bank,
                        by_net,
                        pitches,
                        low,
                        self.left,
                        self.strategy in ("joint", "certified", "exchange"),
                        log,
                    )
                    log["search_seconds"] = round(time.monotonic() - started, 4)
                    self.joint.append(log)
                    save(self.root / "joint.json", self.joint)
                    if witness:
                        log["branch"] = f"try-{self.attempt + 1:02d}"
                        check, _, _ = submit(witness)
                        log.update(
                            passed=check["passed"],
                            selected=self.parent.parent.name if check["passed"] else None,
                        )
                        if check["passed"]:
                            selected = json.loads((self.parent.parent / "routes.json").read_text())
                            log["selected_refreshed"] = sorted(
                                n
                                for n, x in selected.items()
                                if digest([n, sorted(x)]) not in log["catalog"][n]
                            )
                        save(self.root / "joint.json", self.joint)
                        if check["passed"]:
                            return True
            for _ in range(2):
                keys = bank.choose(self.left)
                if not keys:
                    break
                check, after, added = submit(keys)
                if check["passed"]:
                    return True
                learned = set()
                for n, a, b in check["lost_pairs"]:
                    if n not in learned and (n, a, b) not in pairs:
                        pairs.add((n, a, b))
                        learned.add(n)
                for v in after["violations"]:
                    if not set(issue_ids([v])).intersection(check["new_issues"]["violations"]):
                        continue
                    for item in v["items"]:
                        uid = item.get("uuid")
                        if uid in added:
                            blocked[added[uid][0]].append([item["pos"]["x"], item["pos"]["y"]])
                if learned:
                    break
            if not pooled:
                grids.clear()
        return False

    def run(self):
        timeout = False
        try:
            for _ in range(12):
                active = self.opened(self.current)
                if not active:
                    break
                # Bound the portfolio independently of board size. Continue past
                # an unrepairable batch and rebuild all domains after any commit.
                if self.strategy == "exchange":
                    counts = components(self.current)
                    # Look across legacy batch boundaries, isolate partial trees.
                    blocks = ([n for n in active if counts[n] == 2],
                              [n for n in active if counts[n] != 2])
                    batches = (block[i:i+16] for block in blocks for i in range(0, len(block), 16))
                else:
                    batches = (active[i:i+8] for i in range(0, len(active), 8))
                if not any(self.optimize(batch) for batch in batches):
                    break
                self.stage_no += 1
        except (TimeoutError, subprocess.TimeoutExpired):
            timeout = True
        if (
            any(sha(p) != self.hashes[p.name] for p in self.input)
            or sha(self.base) != self.before["board"]
        ):
            raise ValueError("Input changed during run")
        pending = self.opened(self.current)
        status = "NO_PROGRESS" if self.targets else "NO_TARGETS"
        result = dict(
            engine="local-incremental",
            before=summary(self.before),
            after=summary(self.current),
            targets=self.targets,
            fixed=sorted(set(self.targets) - set(pending)),
            pending=pending,
            excluded=sorted(set(summary(self.before)["remaining"]) & self.protect),
            attempts=self.attempt,
            quarantined=self.review_candidates,
            commits=self.stage_no,
            timeout=timeout,
            current=self.current["board"],
            elapsed=round(time.monotonic() - self.start, 3),
        )
        guard = electrical.incremental(self.cfg, self.geo)
        impact = review_risk(self.initial_geo, self.geo, self.cfg)
        review = bool(impact or not guard["passed"])
        result.update(electrical=guard, protected_fill_loss=impact, head_changed=False)
        if self.parent != self.base:
            if sha(self.parent) != self.current["board"]:
                raise ValueError("Selected branch changed")
            pcb = self.stage("review" if review else "accepted")
            shutil.copyfile(self.parent, pcb)
            if sha(pcb) != result["current"]:
                raise ValueError("Publication mismatch")
            status = "PARTIAL" if pending else "TARGETS_CONNECTED"
            result.update(branch=self.parent.parent.name)
            if review:
                result.update(
                    review_pcb=str(pcb.relative_to(self.root)),
                    candidate_status=status,
                    candidate_sha256=result["current"],
                    current=self.before["board"],
                )
                status = "REVIEW_REQUIRED"
            else:
                result.update(pcb=str(pcb.relative_to(self.root)), head_changed=True)
        if status == "NO_PROGRESS" and self.review_candidates:
            status = "REVIEW_ONLY_WARNINGS"
        result["status"] = status
        result["strategy"] = self.strategy
        if self.exchange:
            result["exchange_log"] = "exchange.json"
        if self.joint:
            result["joint_log"] = "joint.json"
        result["enclosed_pads"] = [dict(net=row["net"], pad=row["pad"]) for row in self.enclosures]
        result["feedback"] = feedback(self.geo, self.current, self.search, pending, timeout)
        if impact and self.strategy in ("exchange", "joint"):
            result["face_splits"] = split_faces(self.initial_geo, self.geo, impact)
        result["protection"] = dict(
            frozen_records=len(self.original),
            lost_physical_pairs=physical_loss(self.before["physical"], self.current["physical"]),
            changed_fills=sorted(
                n
                for n, h in self.before["pour_hash"].items()
                if self.current["pour_hash"].get(n) != h
            ),
            exact_pours=self.cfg["exact_pours"],
            added_issues={
                k: sum((issue_ids(self.current[k]) - issue_ids(self.before[k])).values())
                for k in ("violations", "schematic_parity")
            },
        )
        result["all_connected"] = (
            bool(result["after"]["total"])
            and not result["after"]["remaining"]
            and result["after"]["unconnected"] == 0
        )
        save(self.root / "result.json", result)
        return result
