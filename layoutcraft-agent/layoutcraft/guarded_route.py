"""Guarded routing for one empty signal on a frozen, two-layer KiCad project."""
import copy
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path

from . import freerouting as fr
from .project import CLI, KPY, canonical, digest, save, sha
from .review_rework import difference, groups


def static_digest(pcb, net):
    """KiCad 10 writer format. Unknown serialization differences fail closed."""
    text = pcb.read_text(encoding="utf8")
    marker = '\n\t\t(net '+json.dumps(net, ensure_ascii=False)+')\n'
    text = re.sub(r'(?ms)^\t\((?:segment|via)\n.*?^\t\)\n',
                  lambda m: '' if marker in m[0] else m[0], text)
    text = re.sub(r'(?ms)^\t\t\(filled_polygon\n.*?^\t\t\)\n', '', text)
    return digest(text)


def issue_ids(items):
    # Keep multiplicities. Matching counts alone cannot detect a relocated error.
    return Counter((x['type'], x['severity'], tuple(sorted(
        i.get('uuid') or canonical(i) for i in x["items"]))) for x in items)


def lost_pairs(before, after):
    """Protect previously connected pairs even on incomplete networks."""
    def pairs(d):
        return {(n,a,b) for n, gs in d.items() for g in gs
                for a,b in itertools.combinations(sorted(g), 2)}
    return sorted(pairs(before)-pairs(after))


def assess(old, new, net, protect):
    delta = difference(old, new)
    lost = lost_pairs(old["groups"], new["groups"])
    physical = []
    if old["physical"].keys() != new["physical"].keys():
        raise ValueError("Physical net set changed")
    for name, pins in old["physical"].items():
        nxt = new["physical"][name]
        if pins.keys() != nxt.keys():
            raise ValueError("Physical terminals changed")
        for uid, group in pins.items():
            if not set(group).issubset(nxt[uid]):
                physical.append(name)
                break
    phases = [n for n in protect if old["pour_hash"][n] != new["pour_hash"].get(n)]
    target = new["physical"][net]
    complete = (len(new["groups"][net]) == 1 and all(set(g) == set(target) for g in target.values())
                and not new["opens"].get(net))
    extra = {k:list((issue_ids(new[k])-issue_ids(old[k])).elements())
             for k in ("violations", "schematic_parity", "unconnected_items")}
    passed = complete and not (lost or physical or phases or any(extra.values()))
    return dict(passed=passed, target_complete=complete, lost_pairs=lost,
                split_physical=physical, changed_pours=phases, new_issues=extra, delta=delta)


def project_rules(pro):
    settings = json.loads(pro.read_text())
    classes = settings["net_settings"]["classes"]
    if len(classes) != 1:
        raise ValueError("Explicit netclass resolution needed")
    c = classes[0]
    r = settings["board"]["design_settings"]["rules"]
    return dict(width=c['track_width'], minimum=r['min_track_width'],
                clearance=max(c["clearance"],r['min_clearance']),
                diameter=c["via_diameter"], drill=c["via_drill"],
                hole=r["min_hole_clearance"], holes=r["min_hole_to_hole"],
                edge=r["min_copper_edge_clearance"])


def local_env():
    return {k:v for k,v in os.environ.items() if k in
            ('PATH','HOME','TMPDIR','LANG','LC_ALL','KICAD_CONFIG_HOME',
             'KICAD10_SYMBOL_DIR','KICAD10_FOOTPRINT_DIR')}


def worker(pcb, net, op, timeout, **args):
    req = dict(pcb=str(pcb), net=net, op=op, **args)
    proc = subprocess.run([KPY, '-B', str(Path(__file__).with_name("patch_board.py"))],
                          input=canonical(req), text=True, capture_output=True, timeout=timeout,
                          env=local_env())
    if proc.returncode:
        raise RuntimeError(proc.stderr[-650:])
    return json.loads(proc.stdout)


def freeze_dsn(text, target):
    """Keep the original class parameters. Non-target classes and pre-existing copper are locked."""
    root = fr.parse(text)
    network = fr.only(root,"network")
    default = fr.only(network,"class")
    token, = [n[1] for n in fr.children(network,"net") if n[1].strip('"') == target]
    if token not in default[2:]:
        raise ValueError("Target missing from DSN class")
    default.remove(token)
    default[1] = 'Frozen'
    network.append(["class","Signal",token,*[copy.deepcopy(t) for t in default if isinstance(t,list)]])
    wiring = fr.only(root, "wiring")
    for ele in fr.children(wiring, "wire")+fr.children(wiring, "via"):
        if fr.only(ele,"net")[1] == token:
            raise ValueError("Target not empty")
        for tag in fr.children(ele,"type"):
            ele.remove(tag)
        ele.append(["type","protect"])
    return '(pcb route.dsn\n  '+'\n  '.join(fr.emit(t) for t in root[2:])+'\n)\n'


class Session:
    def __init__(self, pcb, root, net, protect, seconds):
        self.start = time.monotonic()
        self.deadline = self.start + seconds
        self.root, self.net = Path(root).resolve(), net
        self.protect = sorted(set(protect))
        pcb = Path(pcb).resolve()
        if (not pcb.is_file() or pcb.suffix != '.kicad_pcb' or not net or net in protect
                or not 10 <= seconds <= 3600):
            raise ValueError("Invalid board, signal, protection or budget")
        if pcb.with_suffix('.kicad_dru').exists():
            raise ValueError("Custom rules are outside this router's scope")
        self.rules = project_rules(pcb.with_suffix('.kicad_pro'))
        self.root.mkdir(parents=True, exist_ok=False)
        self.input = [pcb, pcb.with_suffix('.kicad_pro'), *sorted(pcb.parent.glob('*.kicad_sch'))]
        if not pcb.with_suffix('.kicad_sch').is_file():
            raise ValueError("Matching root schematic required")
        self.hashes = {p.name: sha(p) for p in self.input}
        self.base = self.stage("baseline")
        self.context = static_digest(self.base, net)
        self.trace = []
        self.selected = None
        self.conflicts = []
        save(self.root/'scope.json', dict(net=net, protect=self.protect, seconds=seconds,
             input=self.hashes, rules=self.rules, frozen=self.context))
        self.before, self.geo = self.measure(self.base, True)
        if (net not in self.before['groups'] or self.geo['route'] or net in self.before['pour_hash']
                or len(self.before['groups'][net]) < 2):
            raise ValueError("Expected an empty, disconnected signal without a pour")
        for n in self.protect:
            if n not in self.before['pour_hash'] or len(self.before['groups'].get(n, [])) != 1:
                raise ValueError("Protected pour must exist and start connected: "+n)

    def left(self):
        remaining = self.deadline-time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Routing time budget")
        return remaining

    def stage(self, name):
        folder = self.root/name
        folder.mkdir()
        for p in self.input:
            shutil.copyfile(p, folder/p.name)
            if sha(folder/p.name) != self.hashes[p.name]:
                raise ValueError("Input changed during routing")
        return folder/self.input[0].name

    def read_geometry(self, pcb, initial):
        if static_digest(pcb, self.net) != self.context:
            raise ValueError("Frozen design changed")
        return worker(pcb, self.net, 'inspect' if initial else 'read', self.left())

    def measure(self, pcb, initial=False):
        board_hash = sha(pcb)
        geo = self.read_geometry(pcb, initial)
        report = pcb.parent/'drc.json'
        subprocess.run([CLI,"pcb","drc","--format","json","--refill-zones","--all-track-errors",
                        "--schematic-parity","-o",str(report),str(pcb)],
                       capture_output=True, check=True, timeout=self.left(), env=local_env())
        if sha(pcb) != board_hash or any(sha(pcb.parent/p.name) != self.hashes[p.name]
                                          for p in self.input[1:]):
            raise ValueError("Project changed during verification")
        d = json.loads(report.read_text())
        count = Counter()
        for o in d['unconnected_items']:
            ns = {n for it in o['items'] for n in re.findall(r'\[([^\[\]]+)\]',it['description'])
                  if n in geo['groups']}
            count[next(iter(ns)) if len(ns)==1 else '?'] += 1
        g = groups(geo)
        data = dict(context=self.context, board=board_hash, groups=g, physical=geo["physical"],
                    opens=dict(count), errors=dict(Counter(v['type'] for v in d["violations"]
                                                           if v['severity']=='error')),
                    zones={n:len(v) for n,v in geo["pours"].items()}, min_width_um={}, poses={},
                    pour_hash={n:digest(v) for n,v in geo["pours"].items()},
                    complete=sum(len(v)==1 for v in g.values()), total=len(g),
                    **{k:d[k] for k in ("violations","schematic_parity","unconnected_items")})
        save(pcb.parent/'read.json',{k:v for k,v in data.items() if k not in d})
        return data, geo

    def log(self, row):
        row.update(elapsed=round(time.monotonic()-self.start,3))
        self.trace.append(row)
        save(self.root/'trace.json',self.trace)

    def trial(self, route, policy):
        """Isolate every attempt. Only promote a verified board; failures retain the sealed parent."""
        name = 'try-%02d' % (len(self.trace)+1)
        pcb = self.stage(name)
        save(pcb.parent/'route.json', route)
        worker(pcb, self.net, 'apply', self.left(), file=str(pcb), route=route)
        # KiCad may reserialize settings. Restore the immutable project before adjudication.
        shutil.copyfile(self.base.with_suffix('.kicad_pro'),pcb.with_suffix('.kicad_pro'))
        data, geo = self.measure(pcb)
        def elements(rows):
            return Counter((l,*sorted((tuple(round(x,6) for x in a),tuple(round(x,6) for x in b))),
                            round(w,6),round(h,6)) for l,a,b,w,h in rows)
        if elements(geo["route"]) != elements(route):
            raise ValueError("Route round trip changed element count")
        check = assess(self.before, data, self.net, self.protect)
        save(pcb.parent/'check.json',check)
        if check['passed']:
            self.selected = pcb
        if sha(self.base) != self.before["board"]:
            raise ValueError("Rollback parent changed")
        self.log(dict(policy=policy, branch=name, status="ACCEPT" if check['passed'] else "ROLLBACK",
                      parent=self.before["board"], candidate=data['board'],
                      current=data["board"] if self.selected else self.before["board"],
                      segments=sum(t[0]!=2 for t in route), vias=sum(t[0]==2 for t in route),
                      mm=round(sum(math.dist(t[1],t[2]) for t in route),6),
                      opens=sum(data['opens'].values()), errors=sum(data['errors'].values()),
                      complete=data['complete'], target=check['target_complete'],
                      lost=check['lost_pairs'], issues={k:len(v) for k,v in check['new_issues'].items()},
                      changed_pours=check['changed_pours']))
        return check

    def freerouting(self):
        java, jar = fr.tools()
        folder = self.root/'external'
        folder.mkdir()
        seed = folder/'seed.dsn'
        worker(self.base, self.net, 'dsn', self.left(), file=str(seed))
        (folder/'route.dsn').write_text(freeze_dsn(seed.read_text(), self.net))
        cmd = [str(java),'-XX:ActiveProcessorCount=2','-Xmx1750m','-Djava.awt.headless=true',
               '-Dhttp.proxyHost=127.0.0.1','-Dhttp.proxyPort=9','-Dhttps.proxyHost=127.0.0.1',
               '-Dhttps.proxyPort=9','-Dhttp.nonProxyHosts=', '-jar',str(jar),
               '-de','route.dsn','-do','route.ses','-mp','40','-mt','1','-dct',
               '--gui.enabled=false','--api_server.enabled=false','--mcp_server.enabled=false',
               '--profile.allow_telemetry=false','--usage_and_diagnostic_data.disable_analytics=true',
               '--router.autorouter.ignore_net_classes=Frozen','--user_data_path='+str(folder/'profile')]
        save(folder/'config.json',dict(jar=sha(jar),args=cmd[cmd.index('-de'):]))
        with (folder/'console.log').open("w") as log:
            subprocess.run(cmd,cwd=folder,stdout=log,stderr=subprocess.STDOUT,
                           timeout=self.left(),check=True,env=local_env())
        ses = folder/'route.ses'
        if not ses.is_file():
            raise RuntimeError("No session produced; inspect external/console.log")
        route = worker(self.base,self.net,'ses',self.left(),file=str(ses))
        if not route:
            self.log(dict(policy="freerouting",status="NO_TARGET_WIRES"))
            return
        self.trial(route, dict(engine='freerouting',session=sha(ses)))

    def native(self, advisor=None):
        """The planner controls the tree root, width preference and via price per round."""
        from .patch_maze import Maze
        pins = sorted(self.geo["groups"][self.net])
        if len(pins) != len(self.geo["physical"][self.net]) or len(pins) != len(self.before["groups"][self.net]):
            raise ValueError("Target must start as isolated pads")
        rules = self.rules
        widths = sorted(set(round(max(rules["minimum"],v),6) for v in
                            (rules["width"], min(rules["width"],rules["minimum"]+.005),
                             (rules["width"]+rules["minimum"])/2)),reverse=True)
        memory, blocked, seen = set(), [], set()
        grids = {}
        pitches = [.05,.04,.025]
        grids[.05] = Maze(self.geo, self.net, rules, .05)
        grid = grids[.05]
        access = []
        for i, ref in enumerate(pins):
            layer, pad = grid.pads[ref]
            access.append(dict(index=i, layer=layer,
                               x_percent=round(100*(pad.centroid.x-grid.x[0])/(grid.x[-1]-grid.x[0])),
                               y_percent=round(100*(pad.centroid.y-grid.y[0])/(grid.y[-1]-grid.y[0]))))
        for turn in range(6):
            self.left()
            policy = dict(root=turn % len(pins),via=[3,5,2][turn%3],width=0,
                          margin=[.05,.1,0][turn%3])
            if advisor:
                payload = dict(pins=len(pins), terminals=access, protect_count=len(self.protect), widths=widths,
                               seconds=int(self.left()), round=turn+1,
                               learned_pair_count=len(memory), previous=[
                                   {k:v for k,v in t.items() if k in
                                    ('status','target','issues','segments','vias','mm','opens')}
                                   for t in self.trace])
                policy = advisor(payload, min(self.left(),40))
                save(self.root/('decision-%02d.json'%(turn+1)),dict(input=payload,action=policy))
            order = [widths[policy["width"]]]+[w for w in widths if w != widths[policy["width"]]]
            reason = "no fresh candidate"
            found = False
            for step in pitches:
                if found:
                    break
                if step not in grids:
                    if step < .05 and math.prod(grids[.05].size)*(.05/step)**2 > 2900000:
                        continue
                    grids[step] = Maze(self.geo,self.net,rules,step)
                maze = grids[step]
                for width in order:
                    self.left()
                    route, why = maze.route(width, self.protect, sorted(memory), pins[policy["root"]],
                                            policy['via'],policy['margin'],blocked)
                    if not route:
                        reason = why
                        continue
                    key = digest(sorted(route))
                    if key in seen:
                        continue
                    seen.add(key)
                    found = True
                    check = self.trial(route,dict(engine="native",turn=turn+1,step=step,width=width,
                        price=policy["via"],start=pins[policy["root"]],margin=policy["margin"]))
                    if check["passed"]:
                        return
                    # Keep real split witnesses even when the net was already partly open.
                    added = []
                    for n,a,b in check['lost_pairs']:
                        if (n,a,b) not in memory and not any(q[0]==n for q in added):
                            memory.add((n,a,b))
                            added.append((n,a,b))
                    branch = self.root/self.trace[-1]['branch']
                    if check['new_issues']['violations']:
                        d = json.loads((branch/'drc.json').read_text())
                        keys = set(check['new_issues']['violations'])
                        for v in d['violations']:
                            if not keys.intersection(issue_ids([v])):
                                continue
                            for item in v["items"]:
                                if '['+self.net+']' in item['description']:
                                    p = item['pos']
                                    pt = [p['x'],p['y']]
                                    blocked.extend([[l,pt,pt,.12] for l in (0,1)])
                    self.conflicts.append(dict(context=self.context,branch=branch.name,
                         rejected_route=key, new_witnesses=added, protect_pairs=sorted(memory),
                         blocked=copy.deepcopy(blocked)))
                    save(self.root/'conflicts.json',self.conflicts)
                    break
            if not found:
                self.log(dict(status="NO_PATH",reason=reason,policy=policy))
                if blocked:
                    blocked.clear()
                elif turn >= 2:
                    break

    def run(self, engine, advisor=None):
        try:
            if engine == "freerouting":
                self.freerouting()
            elif engine == "native":
                self.native(advisor)
            else:
                raise ValueError("Unknown engine")
            self.left()
        except (TimeoutError, subprocess.TimeoutExpired):
            self.selected = None
            self.log(dict(status="TIMEOUT"))
        if any(sha(p) != self.hashes[p.name] for p in self.input):
            raise ValueError("Original project changed")
        result = dict(status="NO_ACCEPTED_ROUTE", engine=engine,
                      planner="deepseek-flash" if advisor else "local",
                      elapsed=round(time.monotonic()-self.start,3), attempts=len(self.trace),
                      branch=None, current=sha(self.base))
        if self.selected:
            if sha(self.selected) != self.trace[-1]['candidate']:
                raise ValueError("Selected board changed")
            final = self.stage("accepted")
            shutil.copyfile(self.selected,final)
            if sha(final) != self.trace[-1]['candidate']:
                raise ValueError("Publication mismatch")
            result.update(status="SIGNAL_CONNECTED",branch=self.selected.parent.name,
                          pcb=str(final.relative_to(self.root)),current=sha(final))
        save(self.root/'result.json',result)
        return result
