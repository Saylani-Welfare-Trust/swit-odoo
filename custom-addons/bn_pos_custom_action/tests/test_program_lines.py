from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestProgramLines(TransactionCase):
    """A program request is settled by a POS order only when the order
    carries the request's lines (tagged with the program's key on the POS)
    for the amount the request expects; otherwise nothing is changed and the
    order and the request say why."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        method = env['pos.payment.method'].create({'name': 'PL Cash'})
        config = env['pos.config'].create({'name': 'PL Counter', 'payment_method_ids': [(6, 0, method.ids)]})
        cls.session = env['pos.session'].create({'config_id': config.id, 'user_id': env.uid})
        cls.program = env['product.product'].create({
            'name': 'PL Program Product', 'detailed_type': 'service', 'taxes_id': [(5, 0, 0)]})
        cls.other = env['product.product'].create({
            'name': 'PL General Donation', 'detailed_type': 'service', 'taxes_id': [(5, 0, 0)]})
        # any record with a chatter stands for the program request
        cls.request = env['res.partner'].create({'name': 'PL Request'})

    def _order(self, *lines):
        """A paid order of ``lines`` = (product, amount, program key)."""
        type(self).n = getattr(type(self), 'n', 0) + 1
        return self.env['pos.order'].create({
            'name': 'PL Order %d' % self.n, 'session_id': self.session.id, 'amount_total': sum(line[1] for line in lines), 'amount_tax': 0,
            'amount_paid': sum(line[1] for line in lines), 'amount_return': 0, 'state': 'paid',
            'lines': [(0, 0, {'product_id': product.id, 'qty': 1, 'price_unit': amount, 'price_subtotal': amount,
                              'price_subtotal_incl': amount, 'bn_program': key or False})
                      for product, amount, key in lines]})

    def _notes(self):
        self.request.invalidate_recordset(['message_ids'])
        return ' '.join(str(body) for body in self.request.message_ids.mapped('body'))

    def test_exact_amount_is_applied(self):
        order = self._order((self.program, 500, 'prog'), (self.other, 100, False))
        self.assertTrue(order._bn_program_check(self.request, 'prog', 500))
        self.assertFalse(order.bn_program_issue)

    def test_any_amount_when_not_fixed(self):
        order = self._order((self.program, 123, 'prog'))
        self.assertTrue(order._bn_program_check(self.request, 'prog'))

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_set_aside_request_is_not_touched(self):
        """The cashier deleted the request's lines and served someone else
        on the same order: the request is not settled by it."""
        order = self._order((self.other, 700, False))
        self.assertFalse(order._bn_program_check(self.request, 'prog', 500, self.program, 'Security Deposit'))
        self.assertIn('no Security Deposit line', order.bn_program_issue)
        self.assertIn(self.request.display_name, order.bn_program_issue)
        self.assertIn('was not applied', self._notes())

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_short_and_over_amounts_are_refused(self):
        for amount in (400, 600):
            with self.subTest(amount=amount):
                order = self._order((self.program, amount, 'prog'))
                self.assertFalse(order._bn_program_check(self.request, 'prog', 500))
                self.assertIn('the record expects', order.bn_program_issue)

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_zero_is_refused(self):
        order = self._order((self.program, 0, 'prog'), (self.other, 100, False))
        self.assertFalse(order._bn_program_check(self.request, 'prog'))
        self.assertIn('for 0', order.bn_program_issue)

    def test_untagged_order_uses_the_products(self):
        """An order from a POS screen loaded before lines were tagged: its
        lines of the program's products."""
        order = self._order((self.program, 500, False), (self.other, 100, False))
        self.assertEqual(order._bn_program_lines('prog', self.program).product_id, self.program)
        self.assertTrue(order._bn_program_check(self.request, 'prog', 500, self.program))

    def test_tagged_order_ignores_untagged_lines(self):
        """A tagged order: only the program's own lines count, even of the same product."""
        order = self._order((self.program, 500, 'other_prog'), (self.program, 100, False))
        self.assertFalse(order._bn_program_lines('prog', self.program))

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_issue_noted_once(self):
        order = self._order((self.other, 700, False))
        order._bn_program_check(self.request, 'prog', 500)
        order._bn_program_check(self.request, 'prog', 500)
        self.assertEqual(order.bn_program_issue.count(self.request.display_name), 1)

    def test_audit_action(self):
        action = self.env['pos.order'].action_bn_program_audit()
        self.assertEqual(action['res_model'], 'pos.order')
