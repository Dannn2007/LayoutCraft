import unittest
from copy import deepcopy
from unittest.mock import patch
from layoutcraft import portfolio,protection
from layoutcraft.project import MM

def fixture():
    refs="ABCD"
    d={'c':{'fixed':{},'sides':{},'edge':MM},
       'items':{r:dict(fp='MountingHole:M3',pads=[dict(x=0,y=0)]) for r in refs}}
    p={'poses':{r:[(5+30*(i%2))*MM,(5+30*(i//2))*MM,0] for i,r in enumerate(refs)},'size':[40*MM]*2}
    return d,p

class Support(unittest.TestCase):
    def test_four_corners(self):
        d,p=fixture()
        actual=protection.mechanical(d,p)
        self.assertFalse(actual["clustered"])
        self.assertEqual(actual["span_mm"],[30,30])
        self.assertEqual(actual["support_pct"],56.25)
    def test_cluster_and_fixed(self):
        d,p=fixture()
        for q in p["poses"].values():q[0]//=3
        self.assertTrue(protection.mechanical(d,p)["clustered"])
        d["c"]["fixed"]=deepcopy(p["poses"])
        self.assertFalse(protection.mechanical(d,p)["clustered"])
    def test_reserved_holes_respect_fixed(self):
        d,p=fixture()
        placed={'C':p['poses']['C']}
        def insert(r,x,y,a):
            self.assertNotIn(r,placed)
            placed[r]=[x,y,a]
            return True
        self.assertTrue(protection.reserve(d,p['size'],placed,insert))
        self.assertEqual(placed['C'],p['poses']['C'])
        self.assertEqual(len({tuple(x) for x in placed.values()}),4)
    def test_edge_gap(self):
        d,p=fixture()
        d['items']['J']=dict(fp="Connector:Part",bbox=[-MM,-MM,MM,MM])
        p["poses"]["J"]=[2*MM,18*MM,90]
        self.assertEqual(protection.mechanical(d,p)['ports']['J']['extra_mm'],0)

class Guard(unittest.TestCase):
    def setUp(self):
        self.net=dict(tier='primary',gap_mm=3,length_mm=10,covered_pct=70,longest_segment_gap_mm=1,vias=0)
        self.nets={'SCK':self.net,'CLK2':dict(self.net)}
        self.frame={'nets':[dict(self.net,net='SCK')]}
    def test_aggregate_masks_weak_clock(self):
        other=deepcopy(self.nets)
        other['CLK2']['gap_mm']=0
        other['SCK']['gap_mm']=4
        self.assertIn('SCK:gap_mm',protection.damage(self.nets,other))
    def test_via_and_coverage(self):
        for key,val in [('vias',1),('covered_pct',0),('longest_segment_gap_mm',2),('length_mm',11)]:
            trial=deepcopy(self.nets)
            trial['SCK'][key]=val
            self.assertTrue(protection.damage(self.nets,trial))
        self.assertFalse(protection.damage(self.nets,self.nets))
        self.assertTrue(protection.damage(self.nets,{}))
    def test_independent_action_bound_to_data(self):
        raw=dict(net="SCK",metric='gap_mm',fix='reserve',reason="reroute")
        result=portfolio.bind(raw,self.frame,'signal')
        self.assertEqual(result['observed'],3)
        for edit in [dict(net="FAKE"),dict(fix="override"),dict(metric="vias"),
                     dict(coordinates=[0,0]),dict(reason=[]),dict(fix="slide")]:
            with self.assertRaises(ValueError):portfolio.bind({**raw,**edit},self.frame,'signal')
        self.assertEqual(portfolio.bind({},self.frame,'signal'),{})
    def test_blind_packet(self):
        d,p=fixture()
        d["items"]={}
        p["poses"]={}
        d["strategy"]="secret-plan"
        payload=portfolio.packet(d,p,dict(pdn=dict(critical=self.nets)),'placement')
        self.assertNotIn("secret-plan",str(payload))
        self.assertNotIn("menu",payload)
    @patch('layoutcraft.portfolio.compare',return_value=[])
    def test_retention_and_direction(self,_):
        row=dict(status='DELIVERED',cost=10,source='s',metrics=dict(pdn=dict(critical=self.nets)))
        entries=dict(kernel=row,a=dict(row,cost=11),b=dict(row,cost=8))
        self.assertEqual(portfolio.choose(entries,'kernel','a','kernel')['selected'],'kernel')
        self.assertEqual(portfolio.choose(entries,'kernel','b','kernel')['selected'],'b')
        action=dict(net='SCK',metric='gap_mm',observed=3)
        self.assertEqual(portfolio.choose(entries,'kernel','b','kernel',action)['selected'],'kernel')
        entries['b']['status']='FAILED'
        self.assertEqual(portfolio.choose(entries,'kernel','b','kernel')['selected'],'kernel')
    @patch('layoutcraft.portfolio.compare',return_value=['SCK:gap_mm'])
    def test_lower_cost_cannot_buy_clock_regression(self,_):
        k=dict(status='DELIVERED',source='s',metrics={},cost=40)
        entries=dict(kernel=k,a=dict(k,cost=2))
        self.assertEqual(portfolio.choose(entries,'kernel','a','kernel')['selected'],'kernel')

