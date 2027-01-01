"""Audit KiCad edits at the boundary of a sandboxed design notebook.

The notebook can only write cad/out (plus its own scratch space).  Evidence,
the verified input, and checkpoints live outside its write and read scopes.
"""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import re
import shutil
import subprocess
from .project import CLI, KPY, digest, save, sha
from .review_session import load


def groups(raw):
    result = {}
    for net, pads in raw["groups"].items():
        if len(pads) > 1:
            result[net] = sorted({tuple(g) for sets in pads.values() for g in sets})
    return result


def router_inputs(path, reference):
    """Report declared KiCad DSN inputs, not a prediction of routed copper."""
    text = path.read_text(errors="replace")
    unit = re.search(r"\(unit\s+(\w+)",text)
    if not unit or unit[1] != "um":
        return {"status":"UNVERIFIED","reason":"expected KiCad DSN in um"}
    widths = {}
    for chunk in re.split(r"\(class\s+",text)[1:]:
        name = re.match(r'("[^"]+"|\S+)',chunk)
        width = re.search(r"\(width\s+([\d.]+)\)",chunk)
        if name and width:
            widths[name[1].strip('"')] = float(width[1])
    return dict(class_um=widths,changed_defaults_um={
        k:[reference[k],v] for k,v in widths.items() if k in reference and v!=reference[k]},
        plane_records=len(re.findall(r"\(plane\s",text)),
        wire_records=len(re.findall(r"\(wire\s",text)),
        note="DSN declarations only. Re-check real copper after SES import and zone refill.")


def difference(old, new):
    """Detect splits and merges even if the number of islands stayed constant."""
    if old["context"] != new["context"] or old["groups"].keys() != new["groups"].keys():
        raise ValueError("incompatible inputs")
    out = dict(fixed=[], broken=[], merged={}, split={})
    for n, before in old["groups"].items():
        after = new["groups"][n]
        if len(before) > 1 == len(after):
            out["fixed"].append(n)
        elif len(before) == 1 < len(after):
            out["broken"].append(n)
        elif before != after:
            for a,b,k in ((before,after,"split"),(after,before,"merged")):
                # Counterexample pairs, including an exchange between islands.
                for row in a:
                    other = next((q for q in b if row[0] in q), [])
                    lost = next((p for p in row if p not in other), None)
                    if lost:
                        out[k][n] = [row[0], lost]
                        break
    for key in ("opens","zones","min_width_um","poses"):
        a,b = old[key],new[key]
        changed = {n:[a.get(n),b.get(n)] for n in sorted(a.keys()|b.keys()) if a.get(n)!=b.get(n)}
        out[key] = changed if key!="poses" else sorted(changed)
    out["opens"] = {k:[a or 0,b or 0] for k,(a,b) in out["opens"].items()}
    for key, a,b in (("new_errors",new,old),("removed_errors",old,new)):
        out[key] = dict(Counter(a["errors"])-Counter(b["errors"]))
    return out


def measure(pcb, workspace, drcfile):
    data = json.loads(subprocess.run(
        [KPY,"-B",str(Path(__file__).with_name("review_rework_read.py")),str(pcb)],
        capture_output=True,check=True,timeout=35).stdout)
    pins = {n.replace("{slash}","/"):set(p) for n,p in data["groups"].items()}
    expected = {n:{f"{a}.{b}" for a,b in nodes} for n,nodes in workspace.source["nets"].items()}
    if pins != expected:
        raise ValueError("pin/net mismatch or partial fixture")
    data["groups"] = groups(data)
    subprocess.run([CLI,"pcb","drc","--format","json","--refill-zones","--all-track-errors",
                    "--schematic-parity","-o",str(drcfile),str(pcb)],
                   capture_output=True,check=True,timeout=50)
    native = load(drcfile)
    if native.get("schematic_parity"):
        raise ValueError("schematic parity mismatch")
    data["errors"] = dict(Counter(r["type"] for r in native["violations"] if r["severity"]=="error"))
    opens = Counter()
    for row in native["unconnected_items"]:
        nets = {n for q in row["items"] for n in re.findall(r"\[([^\[\]]+)\]",q["description"])
                if n in data["groups"]}
        opens[next(iter(nets)) if len(nets)==1 else "?"] += 1
    data["opens"] = dict(opens)
    return data


class Rework:
    def __init__(self, w):
        self.w = w
        self.cad = w.root/"cad"
        self.out = self.cad/"out"
        self.db = w.root/"rework"
        self.db.mkdir(exist_ok=True)
        self.start = self.cad/"start.kicad_pcb"
        self.rules = self.start.with_suffix(".kicad_pro")
        grading = w.root/"frozen.kicad_pro"
        self.grading = grading if grading.is_file() else self.rules
        self.index = self.db/"index.json"
        self.state = load(self.index) if self.index.exists() else dict(head=0, versions=[], files={})
        if not self.state["versions"]:
            self.capture(self.start,0)
        self.get(0)

    def context(self):
        return digest([self.w.manifest["source_data"], self.w.manifest.get("scorecard_hash"),
                       sha(self.start),sha(self.rules),sha(self.grading),
                       [(p.name,sha(p)) for p in sorted(self.w.sch.parent.glob("*.kicad_sch"))]])

    def get(self, i):
        if type(i) is not int or not 0 <= i < len(self.state["versions"]):
            raise ValueError("unknown checkpoint")
        row = self.state["versions"][i]
        f = self.db/str(i)
        data = load(f/"facts.json")
        if (digest(data)!=row["seal"] or data["context"]!=self.context()
                or sha(f/"board.kicad_pcb")!=row["board"] or sha(f/"board.kicad_pro")!=sha(self.rules)):
            raise ValueError("checkpoint or input changed")
        return data

    def capture(self, src, base):
        versions = self.state["versions"]
        if (src.is_symlink() or src.resolve()!=src or not src.is_file()
                or src.stat().st_size > 45_000_000):
            raise ValueError("invalid board file")
        key = sha(src)
        for i, record in enumerate(versions):
            if record["board"] == key:
                self.get(i)
                return i
        if self.w.remaining() <= 0:
            raise ValueError("budget expired")
        parent = self.get(base) if versions else None
        i = len(versions)
        with TemporaryDirectory(dir=self.db) as tmp:
            stage = Path(tmp)
            project = stage/"project"
            shutil.copytree(self.w.sch.parent,project)
            pcb = (project/self.w.sch.name).with_suffix(".kicad_pcb")
            shutil.copyfile(src,pcb)
            shutil.copyfile(self.grading,pcb.with_suffix(".kicad_pro"))
            if sha(pcb)!=key:
                raise ValueError("board changed while copying")
            data = measure(pcb,self.w,stage/"drc.json")
            if parent and data["contract"] != parent["contract"]:
                raise ValueError("outline, layer, footprint, DNP or pad contract changed")
            data["context"] = self.context()
            save(stage/"facts.json",data)
            if sha(pcb)!=key or (parent and data["context"]!=parent["context"]):
                raise ValueError("inputs changed during review")
            shutil.copyfile(pcb,stage/"board.kicad_pcb")
            shutil.copyfile(self.rules,stage/"board.kicad_pro")
            # The only persistent files are the evidence and the exact restore pair.
            dst = self.db/str(i)
            dst.mkdir()
            for name in ("facts.json","drc.json","board.kicad_pcb","board.kicad_pro"):
                (stage/name).replace(dst/name)
        versions.append(dict(board=key,seal=digest(data),parent=base if i else None,
                             file=str(src.relative_to(self.cad)),opens=sum(data["opens"].values()),
                             complete=sum(len(g)==1 for g in data["groups"].values()),
                             errors=data["errors"]))
        save(self.index,self.state)
        return i

    def compare(self,i,base):
        a,b = self.get(base),self.get(i)
        change = difference(a,b)
        baseline = difference(self.get(0),b) if base else change
        result = dict(id=i,base=base,confirmed_nets=sum(len(g)==1 for g in b["groups"].values()),
                      total=len(b["groups"]),unconnected=sum(b["opens"].values()),
                      errors=b["errors"],delta=change,broken_since_start=baseline["broken"],
                      fixed_since_start=baseline["fixed"],split_since_start=baseline["split"],
                      status="REVIEW_ONLY")
        return result

    def harvest(self, base=None):
        base = self.state["head"] if base is None else base
        self.get(base)
        rows = []
        if self.out.resolve()!=self.out:
            raise ValueError("unsafe notebook directory")
        router = {}
        refs = {r["name"]:round(1000*r["track_width"],4)
                for r in load(self.rules).get("net_settings",{}).get("classes",[]) if r.get("track_width")}
        for f in sorted(self.out.rglob("*.dsn")):
            name = f.relative_to(self.out).as_posix()
            if f.resolve()!=f or not f.is_file() or f.stat().st_size>45_000_000:
                continue
            key = sha(f)
            if self.state["files"].get(name)!=key:
                try:
                    router[name] = router_inputs(f,refs)
                except (KeyError,ValueError,OSError):
                    router[name] = {"status":"UNVERIFIED"}
                self.w.event("router_input",dict(file=name,sha=key,report=router[name]))
                self.state["files"][name]=key
        for f in sorted(self.out.rglob("*.kicad_pcb")):
            name = f.relative_to(self.out).as_posix()
            try:
                if f.resolve()!=f or not f.is_file() or f.stat().st_size > 45_000_000:
                    raise ValueError("invalid file")
                if self.state["files"].get(name)==sha(f):
                    continue
                i = self.capture(f,base)
                entry = self.compare(i,base)
                entry["file"] = name
                self.state["files"][name] = self.state["versions"][i]["board"]
                self.w.event("rework_delta",entry)
                rows.append(entry)
            except Exception as exc:
                row = dict(file=name,status="UNVERIFIED",reason=str(exc)[:160] if isinstance(exc,ValueError)
                           else type(exc).__name__)
                self.w.event("rework_unverified",row)
                rows.append(row)
        # Siblings all use the same parent. Never guess which one to keep.
        if len(rows)==1 and "id" in rows[0]:
            self.state["head"] = rows[0]["id"]
        save(self.index,self.state)
        return dict(checkpoints=rows,head=self.state["head"],router_inputs=router)

    def execute(self, notebook, program, engine, timeout, base=-1):
        parent = self.state["head"] if base == -1 else base
        self.get(parent)
        if self.w.remaining() <= 0:
            raise ValueError("budget expired")
        try:
            result = notebook(program, engine, timeout)
            if not isinstance(result, dict):
                raise ValueError("notebook result must be a dict")
        finally:
            changes = self.harvest(parent)
        return dict(result, rework=changes, remaining_seconds=self.w.remaining())

    def repair_signal(self,net,protect,seconds):
        return self._route(net,protect,seconds)

    def repair_incremental(self,policy,nets,seconds):
        """Use the same sealed head, branch isolation and independent read-back as single repair."""
        if not isinstance(policy,dict):
            raise ValueError("Need an explicit protection policy")
        return self._route(None,(),seconds,policy,nets)

    def _route(self,net,protect,seconds,policy=None,nets=()):
        """Separate evidence from notebook outputs. Never select a rejected candidate."""
        from .agent import Agent
        base = self.state["head"]
        self.get(base)
        if sha(self.grading) != sha(self.rules):
            raise ValueError("Resolve project and grading rule differences before routing")
        if self.w.sch.with_suffix(".kicad_dru").exists():
            raise ValueError("Custom rules require separate verification")
        seconds = min(seconds, int(self.w.remaining())-10)
        if seconds < 10:
            raise ValueError("Insufficient time to route and verify")
        from uuid import uuid4
        batch = policy is not None
        tag = ("incremental-" if batch else "signal-")+uuid4().hex
        branch = self.db/tag
        branch.mkdir()
        project = branch/"input"
        project.mkdir()
        for s in self.w.sch.parent.glob("*.kicad_sch"):
            shutil.copyfile(s,project/s.name)
        pcb = project/self.w.sch.with_suffix(".kicad_pcb").name
        shutil.copyfile(self.db/str(base)/"board.kicad_pcb",pcb)
        shutil.copyfile(self.rules,pcb.with_suffix(".kicad_pro"))
        result = (Agent.repair_incremental(pcb,branch/"run",policy,nets,seconds) if batch else
                  Agent.repair_signal(pcb,branch/"run",net,protect,seconds))
        response = dict(status=result["status"],base=base,head=base,evidence=tag)
        if batch:
            response.update({k:result[k] for k in ("before","after","pending","fixed","excluded","timeout","attempts","protection","feedback","all_connected","enclosed_pads","electrical","protected_fill_loss","head_changed")})
            response["quarantined"]=[dict(branch=row["branch"],after=row["after"],reason=row["reason"])
                                      for row in result["quarantined"]]
        if result["status"] in ("SIGNAL_CONNECTED","PARTIAL","TARGETS_CONNECTED"):
            self.get(base)
            if self.state["head"]!=base or load(self.index)["head"]!=base:
                raise ValueError("Rework checkpoint advanced while routing")
            src = branch/"run"/result["pcb"]
            dst = self.out/(tag+".kicad_pcb")
            with dst.open("xb") as f:
                f.write(src.read_bytes())
            if sha(dst)!=result["current"]:
                raise ValueError("Signal candidate changed")
            i = self.capture(dst,base)
            delta = self.compare(i,base)["delta"]
            agree = net in delta["fixed"]
            if batch:
                readback = self.get(i)
                agree = (set(result["fixed"]).issubset(delta["fixed"])
                         and sum(readback["opens"].values())==result["after"]["unconnected"]
                         and result["after"]["unconnected"]<result["before"]["unconnected"])
            if not agree or delta["broken"] or delta["split"] or delta["new_errors"]:
                raise ValueError("Independent checkpoint readback disagrees")
            self.use("select",i,reason="Verified incremental repair" if batch else "Verified guarded signal repair")
            response.update(head=i,delta=delta)
        self.w.event("repair_incremental_checkpoint" if batch else "repair_signal_checkpoint",response)
        return response

    def use(self,action,i=-1,base=-1,name="",reason="",net=""):
        i = self.state["head"] if i==-1 else i
        data = self.get(i)
        if action=="list":
            return dict(head=self.state["head"],versions=[
                dict(id=j,**{k:v for k,v in r.items() if k not in ("seal","board")})
                for j,r in enumerate(self.state["versions"])])
        if action=="compare":
            return self.compare(i,0 if base==-1 else base)
        if action=="inspect":
            if net:
                return dict(id=i,net=net,groups=data["groups"].get(net),
                            opens=data["opens"].get(net,0),min_width_um=data["min_width_um"].get(net))
            return dict(id=i,opens=data["opens"],errors=data["errors"],zones=data["zones"],
                        min_width_um=data["min_width_um"])
        if action not in ("restore","select") or not reason.strip() or self.w.remaining()<=0:
            raise ValueError("select/restore needs a reason and remaining time")
        prior = self.state["head"]
        result = self.compare(i,prior)
        if action=="restore":
            if not re.fullmatch("[a-zA-Z0-9_-]{1,70}",name) or self.out.resolve()!=self.out:
                raise ValueError("use a fresh basename without extension")
            targets = [self.out/(name+ext) for ext in (".kicad_pro",".kicad_pcb")]
            if any(t.exists() or t.is_symlink() for t in targets):
                raise ValueError("refusing to overwrite an existing branch")
            for target in targets:
                original = self.db/str(i)/("board"+target.suffix)
                with target.open("xb") as dest:
                    dest.write(original.read_bytes())
                if sha(target)!=sha(original):
                    raise ValueError("restore verification failed")
            self.get(i)
            self.state["files"][targets[-1].name] = sha(targets[-1])
            result.update(restored="out/"+targets[-1].name,board=sha(targets[-1]),readback=True)
        self.state["head"] = i
        save(self.index,self.state)
        self.w.event("rework_"+action,dict(previous=prior,target=i,reason=reason,result=result))
        return result
