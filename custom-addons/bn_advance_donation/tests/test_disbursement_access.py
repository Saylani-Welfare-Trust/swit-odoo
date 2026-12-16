from odoo.tests import new_test_user, tagged, TransactionCase


@tagged('post_install', '-at_install')
class TestDisbursementAccess(TransactionCase):
    """Disbursement records: everyone reads them; Manager creates and edits,
    Administrator also deletes (program flows write them as the system)."""

    def _can(self, groups, model, operation):
        user = new_test_user(self.env, 'dis_%s_%s' % (len(groups), operation) + model.replace('.', '_')[:20],
                             groups=groups)
        return self.env[model].with_user(user).check_access_rights(operation, raise_exception=False)

    def _check(self, model, user_groups, manager, admin):
        for operation in ('write', 'create', 'unlink'):
            self.assertFalse(self._can(user_groups, model, operation), '%s %s by an internal user' % (model, operation))
        self.assertTrue(self._can(user_groups, model, 'read'))
        for operation in ('read', 'write', 'create'):
            self.assertTrue(self._can(manager, model, operation), '%s %s by a manager' % (model, operation))
        for operation in ('read', 'write', 'create', 'unlink'):
            self.assertTrue(self._can(admin, model, operation), '%s %s by an administrator' % (model, operation))

    def test_advance_donation_disbursement_lines(self):
        self._check('advance.donation.disbursement.line',
                    'base.group_user,bn_advance_donation.group_adv_don_menu',
                    'base.group_user,bn_advance_donation.group_adv_don_manager',
                    'base.group_user,bn_advance_donation.group_adv_don_admin')
        # the Manager row itself gives no delete; bn_soft_delete still lets a
        # creator delete lines while their document is in its first state
        row = self.env.ref('bn_advance_donation.access_advance_donation_disbursement_line_manager')
        self.assertFalse(row.perm_unlink)
