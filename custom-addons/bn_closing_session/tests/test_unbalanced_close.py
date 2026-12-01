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
