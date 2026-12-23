from odoo import _, api, fields, models
from odoo.exceptions import UserError


installment_selection = [
    ('daily', 'Daily'),
    ('monthly', 'Monthly')
]

# used when a scheme's Recovery Config is left at 0
DEFAULT_RECOVERY_DAYS = 60


class MicrofinanceScheme(models.Model):
    _name = 'microfinance.scheme'
    _description = "Microfinance Scheme"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char('Name', required=True, tracking=True)
    prefix = fields.Char('Prefix', tracking=True, help="Starts the number of the scheme's applications (MF/<prefix>0000001).")

    installment_type = fields.Selection(selection=installment_selection, string='Installment Type', default='daily', tracking=True)

    daily_recovery_days = fields.Integer(
        'Daily Recovery Days', default=0, tracking=True,
        help="Daily installments: a loan can be sent for recovery once an installment is unpaid this many days "
             "after its due date (0: %s days)." % DEFAULT_RECOVERY_DAYS)
    monthly_recovery_days = fields.Integer(
        'Monthly Recovery Days', default=0, tracking=True,
        help="Monthly installments: a loan can be sent for recovery once an installment is unpaid this many days "
             "after its due date (0: %s days)." % DEFAULT_RECOVERY_DAYS)

    microfinance_scheme_line_ids = fields.One2many('microfinance.scheme.line', 'microfinance_scheme_id', string="Microfinance Scheme Line")
    multi_product = fields.Boolean(
        'Multiple Products & Quantity', tracking=True,
        help="Ticked: an application of this scheme can have several products, each with its quantity. "
             "Not ticked: one product, quantity 1.")

    _sql_constraints = [
        ('recovery_days_positive', 'CHECK(daily_recovery_days >= 0 AND monthly_recovery_days >= 0)',
         'The recovery days cannot be negative.'),
    ]

    def _recovery_days(self, installment_type):
        """Days an installment may stay unpaid after its due date before the loan
        can be sent for recovery: the scheme's Recovery Config for its type."""
        self.ensure_one()
        days = self.monthly_recovery_days if installment_type == 'monthly' else self.daily_recovery_days
        return days or DEFAULT_RECOVERY_DAYS

    def _multi_product_application(self):
        """An application of this scheme with several products or a quantity
        other than 1 (it needs "Multiple Products & Quantity")."""
        self.ensure_one()
        self.env['microfinance.product.line'].flush_model(['microfinance_id', 'quantity'])
        self.env.cr.execute("""
            SELECT m.id FROM microfinance m JOIN microfinance_product_line l ON l.microfinance_id = m.id
             WHERE m.microfinance_scheme_id = %s
             GROUP BY m.id HAVING count(*) > 1 OR bool_or(l.quantity <> 1)
             LIMIT 1""", [self.id])
        row = self.env.cr.fetchone()
        return self.env['microfinance'].sudo().browse(row[0] if row else [])

    def _sequence(self):
        self.ensure_one()
        return self.env['ir.sequence'].sudo().search([('code', '=', 'microfinance.%s' % self.id)], limit=1)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for record in records:
            self.env['ir.sequence'].sudo().create({
                'name': f"{record.name} Sequence",
                'code': f"microfinance.{record.id}",
                'padding': 7,
                'prefix': record.prefix,
            })
        return records

    def write(self, vals):
        if 'multi_product' in vals and not vals['multi_product']:
            for scheme in self.filtered('multi_product'):
                loan = scheme._multi_product_application()
                if loan:
                    raise UserError(_('%(loan)s of %(scheme)s has several products or a quantity above 1: '
                                      '"Multiple Products & Quantity" cannot be unticked.') % {
                        'loan': loan.display_name, 'scheme': scheme.display_name})
        result = super().write(vals)
        if 'prefix' in vals or 'name' in vals:
            for record in self:
                record._sequence().write({'prefix': record.prefix, 'name': f"{record.name} Sequence"})
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_unless_used(self):
        used = self.env['microfinance'].sudo().with_context(active_test=False).search(
            [('microfinance_scheme_id', 'in', self.ids)], limit=1)
        if used:
            raise UserError(_('%(scheme)s has applications (%(loan)s): it cannot be deleted.') % {
                'scheme': used.microfinance_scheme_id.display_name, 'loan': used.name})
