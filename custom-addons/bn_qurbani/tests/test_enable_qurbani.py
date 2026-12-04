from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEnableQurbani(TransactionCase):
    """POS Settings > Qurbani > Enable Qurbani is saved and read back
    (it was a field without storage: never saved, so never on)."""

    def test_setting_is_saved(self):
        params = self.env['ir.config_parameter'].sudo()
        self.env['res.config.settings'].create({'enable_qurbani': True}).execute()
        self.assertTrue(params.get_param('enable_qurbani'))
        self.assertTrue(self.env['res.config.settings'].create({}).enable_qurbani, 'shown as saved')
        self.env['res.config.settings'].create({'enable_qurbani': False}).execute()
        self.assertFalse(params.get_param('enable_qurbani'))
