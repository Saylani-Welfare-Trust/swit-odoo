from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestDashboardAccess(TransactionCase):
    """The Donation Box dashboard opens Key Bunches: their keys (and the keys'
    issuances) are read, never changed."""

    def test_donation_box_dashboard_reads_keys(self):
        user = new_test_user(self.env, 'dash_keys', groups='base.group_user,bn_dashboard.group_donation_box_dashboard_user')
        for model in ('key.bunch', 'key', 'key.issuance'):
            Model = self.env[model].with_user(user)
            self.assertTrue(Model.check_access_rights('read', raise_exception=False), model)
        for model in ('key', 'key.issuance'):
            Model = self.env[model].with_user(user)
            for operation in ('write', 'create', 'unlink'):
                self.assertFalse(Model.check_access_rights(operation, raise_exception=False), '%s %s' % (model, operation))
