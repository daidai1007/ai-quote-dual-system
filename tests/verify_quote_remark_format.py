"""Fixed configuration ordering, per-cabinet counts, no guessed requirements."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'desktop_client'))
from quote_configuration_remark import build_configuration_remark as build, source_configuration


def product():
    return dict(product_family='JP',material_code='SUS304',coating_type='橘纹',display_color='RAL7035',
        quantity=9,cabinet_body_thickness_mm=1.5,single_door_count=1,double_door_count=0,
        quote_configuration=dict(drawing_number='D-001',material_number='M-01',door_thickness_mm=2,
            side_panel_removable=True,rear_panel_removable=False,processing_requirements='开孔、丝印',
            excluded_items=['空调'],protection_rating='IP54',packaging_requirements='木箱包装',
            installation_plate_delivery='安装板先发'),
        attachments=[dict(item_name='安装板',quantity=1,thickness_mm=2.5,material_name='镀锌',position='后部'),
            dict(item_name='固定底座',height_mm=100,color='黑色',quantity=1),
            dict(item_name='门锁',model_code='MS821',quantity=2,unit='把'),
            dict(item_name='220V照明灯及行程开关',quantity=1),
            dict(item_name='门限位器',quantity=2,unit='套'),dict(item_name='接地线',quantity=3),
            dict(item_name='文件夹',specification='A4',quantity=1),
            dict(item_name='风机',brand='国产',voltage='220V',model_code='SG220',quantity=2),
            dict(item_name='滤网',brand='国产',model_code='FU9804',quantity=4),
            dict(item_name='三排安装梁',quantity=4,position='左右各2根'),
            dict(item_name='木托',custom=True,specification='按图',quantity=1,unit='件')])


class ConfigurationFormat(unittest.TestCase):
    def test_surface_selection_takes_priority_over_saved_drawing_texture(self):
        item = product()
        item['quote_configuration'].update(surface_treatment='喷塑', texture='橘纹')
        item['display_color'] = 'RAL9002 灰白'
        for coating in ('无', '不喷塑', '不喷涂'):
            with self.subTest(coating=coating):
                item['scheme2_selected_surface'] = coating
                old_item = deepcopy(item)
                remark = build(item)
                self.assertIn('，' + coating + '，', remark)
                self.assertNotIn('RAL9002', remark)
                self.assertNotIn('橘纹', remark)
                self.assertEqual(item, old_item)

        item['scheme2_selected_surface'] = '平光'
        self.assertIn('喷塑RAL9002 灰白平光', build(item))
        self.assertNotIn('橘纹', build(item))

    def test_surface_uses_coating_code_then_drawing_fields_when_selection_is_missing(self):
        item = product()
        item['quote_configuration'].update(surface_treatment='喷塑', texture='橘纹')
        item['coating_type'] = '平光'
        self.assertIn('喷塑RAL7035平光', build(item))
        item.pop('coating_type')
        self.assertIn('喷塑RAL7035橘纹', build(item))

    def test_catalogue_supply_names_and_piece_counts(self):
        cases = (
            ('JA、JE箱小方锁改为搭扣锁(1把)', '配搭扣锁1件。', '配搭扣锁2件。'),
            ('外部眉头(柜体顶板上方)', '配外部眉头1件。', '配外部眉头2件。'),
            ('JA、JE顶部加吊环(2个)', '配吊环2个。', '配吊环4个。'),
        )
        for name, single, double in cases:
            for variant in (name, name.replace('(', '（').replace(')', '）'), '所有型号'+name, '柜体1｜'+name):
                item = dict(quantity=9, attachments=[dict(item_name=variant, model_code='所有型号',
                    quantity=1, unit='件')])
                before = deepcopy(item)
                self.assertEqual(build(item), single)
                self.assertEqual(item, before)
                item['attachments'][0]['quantity'] = 2
                self.assertEqual(build(item), double)
        row = dict(item_name=cases[2][0], quantity=2, attachment_price_sign=-1, ganged_cabinet_index=0)
        self.assertEqual(build(dict(attachments=[row])), '扣减吊环4个（柜体1，单台）。')
        for quantity in (0, None, ''):
            row['quantity'] = quantity
            self.assertEqual(build(dict(attachments=[row])), '')

    def test_attachment_models_are_omitted_but_entered_specs_remain(self):
        item = dict(attachments=[
            dict(item_name='三排安装梁', model_code='JP760240', quantity=2),
            dict(item_name='电脑托盘', model_code='JP930040', specification='800×400mm', quantity=1),
        ])
        before = deepcopy(item)
        self.assertEqual(build(item), '配三排纵梁2根，配电脑托盘（800×400mm）1件。')
        self.assertEqual(item, before)
        item['attachments'][1]['specification'] = 'JP930040'
        self.assertNotIn('JP930040', build(item))

    def test_ms830_upgrade_uses_supply_name_and_selected_piece_count(self):
        for name in ('平面锁改为MS830锁','柜体1｜平面锁改为MS830锁'):
            item=dict(quantity=9,attachments=[dict(item_name=name,quantity=1,unit='把',
                model_code='MS830',specification='原平面锁更换',formula_amount=10,quick_amount=20)])
            before=deepcopy(item)
            self.assertEqual(build(item),'配MS830锁1件。')
            self.assertEqual(item,before)
        self.assertEqual(build(dict(attachments=[dict(item_name='柜体1｜平面锁改为MS830锁',
            quantity=1,ganged_cabinet_index=0)])),'配MS830锁1件（柜体1，单台）。')
        self.assertEqual(build(dict(attachments=[dict(name='平面锁改为MS830锁',quantity=2)])),
                         '配MS830锁2件。')
        for quantity in (0,None,''):
            self.assertEqual(build(dict(attachments=[dict(item_name='平面锁改为MS830锁',quantity=quantity)])),'')
        self.assertEqual(build(dict(quote_remark_source='平面锁改为MS830锁',attachments=[])),'')

    def test_selected_silkprint_uses_only_fixed_phrase_without_quantity_or_details(self):
        for quantity in (None,1,2,20):
            row=dict(item_name='丝印',quantity=quantity,unit='处',model_code='MODEL',
                     specification='300×200',brand='品牌',position='前门',ganged_cabinet_index=0,
                     formula_amount=10,quick_amount=20)
            item=dict(quantity=9,attachments=[row,deepcopy(row)])
            before=deepcopy(item)
            self.assertEqual(build(item),'配丝印。')
            self.assertEqual(item,before)
        self.assertEqual(build(dict(attachments=[dict(name='丝印',quantity=1)])),'配丝印。')
        self.assertEqual(build(dict(attachments=[dict(item_name='柜体1｜丝印',quantity=1)])),'配丝印。')
        self.assertEqual(build(dict(attachments=[dict(item_name='丝印',quantity=0)])),'')

    def test_silkprint_leaves_other_attachments_and_explicit_processing_unchanged(self):
        item=dict(quote_configuration=dict(processing_requirements='开孔、丝印'),attachments=[
            dict(item_name='丝印',quantity=2),dict(item_name='门锁',model_code='MS821',quantity=2,unit='把'),
            dict(item_name='接地线',quantity=3),dict(item_name='丝印支架',quantity=2,unit='件')])
        self.assertEqual(build(item),'配门锁2把，配接地线3根，配丝印，配丝印支架2件。按图开孔、丝印。')

    def test_full_template_exact_order_units_and_single_cabinet_counts(self):
        item=product();before=deepcopy(item)
        expected=('D-001/M-01，仿威图JP柜，侧板、后背板可拆。不锈钢304，喷塑RAL7035橘纹，柜体1.5mm，门板2mm，配2.5mm镀锌安装板1块（后部）。'
            '前单开门，后背板；配100mm高黑色固定底座1件。'
            '配门锁2把，配220V照明灯及行程开关1套，配门限位器2套，配接地线3根，配A4文件夹1个，'
            '配国产220V风机2只，配国产滤网4只，配三排纵梁4根（左右各2根），配木托（按图）1件。'
            '按图开孔、丝印；不含空调；IP54；木箱包装；安装板先发。')
        self.assertEqual(build(item),expected)
        self.assertEqual(item,before)
        for quantity in (1,2,20):
            item['quantity']=quantity;self.assertEqual(build(item),expected)

    def test_unknown_fields_are_omitted_and_no_common_defaults_are_invented(self):
        self.assertEqual(build({}), '')
        self.assertEqual(build(dict(material_code='SUS316',attachments=[])),'不锈钢316。')
        actual=build(dict(product_family='JP',attachments=[dict(item_name='风机')]))
        self.assertEqual(actual,'仿威图JP柜，侧板、后背板可拆。柜体1.5mm，门板2mm。')
        for value in ('2.5','RAL7035','IP54','不可拆','不含','【'):
            self.assertNotIn(value,actual)

    def test_source_requirements_are_copied_and_parsed_without_business_terms(self):
        source=dict(drawing_number='X-01',reviewed_remark='柜体1.2mm，门板1.8mm；侧板可拆，后背板不可拆；'
            '按图开孔300×70mm、丝印；不配风机但配滤网；IP65，木箱包装，安装板先发；付款月结，报价7天有效')
        item=source_configuration(source)
        source['reviewed_remark']='后来改过的图纸'
        item.update(product_family='JE',material_code='SECC',attachments=[dict(item_name='滤网',quantity=2,model_code='F1')])
        actual=build(item)
        for part in ('X-01','柜体1.2mm','门板1.8mm','侧板可拆','后背板不可拆','配滤网2只',
                     '按图开孔300×70mm、丝印','不含风机','IP65','木箱包装'):
            self.assertIn(part,actual)
        for part in ('付款','7天','后来改过','不含风机但配滤网','安装板先发'):
            self.assertNotIn(part,actual)

    def test_operator_fields_win_over_source_and_no_spray_does_not_claim_color(self):
        item=product();item['coating_type']='不喷塑';item['quote_remark_source']='柜体9mm，门板9mm'
        self.assertIn('柜体1.5mm，门板2mm',build(item))
        self.assertNotIn('喷塑RAL7035',build(item))
        self.assertNotIn('橘纹',build(item))

    def test_front_rear_choices_and_ambiguous_legacy_counts(self):
        cases=[('SINGLE','PANEL',(1,0),'前单开门，后背板'),('SINGLE','SINGLE',(2,0),'前单开门，后单开门'),
               ('SINGLE','DOUBLE',(1,1),'前单开门，后双开门'),('DOUBLE','PANEL',(0,1),'前双开门，后背板'),
               ('DOUBLE','SINGLE',(1,1),'前双开门，后单开门'),('DOUBLE','DOUBLE',(0,2),'前双开门，后双开门')]
        for front,rear,counts,expected in cases:
            item=dict(single_door_count=counts[0],double_door_count=counts[1],door_position=dict(front=front,rear=rear))
            self.assertEqual(build(item),expected+'。')
        self.assertEqual(build(dict(single_door_count=1,double_door_count=1)),'')

    def test_ganged_child_and_shared_counts_are_not_multiplied_or_divided(self):
        item=dict(product_family='JP',quantity=10,ganged_cabinet_count=2,
            ganged_cabinets=[dict(width_mm=800,door_position=dict(front='SINGLE',rear='DOUBLE')),
                            dict(width_mm=600,door_position=dict(front='DOUBLE',rear='SINGLE'))],
            attachments=[dict(item_name='风机',quantity=2,ganged_cabinet_index=0),
                         dict(item_name='风机',quantity=3,ganged_cabinet_index=1),
                         dict(item_name='接地线',quantity=4)])
        actual=build(item)
        for part in ('2并柜，宽800mm＋600mm','柜体1：前单开门，后双开门','柜体2：前双开门，后单开门',
                     '配风机5只（每组）','配接地线4根（每组）'):
            self.assertIn(part,actual)
        self.assertEqual(build(json.loads(json.dumps(item))),actual)

    def test_four_cabinets_merge_identical_supplies_and_preserve_selected_rows(self):
        item=dict(product_family='JP', quantity=7, ganged_cabinet_count=4,
                  ganged_cabinets=[dict(width_mm=800) for _ in range(4)], attachments=[])
        for index in range(4):
            for name,extra in (
                ('安装板',dict(width_mm=800,height_mm=1800)),
                ('固定底座',dict(height_mm=200,depth_mm=600)),
                ('通风顶罩',dict(width_mm=800,height_mm=600,depth_mm=80,
                                 manual_inputs={'通风顶罩高度':80})),
                ('内门',{}),
            ):
                item['attachments'].append(dict(item_name=name,quantity=1,ganged_cabinet_index=index,
                    formula_amount=12.5,quick_amount=20,**extra))
        before=deepcopy(item)
        result=build(item)
        for label in ('2.5mm镀锌安装板4块','200mm高固定底座4件','通风顶罩4件','内门4件'):
            self.assertEqual(result.count(label+'（每组）'),1)
        self.assertNotIn('单台',result)
        self.assertNotIn('（柜体1，',result)
        self.assertEqual(item,before)

    def test_different_models_sizes_positions_and_signs_stay_separate(self):
        pairs=[
            ({'model_code':'A'},{'model_code':'B'}),
            ({'width_mm':800},{'width_mm':1000}),
            ({'material_code':'SECC'},{'material_code':'SUS304'}),
            ({'position':'前门'},{'position':'后门'}),
            ({'manual_inputs':{'通风顶罩高度':80}},{'manual_inputs':{'通风顶罩高度':100}}),
        ]
        for left,right in pairs:
            item=dict(ganged_cabinet_count=2,attachments=[
                dict(item_name='附件',quantity=1,ganged_cabinet_index=0,**left),
                dict(item_name='附件',quantity=2,ganged_cabinet_index=1,**right)])
            result=build(item)
            self.assertIn('1件',result)
            self.assertIn('2件',result)
            self.assertNotIn('3件',result)
        item=dict(ganged_cabinet_count=2,attachments=[
            dict(item_name='安装板',quantity=2,attachment_price_sign=-1,ganged_cabinet_index=0),
            dict(item_name='安装板',quantity=-3,ganged_cabinet_index=1),
            dict(item_name='安装板',quantity=1)])
        self.assertTrue(build(item).endswith('扣减安装板5块（每组），配安装板1块（每组）。'))

    def test_deduction_is_not_claimed_as_supply_or_an_invented_exclusion(self):
        item=dict(attachments=[dict(item_name='安装板',quantity=2,attachment_price_sign=-1),
                               dict(item_name='安装板',quantity=1)])
        self.assertEqual(build(item),'扣减安装板2块，配安装板1块。')
        self.assertNotIn('不含',build(item))

    def test_active_cost_part_thickness_can_supply_door_and_plate_without_default(self):
        item=dict(formula=dict(cabinet_material_part_details=[
            dict(part_name='前门板',sheet_thickness_mm=1.8,internal_quantity=1),
            dict(part_name='安装板',sheet_thickness_mm=2.2,material_code='SECC',internal_quantity=1),
            dict(part_name='后门板',sheet_thickness_mm=3,internal_quantity=0)]),
            attachments=[dict(item_name='安装板',quantity=1)])
        self.assertEqual(build(item),'门板1.8mm，配2.2mmSECC安装板1块。')

    def test_catalogue_fan_and_filter_details_are_kept_separately(self):
        item=dict(attachments=[dict(item_name='风机SG22060HA2/220V（国产）',quantity=2),
                               dict(item_name='过滤网FU9804（国产）',quantity=4)])
        self.assertEqual(build(item),'配SG22060HA2/220V（国产）风机2只，配FU9804（国产）滤网4只。')

    def test_business_exclusions_are_not_product_supply_exclusions(self):
        item=dict(quote_remark_source='不含税，不含运费；报价7个工作日有效；不含空调；按图开孔，交期15天')
        self.assertEqual(build(item),'按图开孔；不含空调。')


if __name__=='__main__':unittest.main(verbosity=2)
