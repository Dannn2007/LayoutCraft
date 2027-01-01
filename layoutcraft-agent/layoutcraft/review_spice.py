"""Local external simulation for model-led review. No arbitrary SPICE input over MCP."""
from pathlib import Path
import json
import subprocess
import sys

from . import review_external, spice_bus, spice, spice_worker, spice_copper as copper, power_metrics
from .project import digest, save, sha
from .review_session import Workspace, load
from .rulebook import collect

LIMITS = ("Conditional single-port pulse only. DC copper = 0.1mm mesh, 20C, ideal barrels. "
          "A load edge does not test local switching edges. Other stimuli are unknown. "
          "Repeated pins: separate single-contact cases [XY rank from zero,count], no current split. Inductance slopes are assumptions, not extraction. No whole circuit, EMI, loop stability, "
          "thermal, ADC accuracy, motor dynamics or hardware sign-off.")
POLICY = """自行按电路风险决定是否求助外部仿真，不按模型大小决定。开关升降压、功率电源、电机桥等复杂设计，可用 external_review 对照独立开源检查器，先用 simulators 查询工具，明确想验证的工况，选适用的 simulate 实际运行，缺模型或无适用工具要记录具体缺口。简单电路可以自行跳过。design_brief 的 simulation 填 risk（complex/simple）、reason、需要复测的 probes 和 gap（无法验证的问题）。布通后 assess 自动复测预先选择的 port 工况。regen 是独立的原理图级电荷估算，只在 simulate 调用。按实际结果判断改动与副作用，复审时交代仿真假设、异常和盲区。局部假设和参考电路均不能证明整板实物性能。"""


def catalog(w):
    available = spice.engine()["kind"]
    ti = any("TPS63070" in str(c.get("value","")).upper() for c in w.source["items"].values())
    return dict(backend=available, local_only=True, external_static_review=review_external.available(), benches=[
        dict(name="regen",scope="No layout. Estimate DC bus rise for assumed net regeneration into a capacitor bank.",
             fields="positive_net,negative_net,voltage_v,current_a,pulse_us,cap_fraction",limits=spice_bus.LIMIT),
        dict(name="port", supports="Load-step supply droop and overshoot. job=0 zero-link baseline, "
             "strict PASS job adds refilled copper, optional differential ground IR. "
             "Use one capacitor directly across two nets. Select your own pins, step and slew.",
             defaults=copper.DEFAULTS, bounds=copper.RANGES, slopes_nh_per_mm=copper.SLOPES)],
        reference_only=({"name":"tps63070","scope":"3.3V fixed startup sanity fixture, 25 ohm load, up to 240 s. No user board or design verification.",
                         "model_available":spice.MODEL.is_file() and sha(spice.MODEL)==spice.TI_SHA} if ti else None),
        limits=LIMITS)


def decision(w, data):
    from .review_intent import events, nonempty
    if data is None and not w.manifest.get("simulation_policy"):
        return None
    if not isinstance(data,dict) or set(data)-{"risk","reason","probes","gap"}:
        raise ValueError("Decide simulation risk, reason, optional probes and gap")
    risk = data.get("risk")
    if risk not in ("simple","complex"):
        raise ValueError("Choose simple or complex according to electrical risk")
    reason = nonempty(data.get("reason"))
    probes = data.get("probes",[])
    gap = data.get("gap","")
    if not isinstance(gap,str) or not isinstance(probes,list):
        raise ValueError("Expected gap text and probe list")
    if probes:
        copper.normalize(w.source,probes,physical=w.manifest.get("phase6",{}).get("version",1)>=2)
    if w.manifest.get("scorecard",{}).get("profile") in ("motor","converter") and risk!="complex":
        raise ValueError("Power stage project requires external tool consultation")
    if risk=="complex":
        if not any(x["action"]=="simulators_result" and "backend" in x["record"] for x in events(w)):
            raise ValueError("Consult simulators first for a complex circuit")
        if not probes and not gap.strip():
            raise ValueError("Choose supported probes or describe why none address your question")
    return dict(risk=risk,reason=reason,probes=probes,gap=gap)


def condition(c):
    """Use each expanded physical stimulus, including nominal assumptions."""
    keys = ("supply","return_pin","capacitor","step_ma","rise_ns","voltage_v",
            "cap_f","sense_pair","assumed",*copper.DEFAULTS)
    return {k:c[k] for k in keys if k in c}


def _row(c, backend, m=None, aliases=None):
    row = dict(port=[c["supply"],c["return_pin"],c["capacitor"]],status="UNVERIFIED")
    row["condition"]=condition(c)
    if "contacts" in c:
        row["contacts"]=c["contacts"]
    traces = []
    try:
        metrics, proof = spice.port(c,0.,0.,backend)
        traces.append(proof)
        row["zero_link"] = metrics
        if m is not None:
            x = copper.extract(m,aliases,c)
            row["copper"] = x
            if "sense_pair" in c:
                row["sense_pair"] = c["sense_pair"]
                row["ground_ir_uv"] = round(c["step_ma"]*x["return_leg"]["ground_transfer_mohm"],5)
            cases = []
            for slope in copper.SLOPES:
                metrics, proof = spice.port(c,x["series_mohm"],x["projected_mm"]*slope,backend)
                cases.append(dict(nh_per_mm=slope, **metrics))
                traces.append(proof)
            row["cases"] = cases
        row["status"] = "COMPUTED"
    except (ValueError,OSError,RuntimeError,ArithmeticError) as exc:
        row["reason"] = str(exc)[:170] if isinstance(exc,spice.Unverified) else "Unsupported copper or simulation data"
    return row,traces


def identity(w,job,probes):
    physical=bool(w.manifest.get("contact_feedback") or w.manifest.get("phase6",{}).get("version",1)>=2)
    cases = copper.normalize(w.source,probes,physical=physical)
    if sha(w.sch)!=w.manifest["source"] or digest(w.source)!=w.manifest["source_data"]:
        raise ValueError("Changed simulation input")
    if type(job)!=int or job<0:
        raise ValueError("Use job=0 for schematic-level ports or a positive board job")
    impl = [Path(__file__),*(Path(x.__file__) for x in (spice,copper,power_metrics,spice_worker))]
    ident = dict(source=w.manifest["source"], source_data=w.manifest["source_data"], cases=cases,
                 engine=spice.engine(), bench=spice.VERSION, implementation=digest([sha(p) for p in impl]))
    pcb = None
    aliases = {}
    if job:
        f,r,d,_ = w.state(job)
        if r["status"]!="PASS" or "variant" not in r:
            raise spice.Unverified("No strict PASS copper readback")
        pcb = f/r["variant"]/w.sch.with_suffix(".kicad_pcb").name
        if sha(pcb)!=r["board_sha256"] or sha(pcb.with_suffix(".kicad_sch"))!=ident["source"]:
            raise ValueError("Changed simulation board or schematic")
        aliases = d.get("net_aliases",{})
    return ident, pcb, aliases


def _compute(w, job, probes, directory):
    try:
        ident,pcb,aliases = identity(w,job,probes)
    except spice.Unverified as exc:
        return dict(job=job,status="UNVERIFIED",reason=str(exc),hardware="UNVERIFIED")
    binding = dict(job=job, board=sha(pcb) if pcb else None, conditions=digest(ident))
    folder = directory/digest(binding)
    result = dict(**binding,scope="copper_port" if pcb else "zero_link_only",
                  status="UNVERIFIED",hardware="UNVERIFIED",limits=LIMITS,
                  probes=probes, rows=[])
    if folder.is_dir():
        files = list(folder.glob("*.json"))
        if len(files)!=1:
            raise ValueError("Unexpected evidence inventory")
        obj = load(files[0])
        if (digest(obj)!=files[0].stem or obj["binding"]!=binding or digest(obj["identity"])!=digest(ident)
                or obj["result"]["status"]!="COMPUTED"):
            raise ValueError("Changed simulation evidence")
        return dict(obj["result"], evidence=files[0].stem)
    if ident["engine"]["kind"]=="unavailable":
        return dict(result,reason="ngspice unavailable")
    m = readback = None
    if pcb:
        try:
            board = collect(pcb)
            native = board["native"]
            if (not board["parity"] or native["unconnected_items"]
                or any(x["severity"]=="error" for x in native["violations"]+native["schematic_parity"])):
                raise spice.Unverified("Native recheck failed")
            m = copper.Metal(board, aliases)
            readback = dict(basis=board["basis"], refilled=board["refilled"], kicad=native["kicad_version"])
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError) as exc:
            return dict(result,reason="KiCad readback unavailable or invalid: "+type(exc).__name__)
        if board["original"]!=binding["board"] or sha(pcb)!=binding["board"]:
            raise ValueError("Readback/source mismatch")
    traces = []
    for c in ident["cases"]:
        row, proof = _row(c,ident["engine"],m,aliases)
        traces.append(proof)
        result["rows"].append(row)
    if any(r["status"]!="COMPUTED" for r in result["rows"]):
        return dict(result,reason="Incomplete probe set. No joint comparison.")
    result["status"] = "COMPUTED"
    result["ngspice"] = traces[0][0]["version"]
    result["defaults"] = copper.DEFAULTS
    obj = dict(binding=binding,identity=ident,readback=readback,result=result,traces=traces)
    sig = digest(obj)
    folder.mkdir(parents=True,exist_ok=True)
    save(folder/(sig+".json"),obj)
    return dict(json.loads(json.dumps(result,allow_nan=False)),evidence=sig)


def compare(new,old):
    if (new["status"]!="COMPUTED" or old["status"]!="COMPUTED" or
        not new.get("board") or not old.get("board") or new["conditions"]!=old["conditions"]
        or new["ngspice"]!=old["ngspice"]):
        return dict(status="UNVERIFIED",reason="Incompatible or incomplete evidence")
    if not new.get("rows") or len(new["rows"])!=len(old.get("rows",[])):
        return dict(status="UNVERIFIED",reason="Incomplete contact coverage")
    rows = []
    for a,b in zip(new["rows"],old["rows"],strict=True):
        if (any(a.get(k)!=b.get(k) for k in ("port","contacts","condition","sense_pair"))
                or any(t.get("status")!="COMPUTED" or not t.get("condition") or
                       [v.get("nh_per_mm") for v in t.get("cases",[])]!=list(copper.SLOPES)
                       for t in (a,b))):
            return dict(status="UNVERIFIED",reason="Unmatched stimulus, contact or parasitic cases")
        changes = [dict(nh_per_mm=x["nh_per_mm"],
                    **{k:round(x[k]-y[k],6) for k in ("droop_mv","overshoot_mv","pulse_ir_mv")})
                   for x,y in zip(a["cases"],b["cases"],strict=True)]
        row = dict(port=a["port"],condition=a["condition"],delta=changes)
        if all(t.get("copper") for t in (a,b)):
            row["copper_delta"] = {k:round(a["copper"][k]-b["copper"][k],7)
                                   for k in ("series_mohm","projected_mm")}
        if "contacts" in a:
            row["contacts"]=a["contacts"]
        if "ground_ir_uv" in a:
            row["delta_abs_ground_ir_uv"] = round(abs(a["ground_ir_uv"])-abs(b["ground_ir_uv"]),5)
        rows.append(row)
    return dict(status="COMPUTED",direction="current minus previous",rows=rows)


def run(w, job, probes, other=0, directory=None):
    directory = directory or w.root/"evidence"/"spice"
    current = _compute(w,job,probes,directory)
    if other:
        old = _compute(w,other,probes,directory)
        current.update(against=other,previous_evidence=old.get("evidence"),change=compare(current,old))
    return current


def consult(w,job=0,other=0,probes=None,bench="port"):
    if sha(w.sch)!=w.manifest["source"] or digest(w.source)!=w.manifest["source_data"]:
        raise ValueError("Changed simulation input")
    if bench=="regen":
        if job or other or not isinstance(probes,list) or len(probes)!=1:
            raise ValueError("Regen uses job=0 and a single schematic-only scenario")
        return spice_bus.bench(w.source["items"],probes[0],w.manifest["source"],w.root/"evidence"/"spice")
    if bench=="tps63070":
        if job or other or probes is not None or not catalog(w)["reference_only"]:
            raise ValueError("Only a TPS63070 reference fixture without PCB or probes")
        if w.remaining()<245:
            return dict(status="UNVERIFIED",reason="Insufficient reference bench budget")
        result = spice.tps63070()
        path = w.root/"evidence"/"spice"
        path.mkdir(exist_ok=True)
        token = digest(result)
        save(path/(token+".json"),result)
        return dict({k:v for k,v in result.items() if k not in ("evidence","waveform")},record=token)
    if bench!="port":
        raise ValueError("Unsupported bench. Use simulators to inspect available models.")
    if probes is None and w.manifest.get("minimal"):
        from .review_minimal import last_probes
        probes = last_probes(w)
    elif probes is None and (w.manifest.get("phase6") or w.manifest.get("engineering")):
        from .review_intent import frozen
        probes = frozen(w).get("simulation",{}).get("probes")
    if not probes:
        raise ValueError("Supply your chosen load-step probes")
    return run(w,job,probes,other)


def assessment(w,job,other,plan):
    if not plan["probes"]:
        return dict(status=("UNVERIFIED" if plan["risk"]=="complex" or plan["gap"] else "SKIPPED"),
                    reason=plan["gap"] or plan["reason"],hardware="UNVERIFIED")
    return dict(run(w,job,plan["probes"],other),gap=plan["gap"])


def verify_assessment(w,job,plan,report):
    if report is None:
        raise ValueError("Simulation decision missing")
    if report.get("status")=="COMPUTED":
        # Revalidate the sealed board AND the exact simulation artifact. Never regenerate missing evidence here.
        for j,key in [(job,"evidence"),(report.get("against"),"previous_evidence")]:
            token = report.get(key)
            if not j or (key=="previous_evidence" and not token):
                continue
            ident,pcb,_ = identity(w,j,plan["probes"])
            bind = dict(job=j,board=sha(pcb),conditions=digest(ident))
            path = w.root/"evidence"/"spice"/digest(bind)/(str(token)+".json")
            if not path.is_file() or digest(load(path))!=token:
                raise ValueError("Missing or changed simulation evidence. Reassess.")


def main():
    import argparse
    p = argparse.ArgumentParser(description="Read-only offline replay of review jobs or TI reference fixture")
    p.add_argument("out",type=Path)
    p.add_argument("--vendor",action="store_true")
    p.add_argument("--workspace",type=Path)
    p.add_argument("--job",type=int,default=0)
    p.add_argument("--other",type=int,default=0)
    p.add_argument("--probes",type=Path)
    a = p.parse_args()
    if a.vendor:
        if a.workspace or a.job or a.other or a.probes:
            p.error("Vendor fixture has no board inputs")
    elif not (a.workspace and a.probes):
        p.error("Supply --workspace and --probes")
    if a.workspace and a.out.resolve().is_relative_to(a.workspace.resolve()):
        p.error("Choose an output folder separate from the sealed workspace")
    a.out.mkdir(parents=True,exist_ok=False)
    result = (spice.tps63070() if a.vendor else
              run(Workspace(a.workspace),a.job,load(a.probes),a.other,a.out/"evidence"))
    save(a.out/"report.json",result)
    print(json.dumps(dict(status=result["status"],report=str(a.out/"report.json"))))
    return 0 if result["status"]=="COMPUTED" and result.get("change",{}).get("status","COMPUTED")=="COMPUTED" else 2


if __name__=="__main__":
    sys.exit(main())
