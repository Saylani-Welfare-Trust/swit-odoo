from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class PosPaymentMethod(models.Model):
    _inherit = 'pos.payment.method'

    is_advance_donation = fields.Boolean(
        'Advance Donation',
        help='Pays POS orders from an approved Open Contract of the customer (the donor). No journal: '
             'the session closing debits its Intermediary Account, the Advance Donation liability.')

    @api.constrains('is_advance_donation', 'journal_id', 'receivable_account_id', 'split_transactions')
    def _check_advance_donation_method(self):
        for method in self.filtered('is_advance_donation'):
            if method.journal_id:
                raise ValidationError(_('%s pays from Open Contracts: it has no journal.') % method.name)
            if not method.receivable_account_id:
                raise ValidationError(_('Set the Advance Donation liability account as the Intermediary Account '
                                        'of %s.') % method.name)
            if method.split_transactions:
                raise ValidationError(_('%s cannot identify the customer (split transactions): the contract '
                                        'already belongs to the donor.') % method.name)
