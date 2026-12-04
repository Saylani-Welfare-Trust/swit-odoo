from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, AccessError


state_selection = [
    ('pending', 'Pending'),
    ('delivered', 'Delivered'),
    ('not_applicable', 'Not Applicable'),
    ('approved', 'Approved'),
]


class QurbaniGoatDistribution(models.Model):
    _name = 'qurbani.goat.distribution'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = "Qurbani Goat Distribution"


    hijri_id = fields.Many2one('hijri', string="Hijri", domain=[('approved', '=', True)])
    day_id = fields.Many2one('qurbani.day', string="Day")
    inventory_product_id = fields.Many2one('product.product', string="Inventory Product")
    distribution_location_id = fields.Many2one('stock.location', string="Distribution Location", domain="[('is_distribution_location', '=', True)]")
    slaughter_location_id = fields.Many2one('stock.location', string="Slaughter Location", domain="[('is_slaughter_location', '=', True)]")

    start_time = fields.Float('Start Time')
    end_time = fields.Float('End Time')
    slaughter_start_time = fields.Float('Slaughter Start Time')
    slaughter_end_time = fields.Float('Slaughter End Time')

    name = fields.Char('Name', default="New")

    product_id = fields.Many2one('product.product', string="Product")

    qurbani_order_no = fields.Char('QO No.')
    qurbani_order_line_no = fields.Char('QOL No.')
    hissa_name = fields.Char('Hissa Name')
    
    state = fields.Selection(selection=state_selection, string="State", default='pending')

    remarks = fields.Text('Remarks')

    max_distribution = fields.Integer('Max Distribution', default=1)


    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name') or vals.get('name') == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('qurbani_goat_distribution') or ('New')
        return super().create(vals_list)
    
    def action_approved(self):
        # the Approve button (No Meat approval) is the Qurbani Manager's, for
        # undelivered records of at most 2 distributions: also refused over RPC
        if not self.env.su and not self.env.user.has_group('bn_qurbani.qurbani_manager_group'):
            raise ValidationError('Only Qurbani Managers can approve.')
        for rec in self:
            if rec.state not in ('pending', 'not_applicable'):
                raise ValidationError('Only pending or not applicable records can be approved.')
            if rec.max_distribution > 2:
                raise ValidationError('Records with more than 2 distributions cannot be approved.')
            if not rec.remarks:
                raise ValidationError('Please enter the remarks first for No meet approval.')
            
            rec.state = 'approved'
    
    def action_print_report(self):
        """Hand over at the POS: marks the records Delivered and prints them.
        A Point of Sale user without Qurbani rights may do it for the records
        they can read (the write itself runs as superuser)."""
        if not self.check_access_rights('write', raise_exception=False):
            if not self.env.user.has_group('point_of_sale.group_pos_user'):
                raise AccessError(_('Only Qurbani users or Point of Sale users can deliver a Qurbani share.'))
            self.check_access_rule('read')
            self = self.sudo()
        records_to_print = self.env[self._name]

        for rec in self:
            if rec.max_distribution > 2:
                raise ValidationError(
                    f'Max distribution limit exceeded for record {rec.name}.'
                )

            rec.max_distribution += 1

            # STOP invalid records
            if rec.state not in ['pending', 'approved']:
                raise ValidationError(
                    f'A record {rec.name} has already been delivered / delivery is not applicable.'
                )

            rec.state = 'delivered'

            # ADD FOR PRINTING
            records_to_print |= rec

        # PRINT ONLY PROCESSED/VALID RECORDS
        return self.env.ref(
            'bn_qurbani.qurbani_goat_distribution_report'
        ).report_action(records_to_print)
