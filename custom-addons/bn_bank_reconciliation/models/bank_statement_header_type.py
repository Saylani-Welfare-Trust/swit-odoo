from odoo import api, fields, models


class BankStatementHeaderType(models.Model):
    _name = 'bank.statement.header.type'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = "Bank Statement Header Type"



    name = fields.Char('Name')

    @api.model
    def _create_missing_types(self, names):
        """Create the header types of these names that do not exist yet: the
        import reads a column by the exact name of its header type"""
        existing = set(self.search([('name', 'in', names)]).mapped('name'))
        self.create([{'name': name} for name in names if name not in existing])
