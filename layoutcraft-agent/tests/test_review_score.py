import unittest
import tempfile
from pathlib import Path
from copy import deepcopy
from layoutcraft import review_score as s
from layoutcraft.project import save,sha,digest


def populated(profile="motor"):
    spec=s.template(profile)
    obs={}
    for r in spec["items"]:
        if r["limit"] is None:r["limit"]=100
        obs[r["id"]]={k:s.observation(100 if r["direction"]=="min" else 0.,r["kind"],r["unit"],"fixture") for k in r["cases"]}
    return spec,obs


class TestBoardScore(unittest.TestCase):
    def test_same_board_under_multiple_profiles(self):
        for p in s.WEIGHTS:
            spec,obs=populated(p)
            a=s.evaluate(spec,'pcb','sch',obs)
            self.assertEqual((a["gate"],a["score"],a["eligible_for_ranking"]),("PASS",100.,True))
            self.assertEqual(len(a["axes"]),6)
            self.assertEqual(s.compare(a,a)["status"],"TIED")

    def test_hard_gate_independent_of_cost(self):
        spec,o=populated()
        o["opens"]["all"]["value"]=1
        a=s.evaluate(spec,"b","s",o)
        self.assertEqual(a["blocked"],["opens"])
        self.assertGreater(a["confirmed"],90)
        self.assertFalse(a["eligible_for_ranking"])
        self.assertEqual(a["gate"],"FAIL")

    def test_missing_and_review_not_zero(self):
        spec,o=populated()
        o["erc"]["all"]["review"]=True
        del o["thermal"]
        a=s.evaluate(spec,"b","s",o)
        self.assertIsNone(a["score"])
        self.assertEqual(a["gate"],"HOLD")
        self.assertEqual(a["possible"],100)
        self.assertEqual(a["assessed"],a["total"]-2)
        self.assertEqual(a["priority"][:2],["erc","thermal"])

    def test_wrong_kind_or_unit_unknown(self):
        spec,o=populated()
        o["thermal"]["AH"]["kind"]="geometry"
        o["supply"]["A"]["unit"]="V"
        self.assertEqual(set(s.evaluate(spec,"b","s",o)["required_missing"]),{"thermal","supply"})

    def test_protect_each_phase_even_with_better_worst_case(self):
        spec,o=populated()
        r=next(x for x in spec["items"] if x["id"]=="sense")
        r.update(cases=list("ABC"),limit=20,target=0,unit="mV")
        def run(values):
            o["sense"]={k:s.observation(x,"simulation","mV","record") for k,x in zip("ABC",values)}
            return s.evaluate(spec,"b","s",o)
        old=run([18,3,2])
        now=run([8,4,2])
        self.assertGreater(now["score"],old["score"])
        self.assertEqual(s.compare(now,old)["status"],"REGRESSION")
        self.assertEqual(s.compare(now,old)["losses"],[dict(key="sense@B",protected=True)])
        self.assertEqual(run([3,4,21])["gate"],"FAIL")

    def test_missing_mode_and_wrong_context(self):
        spec,o=populated("tec")
        del o["sense"]["35"]
        a=s.evaluate(spec,"b","s",o)
        self.assertIsNone(a["score"])
        self.assertEqual(s.compare(a,dict(a,context="other"))["status"],"INCOMPARABLE")
        self.assertEqual(s.compare(a,dict(a,source="other"))["status"],"INCOMPARABLE")

    def test_raw_spike_and_incomplete_series(self):
        d={k:dict(hold_min=40,hz=10,raw=True,last_60s_T_nom=[float(k)]*600) for k in ("25","35","45","50")}
        d["35"]["last_60s_T_nom"][5]=35.031
        d["45"]["last_60s_T_nom"].pop()
        d["25"]["raw"]=False
        d["50"]["hold_min"]=61
        self.assertEqual(s.tec_samples(d),{"35":(.031,.031)})

    def test_bad_rules(self):
        for change in (dict(limit=float("nan")),dict(cases=["a","a"]),dict(hard=False),dict(share=-1)):
            p=s.template()
            p["items"][3].update(change)
            with self.assertRaises(ValueError):s.validate(p)
        with self.assertRaises(ValueError):s.validate(dict(s.template(),weights=[0]*6))
        p=s.template("motor","hardware")
        next(q for q in p["items"] if q["id"]=="thermal")["kind"]="simulation"
        with self.assertRaises(ValueError):s.validate(p)

    def test_bounded_supplement(self):
        p=s.template()
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            meta=dict(board="A",source="B",policy=digest(p))
            evidence=dict(meta,author="fixture",method="sample",kind="quote",unit="元/板",values=dict(all=99),id="cost")
            save(folder/"a.json",evidence)
            save(folder/"set.json",dict(meta,records=[dict(file="a.json",id="cost",sha256=sha(folder/"a.json"))]))
            self.assertEqual(s.supplement(p,{},"A","B",folder/"set.json")["cost"]["all"]["value"],99)
            with self.assertRaises(ValueError):s.supplement(p,{},"X","B",folder/"set.json")
            save(folder/"a.json",dict(evidence,author="changed"))
            with self.assertRaises(ValueError):s.supplement(p,{},"A","B",folder/"set.json")

    def test_motor_coverage_and_phase_enforcement(self):
        motor=s.template("motor")
        self.assertEqual(sum(len(r["cases"]) for r in motor["items"]),44)
        r=next(q for q in motor["items"] if q["id"]=="thermal")
        r["cases"].remove("AL")
        with self.assertRaises(ValueError):s.validate(motor)

    def test_fixed_tec_threshold(self):
        spec=s.template("tec")
        next(r for r in spec["items"] if r["id"]=="signal")["limit"]=.1
        with self.assertRaises(ValueError):s.validate(spec)

    def test_input_compatibility_and_minimum(self):
        p,o=populated("converter")
        o["phase_margin"]["升压"]["value"]=99.9
        a=s.evaluate(p,"a","s",o)
        self.assertIn("phase_margin",a["blocked"])
        self.assertIn("未达标",s.markdown(a))
        self.assertEqual(s.compare(a,dict(a,policy="other"))["status"],"INCOMPARABLE")

    def test_outline_and_cost(self):
        p,o=populated("general")
        o["outline"]["height"]["value"]=101
        o["outline"]["width"]["value"]=50
        o["cost"]["all"]["value"]=1
        a=s.evaluate(p,"a","s",o)
        self.assertEqual(a["blocked"],["outline"])
        self.assertFalse(a["eligible_for_ranking"])

    def test_threshold_boundaries(self):
        p,o=populated("tec")
        o["signal"]["35"]["value"]=.030
        o["sense"]["50"]["value"]=.060
        self.assertEqual(s.evaluate(p,"b","s",o)["gate"],"PASS")
        o["signal"]["35"]["value"]=.030001
        self.assertEqual(s.evaluate(p,"b","s",o)["gate"],"FAIL")
