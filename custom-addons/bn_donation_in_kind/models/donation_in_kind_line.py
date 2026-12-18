from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class DonationInKindLine(models.Model):
    _name = 'donation.in.kind.line'
    _description = "Donation In Kind Line"


    def default_set_value(self, name):
        # the user's warehouse's Donation In Kind location (see donation.in.kind)
        if name == 'location_id':
            return self.env['donation.in.kind']._din_location().id
        return False

    product_id = fields.Many2one('product.product', string="Product", domain=[('is_donation_in_kind', '=', True)])
    # always the product's own unit: it is not chosen on the screen
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', related='product_id.uom_id', store=True)
    donation_in_kind_id = fields.Many2one('donation.in.kind', string="Donation In Kind")
    location_id = fields.Many2one('stock.location', string='Location', required=True, domain="[('usage', '=', 'internal')]", default=lambda self: self.default_set_value('location_id'))
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)

    quantity = fields.Float('Quantity')

    @api.constrains('quantity')
    def _check_quantity(self):
        # on the line itself: a constraint on 'donation_in_kind_line_ids.quantity'
        # of the donation is not run by Odoo (dotted names are ignored)
        for line in self:
            if line.quantity <= 0:
                raise ValidationError(_('%s: the quantity must be more than zero.')
                                      % (line.product_id.display_name or _('Donation In Kind line')))
    avg_price = fields.Float('Average Price', required=True)

    price_bool = fields.Boolean('Price Bool', compute='_set_price_bool', store=True, default=False)
    check_price_bool = fields.Boolean('Check Price Bool', default=False)
    
    name = fields.Char('Name', default="New")

    remarks = fields.Text('Remarks')


    @api.depends('product_id', 'avg_price')
    def _set_price_bool(self):
        for record in self:
            if record.avg_price == 0.0:
                record.price_bool = True
            elif not record.avg_price:
                record.price_bool = True
            else:
               record.price_bool = False

    @api.constrains('product_id')
    def constraint_product_id(self):
        for record in self:
            if record.product_id:
                record.avg_price = record.product_id.standard_price
            else:
                record.avg_price = 0

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('donation_in_kind_line')

        return super(DonationInKindLine, self).create(vals_list)