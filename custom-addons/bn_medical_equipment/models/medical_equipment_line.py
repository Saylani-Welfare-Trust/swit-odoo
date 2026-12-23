from odoo import models, fields, api, _
from odoo.exceptions import ValidationError


class DonationHomeServiceLine(models.Model):
    _name = 'medical.equipment.line'
    _description = "Medical Equipment Line"


    medical_equipment_id = fields.Many2one('medical.equipment', string="Donation Home Service")
    medical_equipment_category_id = fields.Many2one('medical.equipment.category', string="Medical Equipment Category")
    product_id = fields.Many2one('product.product', string="Product",related='medical_equipment_category_id.product_id', store=True )
    stock_uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    currency_id = fields.Many2one('res.currency', related='medical_equipment_id.currency_id')
    lot_ids = fields.Many2many('stock.lot', string="Product No./Lot")
    # the serials the line can take: on hand in the location the equipment is shipped from
    allowed_lot_ids = fields.Many2many('stock.lot', string="Allowed Lots", compute='_compute_allowed_lot_ids')

    quantity = fields.Integer('Quantity', default=1)
    base_security_deposit = fields.Monetary(
        string='Base Security Deposit', 
        related='medical_equipment_category_id.security_deposit',
        readonly=True
    )
    on_hand_qty = fields.Float(
        string='On Hand Quantity',
        compute='_compute_on_hand_qty', compute_sudo=True
    )
    
    def _source_location(self):
        """Where the line's equipment is shipped from: the request's Source
        Location (none chosen: every warehouse of its Branch / Site)."""
        request = self[:1].medical_equipment_id
        if request:
            return request._me_source_locations()
        picking_type = self.env['stock.warehouse']._get_program_type('medical_equipment')
        return picking_type.default_location_src_id

    @api.model
    def _lots_on_hand_domain(self, product, location):
        return [('product_id', '=', product.id), ('lot_consume', '=', False),
                ('quant_ids', 'any', [('location_id', 'child_of', location.ids), ('quantity', '>', 0)])]

    @api.depends('product_id', 'medical_equipment_id.service_node_id', 'medical_equipment_id.pos_analytic_account_id',
                 'medical_equipment_id.warehouse_id', 'medical_equipment_id.source_location_id')
    def _compute_on_hand_qty(self):
        for rec in self:
            location = rec._source_location() if rec.product_id else False
            # stock levels as superuser: approvers and auditors have no Inventory rights
            # (qty_available also reads the product's kits / bills of materials)
            rec.on_hand_qty = rec.product_id.sudo().with_context(location=location.ids).qty_available \
                if location else 0.0

    @api.depends('product_id', 'medical_equipment_id.service_node_id', 'medical_equipment_id.pos_analytic_account_id',
                 'medical_equipment_id.warehouse_id', 'medical_equipment_id.source_location_id')
    def _compute_allowed_lot_ids(self):
        # stock levels as superuser (like On Hand): approvers and auditors have no
        # Inventory rights, and the lot search reads quants and manufacturing orders
        Lot = self.env['stock.lot'].sudo()
        for rec in self:
            location = rec._source_location() if rec.product_id else False
            lots = Lot.search(self._lots_on_hand_domain(rec.product_id, location)) if location else Lot
            rec.allowed_lot_ids = lots.ids
    actual_deposit_percentage = fields.Float(
        string='Actual Deposit Percentage (%)',
        related='medical_equipment_id.actual_deposit_percentage',
        readonly=True,
        store=True
    )
    security_deposit = fields.Monetary(
        string='Security Deposit',
        compute='_compute_security_deposit',
        store=True
    )
    
    @api.constrains('lot_ids', 'product_id')
    def _check_lot_ids(self):
        for record in self:
            # Only validate if tracking is required
            if record.product_id.tracking != 'none':
                if not record.lot_ids:
                    raise ValidationError(_("Product No./Lot is required."))
    
    @api.constrains('lot_ids', 'quantity')
    def _check_lot_quantity(self):
        for rec in self:
            if rec.quantity and len(rec.lot_ids) > rec.quantity:
                raise ValidationError(
                    f"You can only select {rec.quantity} lot(s) based on the quantity."
                )

    @api.depends('base_security_deposit', 'actual_deposit_percentage', 'quantity')
    def _compute_security_deposit(self):
        """
        Calculate security deposit based on base amount and master's actual deposit percentage.
        Formula: (base_security_deposit / 100) * actual_deposit_percentage
        """
        for line in self:
            if line.base_security_deposit and line.actual_deposit_percentage:
                calculated = (line.base_security_deposit * line.actual_deposit_percentage) / 100.0
                line.security_deposit = calculated
            else:
                line.security_deposit = 0.0

    @api.onchange('quantity', 'product_id')
    def _onchange_check_on_hand(self):
        """
        Validate that entered quantity does not exceed available stock
        in the source location (e.g., WH/Stock) for internal transfers.
        """
        # only with Stop Negative Stock: otherwise stock may go below zero
        if not self.env.company.stop_negative_stock:
            return
        if self.product_id and self.product_id.detailed_type != 'service':
            # the location the equipment is shipped from
            source_location = self._source_location()

            if source_location:
                # Get available quantity for the product at source location(s)
                qty_available = sum(self.env['stock.quant']._get_available_quantity(
                    self.product_id, location) for location in source_location)

                # Validate quantity
                if self.quantity > qty_available:
                    raise ValidationError(_(
                        "You have entered a quantity greater than the available quantity "
                        "in %s (Available: %s, Entered: %s)"
                    ) % (', '.join(source_location.mapped('display_name')), qty_available, self.quantity))