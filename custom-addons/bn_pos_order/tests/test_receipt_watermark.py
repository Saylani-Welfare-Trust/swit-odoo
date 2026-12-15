import re

from odoo.tests import TransactionCase, tagged

# Every receipt with a watermark (installed modules only). The PDF engine
# (wkhtmltopdf) applies only -webkit-transform: with transform alone, the
# watermark started at the middle of the page and ran off to the right.
RECEIPTS = [
    'bn_pos_order.pos_donation_receipt_template',
    'bn_pos_order.pos_whatsapp_donation_receipt_template',
    'bn_advance_donation.report_advance_donation_receipt',
    'bn_direct_deposit.direct_deposit_receipt_template_provisional',
    'bn_direct_deposit.direct_deposit_receipt_template_duplicate',
    'bn_direct_deposit.direct_deposit_receipt_template_dn',
    'bn_donation_home_service.donation_home_service_receipt_template',
    'bn_donation_in_kind.donation_in_kind_receipt_page',
    'bn_import_donation.donation_form',
    'bn_import_donation.api_donation_form',
    'bn_key_management.donation_box_receipt_template',
]


@tagged('post_install', '-at_install')
class TestReceiptWatermark(TransactionCase):

    def test_watermark_centred_for_the_pdf_engine(self):
        checked = 0
        for key in RECEIPTS:
            view = self.env['ir.ui.view'].search([('key', '=', key)], limit=1)
            if not view:
                continue
            arch = view.arch_db
            rule = re.search(r'\.watermark\s*\{(.*?)\}', arch, re.S)
            self.assertTrue(rule, key)
            css = rule.group(1)
            for line in ('left: 50%', '-webkit-transform: translate(-50%, -50%)', 'transform: translate(-50%, -50%)'):
                self.assertIn(line, css, '%s: %s' % (key, line))
            self.assertRegex(css, r'top:\s*\d+mm', key)
            checked += 1
        self.assertTrue(checked, 'no receipt checked')
