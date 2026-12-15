import unittest
from portal.guide_catalog import Index
from portal.guide import previews


def row(code,name,price,unit='',floor='',room='',status=''):
    return [code+' - '+name,str(price),unit,'','', 'Vendor','tags',floor,room,'',status]


class CatalogMapping(unittest.TestCase):
    def setUp(self):
        self.room=dict(floor='Main floor',name='Bedroom #2',height='9',length='12',width='12')
        self.answers={'Room':[self.room],'Closets':[dict(type='None')]}
        self.builder=dict(config={},drafts={'r':dict(order=1,answers=self.answers)})

    def run_room(self,rows):
        return {x['name']:x for x in previews(self.builder,dict(pricing='Markup',rate=0),rows)['r']['lines']}

    def test_location_and_explicit_link(self):
        name='Standard Lighting (1 per room)'
        rows=[row('07.0.2',name,n,'Each',f,'Bedroom #'+str(i)) for n,f,i in [
            (100,'Lower Floor',2),(120,'Main Floor',1),(140,'Main Floor',2)]]
        x=self.run_room(rows)['Ceiling fixture']
        self.assertEqual((x['price'],x['catalog_id'],x['vendor']),(14000,'2','Vendor'))
        self.builder['config']['links']={'Ceiling fixture|EA':'07.0.2 - '+name+' | Main Floor / Bedroom #1'}
        self.assertEqual(self.run_room(rows[::-1])['Ceiling fixture']['price'],12000)

    def test_prices_refresh_and_overrides(self):
        rows=[row('07.9.2.2','Single Pole Switch - Device, Box, Wire, Breaker',120)]
        x=self.run_room(rows)['White Decora single pole']
        self.assertEqual((x['price'],x['match']),(12000,'Inferred unit'))
        rows[0][1]='110'
        self.assertEqual(self.run_room(rows)[x['name']]['price'],11000)
        self.builder['drafts']['r']['overrides']={x['id']:dict(price='95',base=1)}
        self.assertEqual(self.run_room(rows)[x['name']]['price'],9500)

    def test_unsafe_rates_not_auto_matched(self):
        name='Shelving Labour'
        for rows in ([row('11.9.4',name,85,'LF')],[row('11.9.4',name,0,'HR')],
                     [row('11.9.4',name,85,'HR',status='Review pricing')],
                     [row('11.9.4',name,n,'hr') for n in (85,90)]):
            idx=Index(rows).for_room(self.room)
            x,code,status=idx.resolve('Closet installation','HR','Closets','Carpentry',None)
            self.assertIsNone(x)
            self.assertEqual(code,'11.9.4')
        x=Index([row('06.1.0','Lepage Vinyl PVC Windows',850,'EA')]).for_room(self.room)
        self.assertIsNone(x.resolve('Vinyl Fixed window allowance','SF','Windows','Windows',None)[0])

    def test_drywall_and_shelf(self):
        self.answers['Closets']=[dict(type='Reach-in',cw='6',frame='2×4')]
        lines=self.run_room([row('11.9.4','Shelf and Rod',20,'lin. ft.'),row('09.0.0','Upper Material Wall',.8,'sq ft'),
                             row('09.0.0','Main Install, Tape and Sand',2.25,'sf')])
        self.assertEqual(lines['Shelf and rod']['total'],12000)
        self.assertNotIn('White steel rod',lines)
        self.assertEqual(lines['Wall drywall']['price'],225)
        self.assertEqual(lines['Wall drywall material']['price'],80)

    def test_manual_unit_and_floor(self):
        x=Index([row('10.0.2','Vinyl Plank - Solid Core',6.20)]).for_room(self.room)
        self.assertIsNone(x.resolve('Floor covering','SF','Finishes','Flooring',None)[0])
        self.assertEqual(x.resolve('Floor covering','SF','Finishes','Flooring','[SF] 10.0.2 - Vinyl Plank - Solid Core')[0]['price'],620)

    def test_legacy_per_unit_labels_and_zero_prices(self):
        rows=[row('11.0.1.2','Interior door knobs',35,'per door'),
            row('09.0.0','Main Install, Tape and Sand',2.25,'per surface square foot'),
            row('07.0.2','Standard Lighting (1 per room)',250,'per unit'),
            row('11.0.1','Doors - Stain/Varathane Material',25,'EA'),
            row('07.9.2.2','Paradigm - Switches and dimmers, Lutron',0,'EA')]
        self.answers['Doors']=[dict(door='Double swing',frame='2×6')]
        self.answers['Electrical']=[dict(pots=True)]
        lines=self.run_room(rows)
        self.assertEqual(lines['Stained slab supplies']['total'],5000)
        self.assertEqual(lines['Privacy handles']['total'],7000)
        self.assertEqual(lines['Ceiling fixture']['match'],'Mapped')
        self.assertEqual(lines['Wall drywall']['price'],225)
        self.assertIsNone(lines['Decora dimmer']['price'])

    def test_labour_rate_scope(self):
        self.answers['Doors']=[dict(door='Single swing',frame='2×4')]
        self.builder['config']['rates']={'Labour|HR':'85','Hardware installation|HR':'71'}
        lines=self.run_room([])
        self.assertEqual(lines['Hardware installation']['price'],7100)
        self.assertEqual(lines['Casing installation']['price'],8500)
