from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestShariahAccess(TransactionCase):
    """The Shariah ledger (balances, transfers, daily balances, sync log) is
    read by everyone but changed only by Shariah Law roles."""

    def test_internal_user_reads_only(self):
        user = self.env['res.users'].create({
            'name': 'Sh Plain', 'login': 'sh_plain', 'all_nodes': True,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])]})
        for model in ('shariah.law', 'shariah.transfer', 'shariah.daily.balance', 'shariah.law.sync.log'):
            Model = self.env[model].with_user(user)
            self.assertTrue(Model.check_access_rights('read', raise_exception=False), model)
            for mode in ('write', 'create', 'unlink'):
                self.assertFalse(Model.check_access_rights(mode, raise_exception=False), f'{model} {mode}')

    def test_shariah_user_writes(self):
        user = self.env['res.users'].create({
            'name': 'Sh User', 'login': 'sh_user', 'all_nodes': True,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('bn_shariah_law.shariah_law_user_group').id])]})
        for model in ('shariah.law', 'shariah.transfer', 'shariah.daily.balance'):
            self.assertTrue(self.env[model].with_user(user).check_access_rights('create', raise_exception=False), model)
