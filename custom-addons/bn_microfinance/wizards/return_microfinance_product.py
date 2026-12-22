from odoo import _, api, models, fields
from odoo.exceptions import UserError
from odoo.addons.bn_profile_management.models.partner_tag_domain import tag_domain


class ReturnMicrofinanceProduct(models.TransientModel):
    _name = 'return.microfinance.product'
    _description = "Return Microfinance Product"


    donee_id = fields.Many2one('res.partner', string="Donee", domain=tag_domain('donee', 'microfinance'))
    product_id = fields.Many2one('product.product', string='Product')
    microfinance_id = fields.Many2one('microfinance', string="Microfinance")
    destination_location_id = fields.Many2one(
        'stock.location', string="Destination Location", domain="[('id', 'in', allowed_location_ids)]",
        help="Where the recovered asset is stored: any stock location of the loan's warehouse, or of your "
             "Branches / Sites' warehouses.")
    allowed_location_ids = fields.Many2many('stock.location', compute='_compute_allowed_location_ids')

    @api.depends('microfinance_id')
    @api.depends_context('uid')
    def _compute_allowed_location_ids(self):
        Warehouse = self.env['stock.warehouse']
        for wizard in self:
            # back to the warehouse it left from, or one of the user's
            loan = wizard.microfinance_id.sudo()
            delivered_from = loan.warehouse_location_id.warehouse_id
            locations = Warehouse._stock_locations()
            if delivered_from:
                locations |= self.env['stock.location'].sudo().search(
                    [('usage', '=', 'internal'), ('warehouse_id', '=', delivered_from.id)]).sudo(False)
            wizard.allowed_location_ids = locations

    product_domain = fields.Many2many('product.product', string='Product Domain')

    remarks = fields.Text('Remarks')
    source_document = fields.Char('Source Document')

    def action_recovery_done(self):
        self.microfinance_id._mf_check(_('Recover'), ('in_recovery',), 'bn_microfinance.microfinance_recovery_group')
        if not self.destination_location_id:
            raise UserError(_('Please select the destination location.'))
        if self.destination_location_id not in self.allowed_location_ids:
            raise UserError(_('%s is not a stock location of your Branches / Sites.') % self.destination_location_id.display_name)
        loan = self.microfinance_id
        # every product the donee got, at its quantity (a loan of one product: that one)
        products = [(line.product_id, line.quantity) for line in loan.product_line_ids] \
            or ([(self.product_id, 1.0)] if self.product_id else [])
        if not products:
            raise UserError(_('%s has no products to take back.') % loan.display_name)
        # once: the loan stays In Recovery until its recovery receipt is validated
        open_recovery = loan.sudo().picking_ids.filtered(
            lambda p: p.picking_type_id.program_type == 'microfinance_recovery' and p.state not in ('done', 'cancel'))
        if open_recovery:
            raise UserError(_('The recovery of %(loan)s is already on its way (%(receipt)s): validate or cancel it first.') % {
                'loan': loan.display_name, 'receipt': ', '.join(open_recovery.mapped('name'))})
        # Stock created as superuser: the Recovery group checked above is the gate.
        # The goods come back from where the loan's delivery took them
        # (Customers), each move linked to its delivery move: Odoo's standard
        # return, valued at the delivery's cost.
        picking_type = self.env['stock.warehouse']._get_program_type('microfinance_recovery', self.destination_location_id)
        deliveries = loan.sudo().picking_ids.filtered(
            lambda p: p.picking_type_id.program_type == 'microfinance_delivery' and p.state == 'done')
        source = (deliveries[-1:].location_dest_id or picking_type.default_location_src_id
                  or self.env.ref('stock.stock_location_customers'))

        def delivered(product):
            return deliveries.move_ids.filtered(
                lambda m: m.product_id == product and m.state == 'done' and m.location_dest_id == source)[-1:]

        picking = self.env['stock.picking'].sudo().create({
            'partner_id': self.donee_id.id,
            'picking_type_id': picking_type.id,
            'origin': self.source_document,
            'source_record_ref': '%s,%s' % (self.microfinance_id._name, self.microfinance_id.id) if self.microfinance_id else False,
            'location_id': source.id,
            'location_dest_id': self.destination_location_id.id,
            'move_ids': [(0, 0, {
                'name': f'Recovered Product of Loan {self.source_document}',
                'product_id': product.id,
                'product_uom': product.uom_id.id,
                'product_uom_qty': quantity,
                'location_id': source.id,
                'location_dest_id': self.destination_location_id.id,
                'origin_returned_move_id': delivered(product).id,
            }) for product, quantity in products],
        })

        picking.action_confirm()
        picking.action_assign()
        # picking.button_validate()


        self.microfinance_id.write({
            'recovered_location_id': self.destination_location_id.id,
            'recovery_remarks': self.remarks,
            'picking_ids': [(4, picking.id)]
            
        })