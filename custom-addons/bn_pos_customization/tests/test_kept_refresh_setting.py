from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestKeptRefreshSetting(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls.env['pos.config'].create({'name': 'Refresh Test Shop'})

    def test_default_is_five_minutes(self):
        self.assertEqual(self.config.bn_kept_refresh_minutes, 5)

    def test_setting_writes_the_shop(self):
        settings = self.env['res.config.settings'].create({'pos_config_id': self.config.id})
        self.assertEqual(settings.pos_bn_kept_refresh_minutes, 5)
        settings.pos_bn_kept_refresh_minutes = 2
        settings.execute()
        self.assertEqual(self.config.bn_kept_refresh_minutes, 2)

    def test_out_of_range_refused(self):
        for minutes in (0, -3, 1441):
            with self.assertRaises(ValidationError):
                self.config.bn_kept_refresh_minutes = minutes
                self.config.flush_recordset()
        self.config.bn_kept_refresh_minutes = 1440
        self.config.flush_recordset()

    def test_value_reaches_the_pos(self):
        """The POS reads the shop with all its fields: the setting is in its data."""
        self.config.bn_kept_refresh_minutes = 7
        self.config.open_ui()
        session = self.config.current_session_id
        params = session._loader_params_pos_config()
        data = session._get_pos_ui_pos_config(params)
        self.assertEqual(data['bn_kept_refresh_minutes'], 7)
