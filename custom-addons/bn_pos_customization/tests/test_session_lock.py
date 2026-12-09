from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSessionLock(TransactionCase):
    """A shop's open session belongs to the user who opened it: nobody else
    (whatever Branch / Site) can open or continue it until it is closed."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        base = [env.ref('base.group_user').id, env.ref('point_of_sale.group_pos_user').id]
        own_shop = env.ref('bn_pos_customization.pos_customization_user_group')
        Users = env['res.users'].with_context(no_reset_password=True)
        cls.first = Users.create({'name': 'SL First', 'login': 'sl_first', 'all_nodes': True,
                                  'groups_id': [(6, 0, base + own_shop.ids)]})
        cls.second = Users.create({'name': 'SL Second', 'login': 'sl_second', 'all_nodes': True,
                                   'groups_id': [(6, 0, base + own_shop.ids)]})
        journal = env['account.journal'].create({'name': 'SL Cash', 'code': 'SLC', 'type': 'cash'})
        method = env['pos.payment.method'].create({'name': 'SL Cash', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({
            'name': 'SL Shop', 'payment_method_ids': [(6, 0, method.ids)],
            'user_ids': [(6, 0, (cls.first | cls.second).ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': cls.first.id})

    def test_other_user_cannot_open_the_shop(self):
        with self.assertRaisesRegex(UserError, 'SL Shop is open by SL First'):
            self.config.with_user(self.second).open_ui()

    def test_other_user_cannot_enter_by_url_or_load_it(self):
        session = self.session.with_user(self.second).sudo()  # the /pos/ui route reads it with sudo
        with self.assertRaisesRegex(UserError, 'Only SL First can continue'):
            session.login()
        with self.assertRaises(UserError):
            session.load_pos_data()
        self.assertEqual(self.session.login_number, 0, "the refused user did not log into the session")

    def test_opener_continues_selling(self):
        session = self.session.with_user(self.first)
        self.assertEqual(session.login(), 1)
        self.config.with_user(self.first)._check_session_not_opened_by_another_user()

    def test_free_again_once_closed(self):
        self.session.state = 'closed'
        self.config.with_user(self.second)._check_session_not_opened_by_another_user()
        self.assertFalse(self.config.with_user(self.second)._open_session_of_another_user())
