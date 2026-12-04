from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestQurbaniAccess(TransactionCase):
    """Internal Users only read Qurbani records; Qurbani users change them;
    a Point of Sale user still hands a share over (Delivered) from the POS."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        mk = lambda login, groups: env['res.users'].create({
            'name': login, 'login': login, 'all_nodes': True,
            'groups_id': [(6, 0, [env.ref(g).id for g in groups])]})
        cls.plain = mk('qb_plain', ['base.group_user'])
        cls.cashier = mk('qb_cashier', ['base.group_user', 'point_of_sale.group_pos_user'])
        cls.qurbani_user = mk('qb_user', ['base.group_user', 'bn_qurbani.qurbani_user_group'])
        cls.share = env['qurbani.cow.distribution'].create({'qurbani_order_no': 'QO-T1'})

    def test_internal_user_reads_only(self):
        Order = self.env['qurbani.order'].with_user(self.plain)
        Order.search([])
        with self.assertRaises(AccessError):
            Order.create({})
        with self.assertRaises(AccessError):
            self.share.with_user(self.plain).write({'hissa_name': 'X'})
        with self.assertRaises(AccessError):
            self.share.with_user(self.plain).action_print_report()

    def test_qurbani_user_writes(self):
        self.share.with_user(self.qurbani_user).write({'hissa_name': 'Y'})
        self.assertEqual(self.share.hissa_name, 'Y')

    def test_pos_user_delivers(self):
        action = self.share.with_user(self.cashier).action_print_report()
        self.assertEqual(self.share.state, 'delivered')
        # the report itself, or Odoo's document-layout wizard first when the
        # company has no report layout yet (fresh test company)
        self.assertTrue(action.get('type') == 'ir.actions.report'
                        or action.get('res_model') == 'base.document.layout', action)
