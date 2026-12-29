"""Isolated routing, geometry, guard and rollback fixtures. No board-specific coordinates."""
from copy import deepcopy
import unittest
import shapely as sh
from layoutcraft import topology as top,objectives
from layoutcraft.project import MM
from tests.test_joint import synthetic,board

def trial(name,count):
    m=objectives.measure(synthetic(),board())
    m['total']['vias']=count
    m['power_copper']=dict(phase_total=18,additional_mm2=4,bridges=[dict(connected=True)],
            loop_total_mm=11,unresolved=0,loops=[dict(pin='M.1',projected_mm=5),dict(pin='M.2',projected_mm=6)])
    return dict(id=name,metrics=m,status='PASS',actual=dict(total=count))

def options():
    return dict(c=dict(critical=['CRIT'],planes=['GND','PWR'],widths={},thermal={'H':2}),
                power=dict(protected=['QUIET']),joint=dict(groups=dict(phase=['PH'],clock=['XT'],analog=['A'])))

class TopologyChecks(unittest.TestCase):
    def test_only_strict_interior_chord_crossings(self):
        a,b=(0,0),(8,8)
        self.assertTrue(top.crosses(a,b,(0,8),(8,0)))
        self.assertFalse(top.crosses(a,b,(0,0),(8,0)))
        self.assertFalse(top.crosses(a,b,(3,3),(4,4)))

    def test_exit_axes_follow_rotation_and_through_hole(self):
        q=dict(x=0,y=MM,bbox=[-250000,0,250000,2*MM],plated=False)
        self.assertEqual(top.exit_options(q,[0,0,90]),[[0,2500000],[0,-500000]])
        q['plated']=True
        self.assertFalse(top.exit_options(q,[0,0,90]))

    def test_layer_cut_and_fixed_pins(self):
        d=options()
        d.update(items={},policy={})
        poses={}
        for n,(a,b) in {'GND':(0,4),'XT':(0,4),'D':(4,0),'E':(3,1),'F':(2,2)}.items():
            d['policy'][n]=dict(layers=None,via_allowed=True)
            for i,y in enumerate([a,b]):
                r=n+str(i)
                poses[r]=[i*5*MM,y*MM,0]
                d['items'][r]=dict(pads=[dict(x=0,y=0,bbox=[0,0,1,1],pin='1',plated=False)],pins={'1':n})
        d['policy']['D']['layers']=['F.Cu']
        lanes=top.plan_layers(d,dict(poses=poses))
        self.assertNotIn('GND',lanes['nets'])
        self.assertNotIn('XT',lanes['back'])
        self.assertNotIn('D',lanes['back'])
        self.assertTrue(lanes['crossings']>lanes['residual'])
        self.assertEqual(lanes,top.plan_layers(d,dict(poses=dict(reversed(list(poses.items()))))))

        d["policy"]["XT"]["layers"]=["B.Cu"]
        enforced=top.plan_layers(d,dict(poses=poses))
        self.assertIn('XT',enforced['back'])
        self.assertEqual(enforced['nets']['XT']['layer'],'B.Cu')
        self.assertNotIn('D',enforced['back'])

    def test_explicit_role_accounting(self):
        w=dict(vias=[[n,[0,0]] for n in ('GND','PWR','CRIT','H','XT','A','PH','D','D')])
        self.assertEqual(top.actual(options(),w),dict(total=9,plane=2,protected=5,signals={'D':2},signal_vias=2))

    def test_projected_crossing_is_not_connectivity(self):
        pp=[dict(net='N',plated=False,copper={0:sh.box(-1,0,1,1)}),
            dict(net='N',plated=False,copper={1:sh.box(5,4,6,6)})]
        w=dict(tracks=[['N',0,[0,0],[5,0],1],['N',1,[5,0],[5,5],1]],vias=[])
        self.assertEqual(top.open_signals(pp,w,['N'],1),['N'])
        w["vias"]=[['N',[5,0]]]
        self.assertFalse(top.open_signals(pp,w,['N'],1))
        w['vias'].clear()
        pp.append(dict(net='N',plated=True,copper={z:sh.box(4,-1,6,1) for z in (0,1)}))
        self.assertFalse(top.open_signals(pp,w,['N'],1))

    def test_isolated_multidrop_and_orphan(self):
        pp=[dict(net='S',plated=False,copper={0:sh.Point(i,0).buffer(.25)}) for i in range(3)]
        w=dict(vias=[],tracks=[['S',0,[0,0],[1,0],.1]])
        self.assertEqual(top.open_signals(pp,w,['S'],1),['S'])
        w['tracks'].append(['S',0,[1,0],[2,0],.1])
        self.assertFalse(top.open_signals(pp,w,['S'],1))
        w['tracks'].append(['S',0,[3,3],[5,3],.1])
        self.assertEqual(top.open_signals(pp,w,['S'],1),['S'])

    def test_path_choice_filters_disconnected_or_long_alternatives(self):
        clean=dict(source='a',actual=dict(total=15),status='ROUTED',detours={},mm=100,sensitive={'filter':6})
        bad=dict(clean,source='b',actual=dict(total=9),sensitive={'filter':7})
        long=dict(clean,source='c',actual=dict(total=6),mm=105)
        win=dict(clean,source='d',actual=dict(total=13),mm=102)
        values=[clean,bad,dict(status='NO_ROUTE'),long,win]
        self.assertEqual(top.choose_route(values),'d')
        self.assertEqual(top.choose_route(list(reversed(values))),'d')
        self.assertEqual(bad['guard'],'sensitive_detour')
        self.assertEqual(long['guard'],'total_detour')
        self.assertIsNone(top.choose_route([dict(status='NO_ROUTE')]))

    def test_electrical_veto_and_replay(self):
        ref,other=trial('ref',22),trial('other',18)
        rows=[dict(status='FAIL'),ref,other]
        self.assertEqual(top.select(rows)['id'],'other')
        other['metrics']['reference']['diff']['uncovered_mm']+=1
        self.assertEqual(top.select(rows)['id'],'ref')
        self.assertIn('return_diff',other['guard'])
        frozen=deepcopy(rows)
        top.select(rows)
        self.assertEqual(frozen,rows)

    def test_loop_sharing_cannot_hide_longer_bank(self):
        a,b=trial('a',18),trial('b',12)
        legs=b['metrics']['power_copper']['loops']
        legs[0]['projected_mm']=1
        legs[1]['projected_mm']=7
        self.assertEqual(top.select([a,b])['id'],'a')
        self.assertIn('loop:M.2',b['guard'])

    def test_keep_companion_and_supply_neck(self):
        a,b=trial('a',18),trial('b',12)
        b['metrics']['power_copper']['bridges']=[]
        b['metrics']['groups']['phase']['min_mm']=.1
        b['metrics']['pairs'][0]['skew_mm']+=.5
        self.assertEqual(top.select([a,b])['id'],'a')
        self.assertEqual(set(b['guard']),{'phase_neck','pair','parallel'})
