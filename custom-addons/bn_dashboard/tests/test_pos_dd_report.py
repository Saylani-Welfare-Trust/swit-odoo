from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPosDdReportCustomerNote(TransactionCase):
    """POS & Direct Deposits reporting shows the customer note of each line."""

    def test_direct_deposit_line_note(self):
        donor = self.env['res.partner'].create({'name': 'Report Note Donor'})
        product = self.env['product.product'].create({'name': 'Report Note Gift', 'detailed_type': 'service'})
        deposit = self.env['direct.deposit'].create({
            'donor_id': donor.id, 'transaction_ref': 'TRX-REPORT-NOTE',
            'direct_deposit_line_ids': [
                (0, 0, {'product_id': product.id, 'quantity': 1, 'amount': 100, 'remarks': ' For Ahmed '}),
                (0, 0, {'product_id': product.id, 'quantity': 1, 'amount': 100, 'remarks': ''}),
            ]})
        self.env.flush_all()
        rows = self.env['pos.dd.report'].search(
            [('source_model', '=', 'direct.deposit'), ('source_id', '=', deposit.id)], order='id')
        self.assertEqual(rows.mapped('customer_note'), ['For Ahmed', False])
        self.assertEqual(self.env['pos.dd.report'].search(
            [('customer_note', 'ilike', 'ahmed'), ('source_id', '=', deposit.id)]), rows[0])
