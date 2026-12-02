from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPurchaseOrderSteps(TransactionCase):
    """Odoo's Approve and Set to Draft, called on their own (RPC), keep to the
    approvals and the states their buttons show in."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendor = cls.env['res.partner'].create({'name': 'Steps Vendor'})
        cls.product = cls.env['product.product'].create({'name': 'Steps Rice', 'detailed_type': 'consu'})

    def _rfq(self):
        return self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [(0, 0, {'product_id': self.product.id, 'product_qty': 2, 'price_unit': 10})]})

    def test_approve_needs_the_approvals(self):
        rfq = self._rfq()
        with self.assertRaises(UserError):
            rfq.button_approve()
        rfq.write({'cxo_approved': True, 'hod_approved': True})
        with self.assertRaises(UserError, msg='CFO approval still missing'):
            rfq.button_approve()
        self.assertEqual(rfq.state, 'draft')
        rfq.write({'cfo_approved': True})
        rfq.button_approve()
        self.assertIn(rfq.state, ('purchase', 'done'))

    def test_set_to_draft_only_when_cancelled(self):
        rfq = self._rfq()
        rfq.write({'cxo_approved': True, 'hod_approved': True, 'cfo_approved': True})
        rfq.button_approve()
        with self.assertRaises(UserError):
            rfq.button_draft()
        self.assertIn(rfq.state, ('purchase', 'done'))
        other = self._rfq()
        other.button_cancel()
        other.button_draft()
        self.assertEqual(other.state, 'draft')
