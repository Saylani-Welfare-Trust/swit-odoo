from odoo import models


# Sadqa e Jariya is paid through the bank, not at the POS. The lines keep the
# POS fields (order, session, cashier, branch) of the lines paid there before.
class SadqaJariyaLinePosLink(models.Model):
    _name = 'sadqa.jariya.line'
    _inherit = ['pos.link.mixin', 'sadqa.jariya.line']


class SadqaJariyaRecurringLinePosLink(models.Model):
    _name = 'sadqa.jariya.recurring.line'
    _inherit = ['pos.link.mixin', 'sadqa.jariya.recurring.line']
