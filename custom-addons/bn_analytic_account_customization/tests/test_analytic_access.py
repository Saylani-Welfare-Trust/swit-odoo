from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged, TransactionCase

from odoo.addons.bn_analytic_account_customization.models.analytic_access import ANALYTIC_MODELS

M = 'bn_analytic_account_customization.'


@tagged('post_install', '-at_install')
class TestAnalyticAccess(TransactionCase):
    """Odoo's own groups only read the analytic set-up; the Analytical Account
    Enhancement groups change it: Administrator all, Manager create and edit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        base = 'base.group_user,analytic.group_analytic_accounting'
        cls.accountant = new_test_user(cls.env, 'aa_accountant', groups=base + ',account.group_account_manager')
        cls.manager = new_test_user(cls.env, 'aa_manager', groups=base + ',' + M + 'analytic_account_customization_manager_group')
        cls.admin = new_test_user(cls.env, 'aa_admin', groups=base + ',' + M + 'analytic_account_customization_admin_group')
        cls.audit = new_test_user(cls.env, 'aa_audit', groups=base + ',' + M + 'analytic_account_customization_audit_group')
        cls.plan = cls.env['account.analytic.plan'].create({'name': 'AA Plan'})

    def _can(self, user, model, operation):
        return self.env[model].with_user(user).check_access_rights(operation, raise_exception=False)

    def test_odoo_groups_only_read(self):
        for model in ANALYTIC_MODELS:
            self.assertTrue(self._can(self.accountant, model, 'read'), model)
            for operation in ('write', 'create', 'unlink'):
                self.assertFalse(self._can(self.accountant, model, operation), '%s %s' % (model, operation))
        with self.assertRaises(AccessError):
            self.env['account.analytic.account'].with_user(self.accountant).create(
                {'name': 'Not mine to add', 'plan_id': self.plan.id})

    def test_custom_groups(self):
        for model in ANALYTIC_MODELS:
            for operation in ('read', 'write', 'create', 'unlink'):
                self.assertTrue(self._can(self.admin, model, operation), 'admin %s %s' % (model, operation))
            for operation in ('read', 'write', 'create'):
                self.assertTrue(self._can(self.manager, model, operation), 'manager %s %s' % (model, operation))
            self.assertFalse(self._can(self.manager, model, 'unlink'), 'manager deletes nothing: %s' % model)
            self.assertTrue(self._can(self.audit, model, 'read'))
            self.assertFalse(self._can(self.audit, model, 'write'))
        account = self.env['account.analytic.account'].with_user(self.manager).create(
            {'name': 'Branch by manager', 'plan_id': self.plan.id})
        account.with_user(self.manager).name = 'Branch renamed'
        account.with_user(self.admin).unlink()

    def test_lock_runs_again_after_odoo_resets(self):
        """An upgrade of Odoo's own module gives the rights back: the lock takes them away again."""
        standard = self.env.ref('analytic.access_account_analytic_account')
        standard.perm_write = True
        self.env['ir.model.access']._bn_lock_standard_analytic_access()
        self.assertFalse(standard.perm_write)
        self.assertTrue(standard.perm_read)
        own = self.env.ref(M + 'access_analytic_account_bn_admin')
        self.assertTrue(own.perm_unlink, 'its own rights are kept')

    def test_settings_administrators_granted(self):
        settings_admin = new_test_user(self.env, 'aa_settings', groups='base.group_user,base.group_system')
        users = self.env['ir.model.access']._bn_grant_analytic_administrators()
        self.assertIn(settings_admin, users)
        self.assertIn(self.env.ref(M + 'analytic_account_customization_admin_group'), settings_admin.groups_id)
