"""Contract bindings, provenance, ledger and fail-closed verdicts."""
import json
from pathlib import Path
from collections import Counter
from .catalog import ROOT, SOURCES, VERSION, UNITS, MINIMUM, digest, file_hash, catalog, compile_profile
from .inspectors import Inspector, Pending, require


def evidence(rule,binding,board,domain):
    spec=binding.get("evidence")
    require(spec,"需要人工、资料、仿真或测量证据")
    path=(domain/spec).resolve()
    require(path.is_relative_to(domain.resolve()) and path.is_file(),"证据索引必须在配置目录内")
    record=json.loads(path.read_text())
    claim=digest({k:v for k,v in binding.items() if k!="evidence"})
    require(record["basis"]==board["basis"] and record["binding_hash"]==claim and
            record["rule"]==rule["id"],"证据与当前工程或约束不匹配")
    artifact=(path.parent/record["artifact"]).resolve()
    require(artifact.is_relative_to(domain.resolve()) and artifact.is_file()
            and artifact.stat().st_size and file_hash(artifact)==record["sha256"],"证据原件缺失或指纹已变")
    require(record["reviewer"].strip() and record["method"].strip() and record["decision"] in ("PASS","FAIL"),
            "缺少复核人、方法或结论")
    return record["decision"],[{"method":record["method"],"reviewer":record["reviewer"],
                                "sha256":record["sha256"]}],"外部审阅结论，未复现实验"


def decide(ck,rule,binding,level,domain):
    key=rule["metric"]
    item={"id":rule["id"],"kind":rule["kind"],"level":level,"binding":binding,"metric":key,
          "unit":rule["unit"],"operator":rule["operator"],"limit":binding.get("limit",rule["defaults"]),
          "observed":None,"evidence":[]}
    try:
        require(level!="UNRESOLVED","升级条件待确认")
        if rule["kind"]=="baseline":
            status,rows,value=ck.baseline(key)
        elif key=="evidence":
            status,rows,value=evidence(rule,binding,ck.b,domain)
        else:
            value,rows=ck.measure(key,binding)
            if key in UNITS:
                ok=value>=binding["limit"] if key in MINIMUM else value<=binding["limit"]
            elif type(value)==bool:
                ok=value
            else: raise ValueError("需要明确判定")
            status="PASS" if ok else "FAIL"
        item.update(status=status,evidence=rows,observed=value)
    except (Pending,KeyError,TypeError,ValueError,OSError,AttributeError) as exc:
        item.update(status="PENDING",reason=str(exc)[:240])
    return item


def evaluate(board,profile,base=None,domain=Path(".")):
    if profile.get("layers") and profile["layers"]!=len(board["layers"]):
        raise ValueError("Profile layer count does not match board")
    active=compile_profile(profile)
    checker=Inspector(board,base)
    checks=[decide(checker,*arg,domain) for arg in active]
    rules=catalog()
    failed=[r for r in checks if r["level"]=="MUST" and r["status"]=="FAIL"]
    unresolved=[r for r in checks if r["level"] in ("MUST","UNRESOLVED") and r["status"]=="PENDING"]
    index={r["id"] for r in checks}
    report={"version":VERSION,"board":board["name"],"source_sha256":board["original"],
            "baseline_basis":base["basis"] if base else None,
            "basis":board["basis"],"context":board["hashes"],"refilled_sha256":board["refilled"],
            "profile":profile.get("name","全板基线"),"profile_sha256":digest(profile),
            "kicad":board["version"],"catalog_sha256":digest(rules),"sources_sha256":digest(SOURCES),
            "summary":dict(Counter(r["status"] for r in checks)),
            "active_ids":len(index),"unbound_ids":sorted(set(rules)-index),
            "scope":"仅判本次生效的规则。未绑定项、未启用的原生检查和未提供的工况不在结论内。",
            "counts":{k:len(board[k]) for k in ("parts","tracks","vias","layers","pads","planes")},
            "verdict":"FAIL" if failed else "PENDING" if unresolved else "PASS",
            "blocking_ids":sorted({r["id"] for r in failed+unresolved}),"checks":checks}
    report["report_hash"]=digest(report)
    return report
