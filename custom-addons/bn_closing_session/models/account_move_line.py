from odoo import api, models, fields


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'


    bank_journal_id = fields.Many2one('account.journal', string='Bank')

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
