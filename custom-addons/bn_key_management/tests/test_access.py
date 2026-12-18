from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestKeyAccess(TransactionCase):
    """The Keys form lists its issuances: every Donation Box role that opens
    Keys reads them (the screen crashed for User and Audit)."""

    def _reads(self, group, model):
        login = 'key_%s' % group.split('.')[1][:30]
        user = self.env['res.users'].search([('login', '=', login)]) \
            or new_test_user(self.env, login, groups='base.group_user,%s' % group)
        return self.env[model].with_user(user).check_access_rights('read', raise_exception=False)

    def test_donation_box_roles_read_keys_and_issuances(self):
        for group in ('bn_donation_box.donation_box_user_group', 'bn_donation_box.donation_box_audit_group',
                      'bn_donation_box.donation_box_manager_group', 'bn_donation_box.donation_box_admin_group'):
            self.assertTrue(self._reads(group, 'key'), group)
            self.assertTrue(self._reads(group, 'key.issuance'), group)

    def test_user_and_audit_only_read_issuances(self):
        for group in ('bn_donation_box.donation_box_user_group', 'bn_donation_box.donation_box_audit_group'):
            user = new_test_user(self.env, 'key_w_%s' % group.split('.')[1][:28], groups='base.group_user,%s' % group)
            Issuance = self.env['key.issuance'].with_user(user)
            self.assertFalse(Issuance.check_access_rights('unlink', raise_exception=False), group)
