from odoo.tests import tagged

from .common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestReceiptDn(PosSessionCase):
    """The backend receipts (duplicate, WhatsApp) print what the POS receipt
    prints: the DN # with its counter, the order's own date, each line at its
    own price, amounts rounded alike."""

    def setUp(self):
        super().setUp()
        self.config.counter = 3
        self.env.user.tz = 'Asia/Karachi'
        self.other = self.env['product.product'].create({'name': 'DN Food General', 'available_in_pos': True, 'taxes_id': [(5,)]})
        # the same product twice, one price changed with the Price button
        self.order = self._order([(self.cash, 11000)], lines=[(self.other, 10000), (self.other, 1000)])

    def test_dn_number(self):
        # 31 Dec 20:00 UTC is already 1 Jan in Karachi: the year the number was given
        vals = {'date_order': '2025-12-31 20:00:00', 'pos_order_seq': '42'}
        if 'dn_number' in self.order._fields:  # the DN # stored when paid (bn_livestock_slaugther)
            vals['dn_number'] = False
        self.order.write(vals)
        self.assertEqual(self.order._dn_number(), '%s-C3-2026-42' % self.order._branch_code())
        self.assertEqual(self.order._dn_datetime(), '01-01-2026 01:00')

    def test_amounts_rounded_like_the_pos(self):
        Order = self.env['pos.order']
        self.assertEqual(Order._dn_amount(1999.5), '2,000')
        self.assertEqual(Order._dn_amount(1999.4), '1,999')
        self.assertEqual(Order._dn_amount(False), '0')

    def test_duplicate_receipt_lines(self):
        for report in ('bn_pos_order.pos_donation_receipt_template', 'bn_pos_order.pos_whatsapp_donation_receipt_template'):
            html = str(self.env['ir.actions.report']._render_qweb_html(report, self.order.ids)[0])
            self.assertIn('Rs 10,000', html, report)
            self.assertIn('Rs 1,000<', html, report)
            self.assertIn(self.order._dn_number(), html, report)
            self.assertIn('-C3-', html, report)
