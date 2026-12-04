from odoo import _, api, fields, models
from odoo.exceptions import UserError


assest_selection = [
    ('cash', 'Cash'),
    ('movable_asset', 'Movable Asset'),
    ('immovable_asset', 'Immovable Asset')
]


class MicrofinanceSchemeLine(models.Model):
    _name = 'microfinance.scheme.line'
    _description = "Microfinance Scheme Line"

    microfinance_scheme_id = fields.Many2one('microfinance.scheme', ondelete='cascade', index=True)

    name = fields.Char('Application Name', required=True)
    asset_type = fields.Selection(selection=assest_selection, string='Asset Type', default='cash')

    loan_product_line_ids = fields.One2many('loan.product.line', 'microfinance_scheme_line_id', string='Product')
    # products given together (Solar Kit ...): fill an application's products
    combo_ids = fields.One2many('microfinance.combo', 'microfinance_scheme_line_id', string='Combos')

    @api.ondelete(at_uninstall=False)
    def _unlink_unless_used(self):
        used = self.env['microfinance'].sudo().with_context(active_test=False).search(
            [('microfinance_scheme_line_id', 'in', self.ids)], limit=1)
        if used:
            raise UserError(_('%(line)s has applications (%(loan)s): it cannot be deleted.') % {
                'line': used.microfinance_scheme_line_id.display_name, 'loan': used.name})
