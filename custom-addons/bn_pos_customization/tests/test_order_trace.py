import json
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOrderTrace(TransactionCase):
    """Every order the POS validates is tracked from the till to the database:
    reached the server, saved (with its DN), failed (with its error and a copy
    to send again), printed offline (told by the device) or deleted."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        journal = env['account.journal'].create({'name': 'TRC Cash', 'code': 'TRCC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'TRC Cash', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'TRC Counter', 'payment_method_ids': [(6, 0, cls.cash.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.donation = env['product.product'].create({'name': 'TRC Donation', 'detailed_type': 'service',
                                                      'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.Trace = env['bn.pos.order.trace']

    def setUp(self):
        super().setUp()
        # the tracking writes in its own transaction: here, on the test's
        self.registry.enter_test_mode(self.cr)
        self.addCleanup(self.registry.leave_test_mode)

    def _ui(self, n, amount=500):
        date = '2026-12-09 11:00:00'
        line = {'product_id': self.donation.id, 'qty': 1, 'price_unit': amount, 'price_subtotal': amount,
                'price_subtotal_incl': amount, 'discount': 0, 'tax_ids': [[6, 0, []]]}
        data = {'name': 'Order 99301-001-%04d' % n, 'uid': '99301-001-%04d' % n, 'sequence_number': n,
                'amount_paid': amount, 'amount_total': amount, 'amount_tax': 0, 'amount_return': 0,
                'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
                'partner_id': False, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
                'fiscal_position_id': False, 'lines': [[0, 0, line]],
                'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash.id, 'amount': amount}]]}
        return {'id': '99301-001-%04d' % n, 'to_invoice': False, 'data': data}

    def _trace(self, n):
        return self.Trace.search([('uid', '=', '99301-001-%04d' % n)])

    def _commit(self):
        """What happens once the order's transaction is committed."""
        self.env.flush_all()
        self.cr.postcommit.run()
        self.env.invalidate_all()

    def test_saved_order_is_traced_with_its_dn(self):
        result = self.env['pos.order'].create_from_ui([self._ui(1)])
        trace = self._trace(1)
        self.assertEqual(trace.state, 'received', "known as soon as it reaches the server")
        self.assertEqual(trace.attempts, 1)
        self.assertEqual(trace.config_id, self.config)
        self.assertEqual(trace.amount_total, 500)
        self._commit()
        order = self.env['pos.order'].browse(result[0]['id'])
        self.assertEqual(trace.state, 'saved')
        self.assertEqual(trace.order_id, order)
        self.assertTrue(trace.pos_order_seq)
        self.assertEqual(trace.pos_order_seq, order._dn_number())
        self.assertTrue(trace.pos_order_seq.endswith('-' + order.pos_order_seq))
        self.assertEqual(trace.event_ids.mapped('stage'), ['saved', 'received'])

    def test_failed_order_keeps_its_error_and_can_be_sent_again(self):
        Order = type(self.env['pos.order'])
        # (not assertRaises: it rolls back what was done inside it, here the
        # trace that its own transaction keeps in real use)
        refused = False
        with patch.object(Order, '_process_order', side_effect=UserError('TRC refused')):
            try:
                self.env['pos.order'].create_from_ui([self._ui(2)])
            except UserError:
                refused = True
        self.assertTrue(refused)
        trace = self._trace(2)
        self.assertEqual(trace.state, 'failed')
        self.assertIn('TRC refused', trace.last_error)
        self.assertEqual(json.loads(trace.payload)['data']['name'], 'Order 99301-001-0002')
        self.assertTrue(trace.is_stuck is False, "not yet: just failed")
        self.assertIn(trace, self.Trace.search([('state', 'in', ('on_device', 'received', 'failed'))]))
        # a manager sends it again: the order is saved
        trace.action_resend()
        self.assertEqual(trace.state, 'saved')
        self.assertTrue(trace.order_id.pos_order_seq)
        self.assertEqual(self.env['pos.order'].search_count([('pos_reference', '=', 'Order 99301-001-0002')]), 1)
        # sending it again does not make a second order
        trace.action_resend()
        self.assertEqual(self.env['pos.order'].search_count([('pos_reference', '=', 'Order 99301-001-0002')]), 1)

    def test_receipt_printed_offline_is_known_before_the_order_arrives(self):
        ui = self._ui(3)
        self.Trace.log_client_events([{'stage': 'offline', 'order': ui, 'message': 'server not reached'}])
        trace = self._trace(3)
        self.assertEqual(trace.state, 'on_device')
        self.assertTrue(trace.printed_offline)
        self.assertEqual(trace.pos_reference, 'Order 99301-001-0003')
        # reported every minute while waiting: noted once
        self.Trace.log_client_events([{'stage': 'waiting', 'order': ui}])
        self.Trace.log_client_events([{'stage': 'waiting', 'order': ui}])
        self.assertEqual(trace.event_ids.mapped('stage').count('waiting'), 1)
        # the device sends it later: saved, still marked as printed offline
        self.env['pos.order'].create_from_ui([ui])
        self._commit()
        self.assertEqual(trace.state, 'saved')
        self.assertTrue(trace.printed_offline)
        # the device reports it once more before it forgets it: stays saved
        self.Trace.log_client_events([{'stage': 'waiting', 'order': ui}])
        self.assertEqual(trace.state, 'saved')

    def test_order_saved_while_the_pos_timed_out_is_found(self):
        ui = self._ui(4)
        self.Trace.log_client_events([{'stage': 'offline', 'order': ui}])
        # the server saved it but the POS never got the answer (no postcommit here)
        self.env['pos.order'].create_from_ui([ui])
        trace = self._trace(4)
        trace.state = 'on_device'
        self.Trace._cron_check_traces()
        self.assertEqual(trace.state, 'saved')
        self.assertTrue(trace.order_id)

    def test_deleted_order_keeps_who_and_when(self):
        result = self.env['pos.order'].create_from_ui([self._ui(5)])
        self._commit()
        order = self.env['pos.order'].browse(result[0]['id'])
        trace = self._trace(5)
        order.write({'state': 'cancel'})
        order.payment_ids.unlink()
        order.unlink()
        self.assertEqual(trace.state, 'deleted')
        self.assertEqual(trace.deleted_by, self.env.user)
        self.assertTrue(trace.deleted_on)
        self.assertFalse(trace.order_id)
        self.assertTrue(trace.pos_order_seq, "the DN it had is kept")

    def test_order_made_in_the_backend_gets_a_trace_on_delete(self):
        order = self.env['pos.order'].create({
            'session_id': self.session.id, 'pos_reference': 'Order 99301-001-0099',
            'amount_tax': 0, 'amount_total': 0, 'amount_paid': 0, 'amount_return': 0})
        order.unlink()
        trace = self.Trace.search([('pos_reference', '=', 'Order 99301-001-0099')])
        self.assertEqual(trace.state, 'deleted')
        self.assertIn('deleted_order', json.loads(trace.payload))

    def test_tracking_never_breaks_a_sale(self):
        with patch.object(type(self.Trace), '_track', side_effect=Exception('tracking down')):
            result = self.env['pos.order'].create_from_ui([self._ui(6)])
        self.assertTrue(result)

    def test_only_pos_users_report_and_only_managers_resend(self):
        user = self.env['res.users'].create({'name': 'TRC Clerk', 'login': 'trc_clerk',
                                             'groups_id': [(6, 0, [self.env.ref('base.group_user').id])]})
        self.assertFalse(self.Trace.with_user(user).log_client_events(
            [{'stage': 'offline', 'order': self._ui(7)}]))
        self.assertFalse(self._trace(7))
        self.Trace.log_client_events([{'stage': 'offline', 'order': self._ui(7)}])
        cashier = self.env['res.users'].create({
            'name': 'TRC Cashier', 'login': 'trc_cashier',
            'groups_id': [(6, 0, [self.env.ref('point_of_sale.group_pos_user').id])]})
        with self.assertRaises(UserError):
            self._trace(7).with_user(cashier).action_resend()
