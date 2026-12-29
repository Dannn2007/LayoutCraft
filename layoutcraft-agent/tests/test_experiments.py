from copy import deepcopy
from itertools import permutations
from types import SimpleNamespace
from unittest import TestCase
from layoutcraft import experiments as exp,topology as t,freerouting
from layoutcraft.project import MM
from tests.test_topology import trial


class StableDecision(TestCase):
    def test_score_uses_wire_and_individual_detours(self):
        a,b=trial('a',10),trial('b',11)
        a["metrics"]["total"]["mm"]+=25
        self.assertEqual(t.select([a,b]),b)
        a["metrics"]["total"]["mm"]-=25
        self.assertEqual(t.select([a,b]),a)
        a["detours"]={"N":12}
        self.assertEqual(t.select([a,b]),b)

    def test_order_and_electrical_veto(self):
        a,b,c=trial('x',12),trial('y',12),trial('z',2)
        c['metrics']['reference']['clock']['uncovered_mm']=2
        for group in permutations([a,b,c,dict(status='NO_ROUTE')]):
            self.assertIs(t.select(group),a)
            self.assertEqual(c["guard"],["return_clock"])
            self.assertFalse(c["pareto"])
            self.assertIsNone(c["trade"])
        self.assertIsNone(t.select([dict(status='FAIL')]))
        with self.assertRaises(ValueError):t.select([a,deepcopy(a)])

    def test_fallback_guards_even_if_cheap(self):
        a,b=trial('x',12),trial('y',0)
        b['metrics']['power_copper']['unresolved']=1
        self.assertEqual(t.select([b,a]),a)
        self.assertIn('unresolved',b['guard'])

    def test_small_pitch_only_when_inferred(self):
        pins=[dict(pin=str(i),shapes={"0":[1]},through=False,x=i*500000,y=0) for i in range(8)]
        opts=SimpleNamespace(router="native",freerouting_net=[])
        for cfg,expected in (({},True),({"clearance_mm":.25},False),({"width_mm":.25},False)):
            d=dict(items={'U':dict(pads=pins)},context={},decision_policy=t.POLICY,joint={'example':True})
            freerouting.infer_fanout(d,opts,cfg,{})
            self.assertEqual(bool(d.get("auto_fanout")),expected)

class Experiments(TestCase):
    def test_rigid_body_transform_is_reversible(self):
        p={'poses':{'C':[MM,MM,90],'R':[2*MM,MM,0],'J':[10,5,90]}}
        old=deepcopy(p)
        q=exp.move(p,['C','R'],90,MM,0)
        self.assertEqual(q['poses']['R'],[2*MM,0,90])
        self.assertEqual(q['poses']['J'],old['poses']['J'])
        self.assertEqual(p,old)
        self.assertEqual(exp.move(q,['C','R'],270,-MM,0),p)

    def test_fixed_block_excluded(self):
        p={'blocks':{'a':['C','U']}}
        for key in ['fixed','sides']:
            d=dict(c=dict(fixed={},sides={}))
            d["c"][key]['C']=True
            self.assertEqual(list(exp.rigid(d,p,{},lambda:None,set())),[])

    def test_bounded_experiment(self):
        valid=dict(op="try",goal="wire",id="p",hypothesis="测试短线")
        for msg in (dict(valid,id="old"),dict(valid,goal="waive"),dict(valid,xy=[4,7]),
                    dict(valid,hypothesis=""),dict(op="finish",reason="x"),dict(op="route",reason="x")):
            with self.assertRaises(ValueError):exp.validate(msg,{"p"},False,{"wire":3})
        self.assertEqual(exp.validate(valid,{"p"},False,{"wire":3}),valid)
        self.assertEqual(exp.validate(dict(op="finish",reason="x"),set(),True,{})["op"],"finish")

    def test_failures_and_negative_results(self):
        a=trial("p",11)
        a.update(guard=[],detours={},reason=[])
        action=dict(op="try",id="p",goal="vias",hypothesis="减少一孔")
        prior=dict(action=action,baseline={"vias":10})
        self.assertEqual(exp.note(a,a,prior)["outcome"],"worse")
        a["guard"]=["pair"]
        self.assertEqual(exp.note(a,a,prior)["outcome"],"blocked")
        self.assertEqual(exp.note(dict(id="x",status="NO_ROUTE",reason="pad"),None,prior)["outcome"],"blocked")

    def test_grounded_enable_cannot_complete_input_loop(self):
        from layoutcraft.power import ground_returns
        part=dict(pins={'1':'GND','2':'GND','3':'GND','4':'VCC','5':'GND'},
                  functions={'1':'OFF_1','2':'GND_2','3':'PAD_3','4':'VSS_4','5':'ADDR_5'})
        self.assertEqual(ground_returns(part,'GND'),['2','3'])

    def test_mechanical_hole_margin(self):
        from layoutcraft.router import npth_margin
        pad=dict(through=True,plated=False)
        self.assertEqual(npth_margin(pad,200000),250000)
        self.assertEqual(npth_margin(pad,350000),350000)
        self.assertEqual(npth_margin(dict(pad,plated=True),200000),200000)

    def test_regional_proposal_gets_route_evidence(self):
        from layoutcraft.agent import Agent
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as folder:
            a=SimpleNamespace(check=lambda:None,path=Path(folder),pool={},
                       d=dict(joint=dict(enabled=True),power=dict(enabled=True),topology=True))
            with patch('layoutcraft.agent.errors',return_value=[]),patch('layoutcraft.objectives.estimate',return_value={}), \
                 patch('layoutcraft.power.loop_estimate',return_value=3),patch('layoutcraft.topology.plan_layers',return_value={'crossings':2}):
                self.assertEqual(Agent.add(a,[dict(id='X')]),['X'])
                self.assertEqual(a.pool['X']['estimate']['loop'],3)
                self.assertEqual(a.pool['X']['topology']['crossings'],2)
                self.assertEqual(a.pool['X']['search']['method'],'regional')
