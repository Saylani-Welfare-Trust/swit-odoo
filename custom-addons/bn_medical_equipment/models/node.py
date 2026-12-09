from odoo import _, api, fields, models
from odoo.exceptions import UserError


class MedicalSecurityDepositNode(models.Model):
    """Paid at a POS: that POS's Branch / Site; else that of its equipment application."""
    _inherit = 'medical.security.deposit'

    @api.model
    def _node_sources(self):
        return super()._node_sources() + ['medical_equipment_id']


class MedicalEquipmentNode(models.Model):
    _inherit = 'medical.equipment'

    # The branch that serves the donee: its cashiers take the security
    # deposit and settle the request at their POS (their record rules show
    # them only their Branch / Site's requests, online and offline). Chosen
    # on the request, by default the creator's own branch, so a request made
    # at Head Office (a user of several branches) is not left without one.
    service_node_id = fields.Many2one(
        'account.analytic.account', string='Served at (Branch / Site)', tracking=True, copy=False,
        default=lambda self: self.env.user._default_node(),
        domain="[('id', 'in', allowed_service_node_ids)]",
        help="The branch whose POS takes the security deposit and settles this request.")
    allowed_service_node_ids = fields.Many2many(
        'account.analytic.account', compute='_compute_allowed_service_node_ids')

    @api.depends_context('uid')
    def _compute_allowed_service_node_ids(self):
        nodes = self.env.user.node_scope_ids
        for request in self:
            request.allowed_service_node_ids = nodes | request.service_node_id

    @api.model
    def _node_sources(self):
        # the branch chosen on the request comes first
        return ['service_node_id'] + super()._node_sources()

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['employee_id']


class MedicalEquipmentWarehouse(models.Model):
    """A Branch / Site may run several warehouses: the request says which one
    the equipment is shipped from. Its serials are picked there, its stock is
    shown from there and Validate ships from there."""
    _name = 'medical.equipment'
    _inherit = ['medical.equipment', 'bn.program.location.mixin']
    _bn_location_program = 'medical_equipment'

    warehouse_id = fields.Many2one(
        'stock.warehouse', string='Ship From (Warehouse)', tracking=True, copy=False,
        compute='_compute_warehouse_id', store=True, readonly=False, precompute=True,
        domain="[('id', 'in', allowed_warehouse_ids)]",
        help="The warehouse of the serving Branch / Site the equipment leaves from. "
             "Empty: the serials can come from any of its warehouses (all from one).")
    allowed_warehouse_ids = fields.Many2many('stock.warehouse', compute='_compute_allowed_warehouse_ids')

    def _me_branch(self):
        """The Branch / Site whose warehouses ship the equipment."""
        self.ensure_one()
        return self.service_node_id or self.pos_analytic_account_id or self.env.user._default_node()

    def _me_warehouses(self):
        """The warehouses the request can ship from, the Default Warehouse first."""
        self.ensure_one()
        Warehouse = self.env['stock.warehouse']
        warehouses = Warehouse._branch_warehouses(self._me_branch())
        if not warehouses:
            try:
                warehouses = Warehouse._warehouse_for()
            except UserError:  # no warehouse at all
                warehouses = Warehouse
        return warehouses

    @api.depends('service_node_id', 'pos_analytic_account_id')
    @api.depends_context('uid')
    def _compute_allowed_warehouse_ids(self):
        for request in self:
            request.allowed_warehouse_ids = request._me_warehouses() | request.warehouse_id

    @api.depends('service_node_id', 'pos_analytic_account_id')
    def _compute_warehouse_id(self):
        for request in self:
            if request.picking_id:  # shipped: stays where it left from
                request.warehouse_id = request.picking_id.picking_type_id.warehouse_id or request.warehouse_id
                continue
            warehouses = request._me_warehouses()
            if request.warehouse_id in warehouses:
                continue
            # the branch's Default Warehouse or only one; several and no default: chosen on the request
            default = warehouses.filtered(lambda w: w.sudo().node_id.default_warehouse_id == w)[:1]
            request.warehouse_id = default or (warehouses if len(warehouses) == 1 else False)

    # --- Source / Destination Location dropdowns ------------------------------
    def _bn_location_depends(self):
        return ['service_node_id', 'pos_analytic_account_id', 'warehouse_id',
                'medical_equipment_line_ids.product_id', 'medical_equipment_line_ids.quantity']

    def _bn_location_branch(self):
        return self._me_branch()

    def _bn_location_needs(self):
        return [(line.product_id, line.quantity) for line in self.medical_equipment_line_ids]

    def _bn_allowed_sources(self):
        # within the Ship From warehouse when one is chosen
        if self.warehouse_id:
            return self.env['stock.location'].sudo().search([
                ('usage', '=', 'internal'), ('warehouse_id', '=', self.warehouse_id.id)],
                order='complete_name').sudo(False)
        return super()._bn_allowed_sources()

    def _bn_default_source(self):
        # the Ship From warehouse's; none chosen: empty, the serials decide the
        # warehouse at Validate (as before)
        if self.warehouse_id:
            return self.warehouse_id._program_type('medical_equipment').default_location_src_id \
                or self.warehouse_id.lot_stock_id
        return self.env['stock.location']

    def _me_source_locations(self):
        """Where the equipment can be taken from: the request's Source Location;
        none chosen, the source of the Medical Equipment operation type of the
        Ship From warehouse, else of every warehouse of the branch."""
        self.ensure_one()
        if self.source_location_id:
            return self.source_location_id
        warehouses = self.warehouse_id or self._me_warehouses()
        return self.env['stock.location'].union(*[
            w._program_type('medical_equipment').default_location_src_id or w.lot_stock_id for w in warehouses])

    def _me_picking_type(self):
        """The Medical Equipment operation type Validate ships with: of the chosen
        warehouse; none chosen, of the one warehouse holding all the serials
        (else the branch's warehouse holding the goods)."""
        self.ensure_one()
        if self.source_location_id.sudo().warehouse_id:
            return self.source_location_id.sudo().warehouse_id._program_type('medical_equipment')
        if self.warehouse_id:
            return self.warehouse_id._program_type('medical_equipment')
        lots = self.medical_equipment_line_ids.lot_ids
        if lots:
            holding = self.env['stock.warehouse']
            for warehouse in self._me_warehouses():
                source = warehouse._program_type('medical_equipment').default_location_src_id or warehouse.lot_stock_id
                found = self.env['stock.quant'].sudo().search(
                    [('lot_id', 'in', lots.ids), ('location_id', 'child_of', source.id), ('quantity', '>', 0)]).lot_id
                if found:
                    holding |= warehouse
            if len(holding) > 1:
                raise UserError(_("The serials of %(name)s are in several warehouses (%(warehouses)s): choose the "
                                  "Ship From (Warehouse), with serials of that warehouse only.",
                                  name=self.name, warehouses=', '.join(holding.mapped('display_name'))))
            if holding:
                return holding._program_type('medical_equipment')
        return self.env['stock.warehouse']._program_type_for_goods(
            'medical_equipment', [(line.product_id, line.quantity) for line in self.medical_equipment_line_ids],
            branch=self._me_branch())
