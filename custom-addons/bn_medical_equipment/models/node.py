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
    # them only their Branch / Site's requests, online and offline). Never
    # typed in: the creator's own branch (a POS request: that POS's branch).
    service_node_id = fields.Many2one(
        'account.analytic.account', string='Served at (Branch / Site)', tracking=True, copy=False,
        default=lambda self: self.env.user._default_node(), readonly=True,
        help="The branch whose POS takes the security deposit and settles this request; "
             "its warehouses ship the equipment.")
    # no longer on the form; kept so that the form saved by an older version
    # still validates while a database is upgraded
    allowed_service_node_ids = fields.Many2many(
        'account.analytic.account', compute='_compute_allowed_service_node_ids')

    @api.depends_context('uid')
    def _compute_allowed_service_node_ids(self):
        for request in self:
            request.allowed_service_node_ids = self.env.user.node_scope_ids | request.service_node_id

    @api.model
    def _node_sources(self):
        # the branch chosen on the request comes first
        return ['service_node_id'] + super()._node_sources()

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['employee_id']


class MedicalEquipmentWarehouse(models.Model):
    """The equipment is shipped from the request's Warehouse and Source Location
    (the user's own Allowed Warehouses / Source Locations, not the Branch / Site),
    with that warehouse's Medical Equipment operation type. The serials are
    chosen among those in the Source Location. No Warehouse (a user without
    Allowed Warehouses): the branch warehouse holding the serials."""
    _name = 'medical.equipment'
    _inherit = ['medical.equipment', 'bn.program.location.mixin']
    _bn_location_program = 'medical_equipment'

    def _me_branch(self):
        """The Branch / Site whose warehouses ship the equipment."""
        self.ensure_one()
        return self.service_node_id or self.pos_analytic_account_id or self.env.user._default_node()

    def _me_user_warehouses(self):
        """The warehouses of the user's Allowed Branches / Sites (all for a
        national user), of the request's company."""
        self.ensure_one()
        user = self.env.user.sudo()
        Warehouse = self.env['stock.warehouse'].sudo()
        company = self.env.company
        if (user._is_superuser() or user.all_nodes or user.has_group('base.group_system')
                or user.has_group('bn_stock_location.stock_scope_unrestricted_group')):
            warehouses = Warehouse.search([('company_id', '=', company.id)])
        else:
            warehouses = user.scope_warehouse_ids.filtered(lambda w: w.company_id == company)
        return warehouses.sudo(False)

    def _me_warehouses(self):
        """The warehouses the request can ship from, the Default Warehouse first:
        those of its branch the user may use; no branch yet, all of the user's."""
        self.ensure_one()
        Warehouse = self.env['stock.warehouse']
        mine = self._me_user_warehouses()
        branch = self._me_branch()
        if not branch:
            return mine
        warehouses = Warehouse._branch_warehouses(branch)
        # never a warehouse of another user's branch (a POS request of their branch excepted)
        allowed = warehouses.filtered(lambda w: w in mine) if mine else warehouses
        if not allowed and not warehouses:
            try:
                allowed = Warehouse._warehouse_for()
            except UserError:  # no warehouse at all
                allowed = Warehouse
        return allowed or warehouses

    # --- where the equipment leaves from ----------------------------------------
    def _bn_location_depends(self):
        return ['service_node_id', 'pos_analytic_account_id',
                'medical_equipment_line_ids.product_id', 'medical_equipment_line_ids.quantity']

    def _bn_location_branch(self):
        return self._me_branch()

    def _bn_location_needs(self):
        return [(line.product_id, line.quantity) for line in self.medical_equipment_line_ids]

    def _bn_default_warehouse(self):
        """Serials already on the request (a POS or imported request): the allowed
        warehouse holding them all, if any."""
        lots = self.medical_equipment_line_ids.lot_ids
        user = self._bn_location_user()
        if lots and not user.sudo().program_default_warehouse_id:
            for warehouse in user._program_warehouses():
                locations = user._program_locations(warehouse)
                held = self.env['stock.quant'].sudo().search([
                    ('lot_id', 'in', lots.ids), ('location_id', 'child_of', locations.ids),
                    ('quantity', '>', 0)]).lot_id if locations else lots.browse()
                if held == lots:
                    return warehouse
        return super()._bn_default_warehouse()

    def _bn_default_source(self, warehouse):
        """The usual default when it holds all the serials, else the allowed
        location of ``warehouse`` holding them all."""
        plain = super()._bn_default_source(warehouse)
        lots = self.medical_equipment_line_ids.lot_ids
        if not lots or not warehouse:
            return plain

        def holds(location, operator):
            return self.env['stock.quant'].sudo().search([
                ('lot_id', 'in', lots.ids), ('location_id', operator, location.id), ('quantity', '>', 0)]).lot_id == lots

        if plain and holds(plain, 'child_of'):
            return plain
        for location in self._bn_location_user()._program_locations(warehouse):
            if holds(location, '='):
                return location
        return plain

    def _me_source_locations(self):
        """Where the serials can be taken from: the request's Source Location;
        none chosen, the source of the Medical Equipment operation type of every
        warehouse of the branch (it is shipped from the one holding them)."""
        self.ensure_one()
        if self.source_location_id:
            return self.source_location_id
        return self.env['stock.location'].union(*[
            w._program_type('medical_equipment').default_location_src_id or w.lot_stock_id
            for w in self._me_warehouses()])

    def _me_picking_type(self):
        """The Medical Equipment operation type the request ships with: of the
        one warehouse holding all its serials (else the branch's warehouse
        holding the goods)."""
        self.ensure_one()
        if self.source_location_id:
            return self._bn_route()[0]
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
                raise UserError(_("The serials of %(name)s are in several warehouses (%(warehouses)s): choose "
                                  "serials of one warehouse.",
                                  name=self.name, warehouses=', '.join(holding.mapped('display_name'))))
            if holding:
                return holding._program_type('medical_equipment')
        return self.env['stock.warehouse']._program_type_for_goods(
            'medical_equipment', [(line.product_id, line.quantity) for line in self.medical_equipment_line_ids],
            branch=self._me_branch())

    @api.onchange('warehouse_id', 'source_location_id')
    def _onchange_me_source_location(self):
        """Serials no longer in the Source Location are taken off the lines."""
        for line in self.medical_equipment_line_ids:
            if line.lot_ids:
                kept = line.lot_ids & line.allowed_lot_ids
                if kept != line.lot_ids:
                    line.lot_ids = kept
