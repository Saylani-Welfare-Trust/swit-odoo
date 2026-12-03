from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestUnbalancedClose(PosSessionCase):
    """Closing popup: an entry that does not balance is not posted, and the
    cashier is told why (not an empty "Error")."""

    def test_message_when_the_entry_does_not_balance(self):
        company = self.session.company_id
        company.account_default_pos_neutrnal_receivable_account_id = self.env['account.account'].create({
            'name': 'UBC Non Donation', 'code': 'UBCND', 'account_type': 'asset_current'})
        deposit = self.env['account.journal'].create({'name': 'UBC Deposit', 'code': 'UBCD', 'type': 'bank'})
        order = self._order([(self.bank, 1000)])
        # a payment that no longer matches its order (changed after payment)
        order.payment_ids.sudo().write({'amount': 900})
        lines = {str(self.bank.id): {'neutral': [{'amount': 900, 'ref': 'S-1', 'bank': str(deposit.id)}]}}
        # the closing undoes its work with a rollback: here, back to a savepoint
        savepoint = self.env.cr.savepoint(flush=True)
        with patch.object(type(self.env.cr), 'rollback', lambda cr: savepoint.rollback()):
            result = self.session.close_session_from_ui([], lines, None)
        savepoint.close(rollback=False)
        self.env.invalidate_all()
        self.assertFalse(result['successful'])
        self.assertFalse(result['redirect'])
        self.assertEqual(result['title'], 'The closing entry does not balance')
        message = result['message']
        self.assertIn('session is still open', message)
        self.assertIn('Difference', message)
        self.assertIn('Orders whose payments differ from their total', message)
        self.assertIn(order.pos_reference or order.name, message)
        self.assertIn('Entry lines', message)
        self.assertNotEqual(self.session.state, 'closed')

    def test_difference_posted_on_the_difference_account(self):
        """With a POS Closing Difference Account, the session is closed and the
        difference goes there, with the reason on the line and the session."""
        company = self.session.company_id
        company.account_default_pos_neutrnal_receivable_account_id = self.env['account.account'].create({
            'name': 'UBC Non Donation 2', 'code': 'UBCND2', 'account_type': 'asset_current'})
        difference_account = self.env['account.account'].create({
            'name': 'UBC Closing Difference', 'code': 'UBCDIF', 'account_type': 'expense'})
        company.pos_closing_difference_account_id = difference_account
        deposit = self.env['account.journal'].create({'name': 'UBC Deposit 2', 'code': 'UBD2', 'type': 'bank'})
        order = self._order([(self.bank, 1000)])
        order.payment_ids.sudo().write({'amount': 900})
        lines = {str(self.bank.id): {'neutral': [{'amount': 900, 'ref': 'S-2', 'bank': str(deposit.id)}]}}
        savepoint = self.env.cr.savepoint(flush=True)
        with patch.object(type(self.env.cr), 'rollback', lambda cr: savepoint.rollback()):
            result = self.session.close_session_from_ui([], lines, None)
        savepoint.close(rollback=False)
        self.env.invalidate_all()
        self.assertEqual(result, {'successful': True})
        self.assertEqual(self.session.state, 'closed')
        move = self.session.move_id
        self.assertEqual(move.state, 'draft', 'left for Accounts to check and post')
        move.action_post()
        self.assertEqual(move.state, 'posted')
        line = move.line_ids.filtered(lambda l: l.account_id == difference_account)
        self.assertEqual((line.debit, line.credit), (100, 0), "the 100 of sales without payment")
        self.assertIn('Closing difference of %s' % self.session.name, line.name)
        self.assertIn('Orders whose payments differ from their total', ''.join(self.session.message_ids.mapped('body')),
                      "the details are on the session")
