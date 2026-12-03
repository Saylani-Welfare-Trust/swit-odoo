from lxml import etree

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProductPickers(TransactionCase):
    """Each program's product pickers offer only that program's products."""

    def _product(self, name, **flags):
        return self.env['product.template'].create(dict(name=name, **flags)).product_variant_id

    def _arch(self, model):
        return etree.fromstring(self.env[model].get_view(view_type='form')['arch'])

    def test_welfare_line_products_are_welfare(self):
        Line = self.env['welfare.line']
        field = Line._fields['product_domain']
        self.assertFalse(field.store, 'computed live: a saved filter kept the old rule on older lines')
        self.assertIn("is_welfare", Line.new({}).product_domain)
        welfare = self._product('Welfare Ration', is_welfare=True)
        other = self._product('Office Chair')
        offered = self.env['product.product'].search(eval(Line.new({}).product_domain))
        self.assertIn(welfare, offered)
        self.assertNotIn(other, offered)
        # the form's line list uses that filter
        node = self._arch('welfare').xpath("//field[@name='welfare_line_ids']//field[@name='product_id']")[0]
        self.assertEqual(node.get('domain'), 'product_domain')
        # and the server refuses another product
        with self.assertRaises(ValidationError):
            Line.create({'product_id': other.id})

    def test_recurring_lines_offer_program_products(self):
        welfare = self._product('Welfare Ration R', is_welfare=True)
        hod = self._product('HOD Item R', is_hod=True)
        other = self._product('Office Chair R')
        domain = self.env['welfare.recurring.line']._fields['product_id'].domain
        offered = self.env['product.product'].search(eval(domain))
        self.assertIn(welfare, offered)
        self.assertIn(hod, offered)
        self.assertNotIn(other, offered)
        if 'sadqa.jariya.recurring.line' in self.env:
            self.assertIn('is_sadqa_jariya', self.env['sadqa.jariya.recurring.line']._fields['product_id'].domain)
            self.assertFalse(self.env['sadqa.jariya.line']._fields['product_domain'].store)

    def test_medical_equipment_line_product_follows_master_product(self):
        if 'medical.equipment' not in self.env:
            self.skipTest('Medical Equipment not installed')
        lines = self._arch('medical.equipment').xpath("//field[@name='medical_equipment_line_ids']//tree")[0]
        self.assertEqual(lines.xpath("field[@name='product_id']")[0].get('readonly'), '1',
                         'set through its Master Product (Is Medical Equipment); editing it would change the Master Product')
        category = lines.xpath("field[@name='medical_equipment_category_id']")[0]
        self.assertEqual(category.get('required'), '1')
        self.assertFalse(category.get('optional'))

    def test_livestock_cutting_offers_livestock(self):
        if 'livestock.cutting' not in self.env:
            self.skipTest('Livestock not installed')
        for model in ('livestock.cutting', 'livestock.cutting.material'):
            node = self._arch(model).xpath("//sheet//field[@name='product_id']")[0]
            self.assertIn('is_livestock', node.get('domain') or '', model)
