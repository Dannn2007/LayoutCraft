"""Trusted transient benches. No MCP path, library, expression or deck parameters."""
import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import numpy as np

from . import spice_worker
from .project import sha

TI_SHA = "251545a36d3a9d9295eb00a061f622ef492035feacaaef2a61bf33f606caddb8"
MODEL = Path(__file__).resolve().parents[1]/"checks/spice-ti/TPS63070_TRANS.LIB"
VERSION = "LC-port-1"
TIMEOUT = 12


class Unverified(ValueError):
    """A tool, numerical, or coverage failure. Never a passing waveform."""


def engine():
    for kind, path in (("kicad", spice_worker.LIB), ("cli", shutil.which("ngspice"))):
        if path and Path(path).is_file():
            return dict(kind=kind, sha256=sha(path))
    return dict(kind="unavailable")


def _transient(deck, signals, stop, backend, ti=False):
    # All files are generated internally. No .spiceinit from the project or user home.
    with tempfile.TemporaryDirectory(prefix="lc-spice-") as tmp:
        root = Path(tmp)
        env = dict(HOME=tmp, PATH=os.defpath, LC_ALL="C", TMPDIR=tmp)
        if engine() != backend or backend["kind"] == "unavailable":
            raise Unverified("ngspice unavailable or changed")
        if ti:
            if not MODEL.is_file():
                raise Unverified("TI SLVMBP8A transient library missing")
            buf = MODEL.read_bytes()
            if hashlib.sha256(buf).hexdigest() != TI_SHA:
                raise Unverified("TI transient library hash mismatch")
            (root/"ti.lib").write_bytes(buf)
        cli = backend["kind"] == "cli"
        if cli:
            cmd = [shutil.which("ngspice"), "-b", "bench.cir"]
            (root/".spiceinit").write_text("set ngbehavior=psa\n" if ti else "\n")
        else:
            cmd = [sys.executable, "-I", "-B", str(Path(spice_worker.__file__).resolve())]
        vectors = " ".join("v("+s+")" for s in signals)
        text = (deck + "\n.save "+vectors+"\n.control\nset wr_singlescale\nset numdgt=14\n"
                "run\nwrdata out.dat "+vectors+"\n"+("quit\n" if cli else "")+".endc\n.end\n")
        (root/"bench.cir").write_text(text, encoding="ascii")
        try:
            proc = subprocess.run(cmd, cwd=tmp, env=env, text=True, errors="replace",
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=240 if ti else TIMEOUT)
        except subprocess.TimeoutExpired as e:
            raise Unverified("ngspice timeout") from e
        log = proc.stdout
        path = root/"out.dat"
        match = re.search(r"(?i)ngspice[- ]+(\d+(?:\.\d+)*)", log)
        issue = re.search(r"(?im)(timestep too small|simulation.*aborted|fatal error|error:|"
                          r"singular matrix|convergence failed|unknown parameter|"
                          r"warning:(?! can't find the initialization file spinit))[^\r\n]*", log)
        if issue or proc.returncode or not path.is_file():
            raise Unverified(issue[0][:155] if issue else "ngspice failed to produce a trace")
        if path.stat().st_size > 160_000_000:
            raise Unverified("Oversize trace")
        a = np.loadtxt(path, ndmin=2)
        validate(a, stop, len(signals))
        return a, dict(version=match[1] if match else backend["kind"], bench=text,
                       trace_sha256=sha(path), samples=len(a), stop_s=float(a[-1,0]))


def validate(a, stop, n):
    if (len(a)<3 or a.shape[1]!=n+1 or not np.isfinite(a).all()
            or a[0,0] != 0 or not math.isclose(a[-1,0], stop, rel_tol=1e-7, abs_tol=1e-16)
            or np.any(np.diff(a[:,0])<=0)):
        raise Unverified("Non-finite, incomplete or unordered transient")


def port(c, resistance_mohm, inductance_nh, backend):
    """Incremental load at the IC. Upstream impedance and a local bypass at the tap.
    Both copper legs are folded into one differential series R,L. No package model.
    """
    step = c["step_ma"]*1e-3
    rise = c["rise_ns"]*1e-9
    fall = max(2e-6, 8*rise)
    stop = 2*fall
    start = fall/4
    points = [(0,0), (start,0), (start+rise,step), (fall,step), (fall+rise,0), (stop,0)]
    pwl = " ".join(f"{t:.14g} {a:.14g}" for t,a in points)
    link = (f"Rlink tap x {resistance_mohm*1e-3:.14g}\nLlink x chip {inductance_nh*1e-9:.14g}"
            if inductance_nh else "Vlink tap chip 0")
    deck = f"""LayoutCraft differential load pulse
Vbus src 0 {c['voltage_v']:.14g}
Rsrc src supply {c['source_mohm']*1e-3:.14g}
Lsrc supply tap {c['source_nh']*1e-9:.14g}
Resr tap r {c['esr_mohm']*1e-3:.14g}
Lesl r cap {c['esl_nh']*1e-9:.14g}
Cdec cap 0 {c['cap_f']:.14g}
{link}
Istep chip 0 PWL({pwl})
.options method=gear reltol=1e-6 abstol=1e-12 vntol=1e-9
.tran {rise/12:.14g} {stop:.14g} 0 {min(rise/12,stop/800):.14g}"""
    a, evidence = _transient(deck, ["chip","tap"], stop, backend)
    t, chip, tap = a.T
    # Check each ramp away from breakpoints against the known analytic RL drop.
    amps = np.interp(t, *zip(*points))
    slope = ((t>start)&(t<start+rise)).astype(float) - ((t>fall)&(t<fall+rise))
    expected = amps*resistance_mohm*1e-3 + slope*step/rise*inductance_nh*1e-9
    interior = np.logical_and.reduce([abs(t-x)>rise/4 for x,_ in points])
    if (not all(np.any((slope==i)&interior) for i in (-1,0,1))
        or abs(chip[0]-c["voltage_v"])>1e-6
        or np.max(abs((tap-chip-expected)[interior])) > 2e-6+np.max(abs(expected))*0.001):
        raise Unverified("Transient failed series RL cross-check")
    # At ideal PWL corners a differentiating branch can report nonphysical spikes.
    # Recover the physical IC voltage on each interval, including both one-sided limits.
    v = []
    for (x,i),(y,j) in zip(points, points[1:]):
        ts = np.r_[x,t[(t>x)&(t<y)],y]
        current = i+(j-i)*(ts-x)/(y-x)
        v.extend(np.interp(ts,t,tap)-current*resistance_mohm*1e-3
                 -(j-i)/(y-x)*inductance_nh*1e-9)
    evidence["waveform"] = sample(a, [np.argmin(tap),np.argmax(tap),np.argmin(chip),np.argmax(chip)])
    evidence["columns"] = ["time_s","raw_chip_v","tap_v"]
    metrics = dict(droop_mv=round(float(1000*(c["voltage_v"]-min(v))),6),
                   overshoot_mv=round(float(1000*(max(v)-c["voltage_v"])),6),
                   pulse_ir_mv=round(step*resistance_mohm,6))
    if min(v)<=0:
        raise Unverified("Assumed pulse exceeds linear supply model range")
    return metrics, evidence


def sample(a, important):
    return a[np.unique(np.r_[np.linspace(0,len(a)-1,181,dtype=int), important])].tolist()


def tps63070():
    """Fixed vendor compatibility fixture only. Never substitutes for the user's PCB."""
    record = dict(scope="TI SLVMBP8A compatibility only", model_sha256=TI_SHA, engine=engine(),
                  hardware="UNVERIFIED", layout_comparison=False)
    try:
        a, ev = _transient(TI_BENCH, ["vo","pg","vin"], 1e-3, record["engine"], ti=True)
        tail = a[a[:,0]>=.9e-3,1]
        if len(tail)<100 or not (a[0,1]<.1 and 4.5<min(tail)<=max(tail)<5.5):
            raise Unverified("Startup sanity check failed")
        record.update(status="COMPUTED", mean_last_100us_v=float(np.trapezoid(tail,a[-len(tail):,0])/
                      (a[-1,0]-a[-len(tail),0])), evidence=ev, waveform=sample(a,[np.argmax(a[:,1])]))
    except (ValueError, OSError) as exc:
        record.update(status="UNVERIFIED", reason=str(exc)[:160])
    return record


TI_BENCH = """TPS63070 smoke
.include ti.lib
Vbus bus 0 PWL(0 0 10u 3.3)
Rsrc bus vin 0.02
Cin vin 0 20u
Ven en 0 PWL(0 0 20u 0 21u 3.3)
X1 en fb fb2 0 la lb pg 0 vin aux vin vin vo vo 0 TPS63070_TRANS
Rpg pg vo 100k
Rfb2 fb2 0 10meg
Caux aux 0 100n
L1 la lx 1.5u
Rl lx lb 20m
R1 vo fb 523k
R2 fb 0 100k
Resr vo vc 5m
Cout vc 0 44u
Rload vo 0 25
.options method=trap reltol=0.003 abstol=1n vntol=10u chgtol=1e-13 trtol=4 itl4=100
.tran 50n 1m 0 10n"""


def regeneration(voltage_v, current_a, pulse_us, cap_uf, backend):
    """Specified net current into an isolated bus. Rectangular pulse area with finite 1% ramps."""
    seconds = pulse_us*1e-6
    farads = cap_uf*1e-6
    delta = current_a*seconds/farads
    if not 1e-5 <= delta <= 1000:
        raise Unverified("Pulse outside numerical bench range")
    deck = f"""Isolated net charge returned to DC link
Cbus bus 0 {farads:.14g}
.ic v(bus)={voltage_v:.14g}
Rleak bus 0 1e12
Iregen 0 bus PWL(0 0 {seconds*.1:.14g} 0 {seconds*.11:.14g} {current_a:.14g} {seconds*1.1:.14g} {current_a:.14g} {seconds*1.11:.14g} 0)
.options method=trap reltol=1e-7 abstol=1e-12
.tran {seconds/800:.14g} {seconds*1.3:.14g} 0 {seconds/800:.14g}"""
    a,ev = _transient(deck,["bus"],seconds*1.3,backend)
    if (abs(a[0,1]-voltage_v)>1e-7 or abs(a[-1,1]-voltage_v-delta)>max(1e-6,delta*1e-4)):
        raise Unverified("Bus charge cross-check failed")
    ev.update(columns=["time_s","bus_v"],waveform=sample(a,[np.argmax(a[:,1])]))
    return dict(rise_v=float(a[-1,1]-voltage_v),peak_v=float(max(a[:,1])),
                analytic_rise_v=delta),ev
