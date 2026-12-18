import unittest
from werkzeug.datastructures import MultiDict
from portal import workflow, footing_costs


def calc(*runs):
    form=MultiDict()
    for i,run in enumerate(runs):
        form.add('key',str(i))
        for key,value in dict({'length':10},**run).items():
            form[key+str(i)]=str(value)
    return workflow.estimate(workflow.read(form,{}),{})


def items(result):
    return {l['key']:(float(l['quantity']),l['default']) for l in result['lines']}


class FootingCosts(unittest.TestCase):
    def test_strip_rates(self):
        for rail,rate in zip(workflow.RAILS,[.78,1.30,2.15,2.59,3.99]):
            data=items(calc(dict(rail=rail,steps=2)))
            self.assertEqual(data[rail+'-10'],(2,round(rate*10,2)))
            self.assertEqual(data['cross'],(2,5.60))
            self.assertEqual(data['stripfix1'],(10,4))
            self.assertEqual(data['striphours1'],(4,70))
            self.assertEqual(data['steps1'],(6,70))
            self.assertEqual(data['supply1'],(4,275))
            self.assertEqual(data['pump1'],(1,1750))

    def test_combined_and_split(self):
        a=dict(length=100,width=20,depth=8)
        b=dict(mode='Pad',length=3,width=48,depth=12,pads=2)
        result=calc(a,b)
        self.assertEqual(result['pours']['1']['ordered'],5)
        self.assertEqual(items(result)['supply1'],(5,275))
        self.assertNotIn('pump2',items(result))
        separate=calc(a,dict(b,pour=2))
        self.assertEqual(items(separate)['supply1'],(4.5,275))
        self.assertEqual(items(separate)['supply2'],(4,275))
        self.assertEqual(items(separate)['pump2'],(1,1750))
        self.assertEqual(calc(dict(a,pump='no'))['pours']['1']['ordered'],3.5)
        self.assertNotIn('pump1',items(calc(dict(a,pump='no'))))

    def test_courses(self):
        b=dict(mode='Pad',length=3,width=48,depth=12,pads=2)
        result=calc(b)
        data=items(result)
        self.assertEqual(result['grid_count'],18)
        self.assertEqual(result['details'][0]['cross'],4)
        self.assertEqual(result['details'][0]['cut'],51)
        self.assertEqual(data['wire'],(1,None))
        self.assertEqual(data['padfix1'],(28,4))
        self.assertEqual(data['padhours1'],(11.2,70))
        self.assertEqual(data['stakes'],(2,30))
        self.assertEqual(result['details'][0]['dressed'],11.25)
        for key in ['fabric','bends']:
            self.assertNotIn(key,data)
        for depth in [6,8,10,12]:
            self.assertEqual(calc(dict(b,depth=depth))['details'][0]['sizes'],'2×'+str(depth))
        with self.assertRaises(ValueError):calc(dict(b,depth=15))
        self.assertEqual(calc(dict(b,depth=15,courses='8+10'))['details'][0]['dressed'],16.5)
        self.assertEqual(footing_costs.pack([3,3],(8,10,12,14,16),.01,[6.5]),{})

    def test_reinforcement(self):
        result=calc(dict(length=38,corners=2))
        self.assertEqual((result['dowels'],result['bends']),(14,6))
        self.assertEqual(items(result)['bends'],(6,None))
        self.assertEqual(items(result)['bar20'],(7,None))
        self.assertEqual(items(result)['bar10'],(1,None))
        # Two 17 ft bars each yield a 3 ft dowel. Three more dowels fit in ten feet.
        self.assertEqual(items(calc(dict(length=17)))['bar10'],(2,None))

    def test_dates_and_conflicts(self):
        for day,expected in [('11-30',False),('12-01',True),('03-31',True),('04-01',False)]:
            lines=calc(dict(when='2027-'+day,steps=1))['lines']
            self.assertEqual({l['key'] for l in lines if l.get('winter')},
                {'supply1','striphours1','steps1'} if expected else set())
        for bad in [dict(pump='no'),dict(when='2027-01-01'),dict(pour=0),dict(when='2027-02-29')]:
            with self.assertRaises(ValueError):calc({},bad)
