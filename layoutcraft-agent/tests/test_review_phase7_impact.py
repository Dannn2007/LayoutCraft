"""Phase 7 protocol 6. No network or PCB-specific lookup tables."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from .test_review_phase6 import MODULES, REL, netlist
from . import test_review_phase7_preflight as fixture
from layoutcraft import review_circuit as circuit, review_current as current
from layoutcraft import review_tradeoffs as trade, review_choices as choices
from layoutcraft import review_impact as impact, review_inherit as inherit, review_explore as explore


def graph(*extra,**opts):
    return circuit.graph(netlist(),MODULES,[dict(REL,**opts),*extra],[],budgets=True)


def row(rel,a=3,b=4):
    return dict(links=rel["links"],sheet=[dict(start=x,end=y,max_mohm=z)
        for (x,y),z in zip(rel["links"],[a,b])],copper_legs=[3,5],pad_legs=[2,4])


class ConditionalEstimates(unittest.TestCase):
    def setUp(self):
        self.g=graph(current_ma=500,dc_budget=dict(why="test margin",series=True,drop_mv=3))
        self.r=self.g["relations"]["loop"]

    def account(self,r):
        return trade.paths(self.g,dict(loop=r))["loop"]

    def test_actual_units_and_budget(self):
        data=self.account(row(self.r))
        self.assertEqual(data["drop_mv"],dict(value=3.5,remaining=-.5,status="EXCEEDED",limit=3))
        self.assertEqual(self.account(row(self.r,0,6))["drop_mv"]["status"],"WITHIN")
        self.assertEqual(self.account(row(self.r,None,6))["drop_mv"]["status"],"UNKNOWN")
        self.assertEqual(self.account(row(self.r,1,2))["legs"][0]["drop_mv"],.5)

    def test_no_independent_sums(self):
        g=graph(current_ma=500)
        data=trade.paths(g,dict(loop=row(self.r)))["loop"]
        self.assertNotIn("drop_mv",data)
        self.assertEqual(data["scope"],"separate")
        with self.assertRaises(ValueError):
            graph(current_ma=500,dc_budget=dict(why="no same current",drop_mv=20))
        self.assertFalse(trade.ring([["A.1","B.1"],["B.2","C.2"]],["1","2"]))
        self.assertFalse(trade.ring([["A.1","B.1"],["B.2","A.2"]],["1","1"]))
        self.assertFalse(trade.ring([["A.1","B.1"],["B.2","A.2"],["X.1","Y.1"],["X.2","Y.2"]],["1","2","3","4"]))

    def test_bad_numbers_and_sense(self):
        for value in [True,0,-1,float("nan"),float("inf")]:
            with self.assertRaises(ValueError):
                graph(current_ma=1,dc_budget=dict(why="x",series=True,drop_mv=value))
        with self.assertRaises(ValueError):
            graph(current_ma=1,sense=["A.1","B.1"],dc_budget=dict(why="same",sense_uv=1))
        with self.assertRaises(ValueError):
            graph(dc_budget=dict(why="missing current",series=True))
        with self.assertRaises(ValueError):
            trade.paths(self.g,dict(loop=dict(row(self.r),links=[])))

    def test_transfer_and_lost_probe(self):
        g=graph(current_ma=2,sense=["A.1","D.1"],dc_budget=dict(why="noise",sense_uv=2))
        r=row(self.r)
        x=trade.paths(g,dict(loop=r))["loop"]
        self.assertEqual(x["sense_uv"]["status"],"UNKNOWN")
        r["sheet"][0]["transfer"]=[dict(sense=["A.1","D.1"],abs_mohm=.25)]
        x=trade.paths(g,dict(loop=r))["loop"]
        self.assertEqual(x["sense_uv"]["value"],.5)

    def test_cancellation_never_hides_legs(self):
        a,b=row(self.r),row(self.r,5,2)
        v=trade.compare(self.g,dict(rows=dict(loop=a),job=9),dict(rows=dict(loop=b),job=2))
        self.assertEqual(v["dc"]["counts"],dict(costs=1,gains=1,unknown=0))
        self.assertEqual(v["dc"]["costs"][0]["delta_uv"],1000)
        self.assertEqual(v["paths"],[])

    def test_duplicate_conflict_and_missing(self):
        c=dict(relation="loop",metric="max_mohm",trend="down",pair=["A.1","B.1"],before=3,after=2)
        self.assertEqual(trade.balanced([c,c])["counts"]["gains"],1)
        self.assertEqual(trade.balanced([c,dict(c,pair=c["pair"][::-1],after=1)])["counts"]["unknown"],1)
        self.assertEqual(trade.balanced([dict(c,after=None)])["counts"]["unknown"],1)

    def test_short_view_keeps_both_directions(self):
        items=[dict(relation=str(i),metric="max_mohm",pair=[str(i),"return"],
                    before=3,after=4 if i==9 else 1) for i in range(10)]
        short=trade.balanced(items)
        self.assertEqual(len(short["costs"]),1)
        self.assertEqual(short["counts"]["gains"],9)

    def test_power_margin_precedes_static_or_geometry(self):
        g=impact.catalogue(netlist(),self.g)
        g["loop"]["impact"]=dict(kind="static",condition="slow switching")
        g["adc"]=dict(g["loop"],impact=dict(kind="sensitive",condition="low amplitude"))
        rows={k:row(r) for k,r in g.items()}
        order=lambda z:[q["relation"] for q in impact.priorities(g,rows,[],z,True)]
        self.assertEqual(order({}),["adc","loop"])
        self.assertEqual(order({"loop":self.account(row(self.r))}),["loop","adc"])
        self.assertEqual(order({"loop":self.account(row(self.r,None))}),["loop","adc"])

    def test_worst_contact_is_preserved(self):
        r=dict(row(self.r),copper_contacts=[[2,9],[3]])
        self.assertEqual(impact.total(r),12)
        r["copper_contacts"][1]=None
        self.assertIsNone(impact.total(r))


class Inference(unittest.TestCase):
    def test_direct_same_net(self):
        g=graph(links=[["A.1","D.1"],["D.1","B.1"]])
        self.assertIn([["A.1","B.1"]],impact.screen(netlist(),g).values())

    def test_implicit_group_can_be_predicted_then_checked(self):
        g=graph(links=[["A.1","D.1"],["D.1","B.1"]])
        k=next(iter(impact.screen(netlist(),g)))
        w=SimpleNamespace(source=netlist(),manifest=dict(phase6=dict(version=6)),
                          state=lambda j:(None,None,netlist(),None))
        plan=dict(goal="route endpoints",side_effect="move group",rollback="saved",expect={k:"down"})
        with patch.object(circuit.intent,"frozen",return_value=dict(circuit=g)):
            self.assertEqual(circuit.forecast(w,"route",1,plan),plan)
            with self.assertRaises(ValueError):
                circuit.forecast(w,"route",1,dict(plan,expect={"@invented":"down"}))

    def test_legacy_impact_dictionary_stays_compatible(self):
        c=dict(measurements=dict(rows={}),metric="pad_mm",sheet_model="test",
               sheet_delta={},review_order=[],predictions={},affected_modules={},
               deltas={},flags={},limits="",impact={"1":dict(moved=["R1"])})
        self.assertNotIn("impact",current.concise(dict(circuit=c))["circuit"])

    def test_commutation_without_specific_part_name(self):
        source=netlist()
        items=source["items"]
        items["A"]["functions"]={"1":"VIN","2":"PGND","3":"SW"}
        items["A"]["pins"]["3"]="X"
        items["A"]["pads"].append(dict(pin="3"))
        source["nets"]["X"].append(["A","3"])
        items["B"]["fp"]="Capacitor_SMD:generic"
        items["E"]["functions"]={"1":"K","2":"A"}
        items["E"]["pins"]["2"]="R"
        items["E"]["pads"].append(dict(pin="2"))
        source["nets"]["R"].append(["E","2"])
        hits=impact.screen(source,graph())
        self.assertIn([["B.1","A.1"],["A.3","E.1"],["E.2","B.2"]],hits.values())
        items["E"]["functions"]={}
        self.assertFalse(any(k.startswith("@commutation") for k in impact.screen(source,graph())))

    def test_effect_v6_only(self):
        effect=dict(kind="fast_edge",condition="fast output edge")
        graph(impact=effect)
        with self.assertRaises(ValueError):graph(impact=dict(effect,condition=" "))
        with self.assertRaises(ValueError):graph(impact=dict(effect,kind="critical"))
        with self.assertRaises(ValueError):circuit.graph(netlist(),MODULES,[dict(REL,impact=effect)],[])

    def test_preflight_preserves_condition_and_budget(self):
        case=fixture.PrePlacement()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.w.manifest["phase6"]["version"]=6
        case.opts["relations"][0].update(impact=dict(kind="power",condition="supply step"),
            current_ma=50,dc_budget=dict(why="test",series=True,drop_mv=25))
        self.assertIn("impact",case.submit())
        fixture.pre.confirm(case.w,"unchanged",add_relations=[dict(REL,id="aux",priority="P1")])
        frozen=fixture.intent.frozen(case.w)["circuit"]["relations"]["loop"]
        self.assertEqual(frozen["dc_budget"]["drop_mv"],25)
        self.assertEqual(frozen["impact"]["condition"],"supply step")


class Alternatives(unittest.TestCase):
    def setUp(self):
        self.w=SimpleNamespace(source=netlist())
        self.old=dict(A=[4,5,0],B=[11,5,0],D=[2,2,0],E=[5,6,90])
        self.src=dict(A=[7,7,90],B=[7,9,0],D=[2,2,0],E=[5,6,90])
        self.g=graph(dict(REL,id="sense",links=[["D.2","E.1"]]))

    def expand(self,*groups):
        self.w.state=lambda j:(None,None,{},dict(poses=self.src))
        with patch.object(inherit,"centers",side_effect=lambda d,p:p),patch.object(explore,"snapshot",
              return_value=dict(board="board",seal="seal")):
            return inherit.expand(self.w,self.old,self.g,dict(groups=list(groups),expectation="transform"))

    def test_donor_relative_and_tweaks(self):
        before=deepcopy(self.old)
        out,proof=self.expand(dict(relations=["loop"],from_job=7,pivot="A",turn=90,tweaks={"B":[.25,0,90]}))
        self.assertEqual(out,dict(A=[4,5,180],B=[6.25,5,180]))
        self.assertEqual(proof[0]["from_job"],7)
        self.assertEqual(before,self.old)

    def test_two_donors_and_overlaps(self):
        a=dict(relations=["loop"],from_job=7,pivot="A")
        b=dict(relations=["sense"],from_job=9,pivot="D",to_mm=[12,13])
        out,proof=self.expand(a,b)
        self.assertEqual(out["D"],[12,13,0])
        self.assertEqual([q["from_job"] for q in proof],[7,9])
        with self.assertRaises(ValueError):self.expand(a,dict(refs=["B"],turn=90))
        with self.assertRaises(ValueError):self.expand(dict(a,from_job=True))
        with self.assertRaises(ValueError):self.expand(dict(a,pivot="D"))
        with self.assertRaises(ValueError):self.expand(dict(a,relations=["missing"]))

    def test_reorder_cross_modules(self):
        out,proof=self.expand(dict(relations=["loop","sense"],pivot="B",dx_mm=4))
        self.assertEqual(set(out),set(self.old))
        self.assertFalse(proof)

    def test_donor_loss_no_fake_pass(self):
        q=inherit.compare_donor(dict(x=1,y=3,z=2),dict(x=2,y=2,z=None))
        self.assertEqual([a["change"]for a in q.values()],["HIGHER","LOWER","UNKNOWN"])

    def test_loose_limit_and_a_local_strength_are_distinct_from_winning(self):
        g=impact.catalogue(netlist(),graph(links=[["A.1","B.1"]]))
        values={j:dict(loop=dict(xy_mm=x,drop_mv=y)) for j,x,y in [(1,6,2),(3,10,1),(5,None,4)]}
        score=inherit.strengths(g,values,3,["loop"])
        self.assertEqual(score["other"][0]["from_job"],1)
        self.assertEqual(score["here"][0]["metric"],"drop_mv")
        self.assertEqual(score["unknown"][0]["missing"],[5])
        checks=[dict(id="a",metric="path_mm",op="<=",limit=12,a="B.1",b="A.1")]
        self.assertEqual(impact.audit_goals(checks,g,values,3)[0]["from_job"],1)

    def test_partner_and_invalid_candidates(self):
        pool=dict(eligible=[2,5,6])
        self.assertEqual(choices.alternative(pool,2,2),6)
        self.assertEqual(choices.alternative(pool,5,6),6)
        self.assertFalse(choices.eligible(dict(status="PASS",variant="a",trial=True)))
        self.assertFalse(choices.eligible(dict(status="PASS",variant="a",duplicate_of=1)))
        self.assertFalse(choices.eligible(dict(status="SEARCH_FAILED")))

    def test_pulse_summary(self):
        sim=dict(status="COMPUTED",against=9,conditions="same",change=dict(status="COMPUTED",
            rows=[dict(port=["A.1","A.2","B"],delta=[dict(droop_mv=k,overshoot_mv=0) for k in [-1,2]])]))
        self.assertEqual(choices.port_change(sim)["rows"][0]["delta_droop_mv"],[-1,2])
        self.assertEqual(choices.port_change(dict(sim,change={}))["status"],"UNVERIFIED")
