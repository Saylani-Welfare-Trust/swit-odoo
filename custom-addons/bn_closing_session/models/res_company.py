from odoo import models, fields


class ResCompany(models.Model):
    _inherit = 'res.company'


    account_default_pos_restricted_receivable_account_id = fields.Many2one(
        'account.account',
        string='Restricted Receivable Account',
        help="Account for restricted receivable amounts"
    )

    account_default_pos_unrestricted_receivable_account_id = fields.Many2one(
        'account.account',
        string='Unrestricted Receivable Account',
        help="Account for unrestricted receivable amounts"
    )
    
    account_default_pos_neutrnal_receivable_account_id = fields.Many2one(
        'account.account',
        string='Neutral Receivable Account',
        help="Account for neutral receivable amounts"
    )

    restricted_category = fields.Char('Restricted Category')
    unrestricted_category = fields.Char('Unrestricted Category')

    pos_closing_difference_account_id = fields.Many2one(
        'account.account', string='POS Closing Difference Account', check_company=True,
        help="A POS session whose journal entry does not balance is closed with the "
             "difference on this account (the entry line and the session say why). "
             "Empty: the session is not closed and the cashier is told why.")
