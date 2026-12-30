from odoo import api, models, fields


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'


    bank_journal_id = fields.Many2one('account.journal', string='Bank')
    # a deposit slip of a session's closing (cash or bank): Journal Transfer
    # moves it from this item's account to its bank
    pos_deposit_session_id = fields.Many2one('pos.session', string='Deposit Slip of Session',
                                             index='btree_not_null', copy=False, readonly=True)

    def reconcile(self):
        # A POS session's closing entry stays in draft until Accounts post it;
        # the matches the closing would make are recorded (in the list given in
        # the context) and made when the entry is posted (account.move._post).
        pending = self.env.context.get('bn_defer_reconcile')
        if isinstance(pending, list):
            if len(self) > 1:
                pending.append(sorted(self.ids))
            return {}
        return super().reconcile()
