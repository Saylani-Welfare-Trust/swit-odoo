from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProgramFields(TransactionCase):
    """The POS Actions base module holds what every program shares, nothing of
    one program: each program's fields are in its own module."""

    def _base_fields(self, model):
        data = self.env['ir.model.data'].search([
            ('module', '=', 'bn_pos_custom_action'), ('model', '=', 'ir.model.fields')])
        fields = self.env['ir.model.fields'].browse(data.mapped('res_id'))
        return set(fields.filtered(lambda f: f.model == model).mapped('name'))

    def test_no_program_field_in_the_base_module(self):
        self.assertFalse(self._base_fields('res.company'), "each program defines its own product")
        order_fields = self._base_fields('pos.order')
        self.assertTrue({'source_document', 'receive_voucher', 'pos_order_seq'} <= order_fields, "shared by every program")
        self.assertFalse({'qurbani', 'pos_cheque_order_id'} & order_fields, "Qurbani's and Cheque's own")
        self.assertNotIn('sequence', self.env['pos.config']._fields, "the old browser counter is gone")

    def test_program_fields_in_their_modules(self):
        owners = {
            ('pos.order', 'qurbani'): 'bn_qurbani',
            ('pos.order', 'pos_cheque_order_id'): 'bn_pos_cheque',
            ('res.company', 'donation_home_service_product'): 'bn_donation_home_service',
            ('res.company', 'medical_equipment_security_depsoit_product'): 'bn_medical_equipment',
            ('res.company', 'welfare_product'): 'bn_welfare',
        }
        Module = self.env['ir.module.module']
        for (model, name), module in owners.items():
            if not Module.search_count([('name', '=', module), ('state', '=', 'installed')]):
                continue
            field = self.env['ir.model.fields']._get(model, name)
            self.assertEqual(field.modules, module, "%s.%s" % (model, name))
