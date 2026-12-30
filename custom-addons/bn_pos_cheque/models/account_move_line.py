from odoo import fields, models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    # the deposit slip of a cheque at closing: the cheque's Clear moves it to
    # the bank, Journal Transfer leaves it out
    pos_cheque_id = fields.Many2one('pos.cheque', string='Cheque', index='btree_not_null',
                                    copy=False, readonly=True)
