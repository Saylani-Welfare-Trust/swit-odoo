from odoo import api, fields, models


class ProgramLocationMixin(models.AbstractModel):
    """Source / Destination Location dropdowns of a program document that
    delivers goods (Welfare, Sadqa e Jariya, Medical Equipment, Direct Deposit,
    Donation Home Service...).

    A Branch / Site may run several warehouses, and a warehouse several stock
    locations: the document starts with the location of the warehouse holding
    its goods, and its user may choose another one of the branch. The delivery
    then leaves from the chosen location, with the operation type of its
    warehouse.

    The inheriting model sets ``_bn_location_program`` (the program of its
    operation type) and gives its branch, goods and dependencies."""
    _name = 'bn.program.location.mixin'
    _description = 'Program delivery locations'

    _bn_location_program = None
    # True: the user chooses the Destination Location. False (programs that
    # deliver to a donee): never asked, the delivery goes to the destination of
    # its operation type, else Partners/Customers
    _bn_location_destination = False

    source_location_id = fields.Many2one(
        'stock.location', string='Source Location',
        compute='_compute_bn_source_location', store=True, readonly=False, precompute=True,
        domain="[('id', 'in', allowed_source_location_ids)]",
        help="Where the goods leave from: any stock location of the Branch / Site's warehouses. "
             "Starts with the warehouse that holds the goods.")
    destination_location_id = fields.Many2one(
        'stock.location', string='Destination Location',
        compute='_compute_bn_destination_location', store=True, readonly=False, precompute=True,
        domain="[('id', 'in', allowed_destination_location_ids)]",
        help="Where the goods go: the customer location of the operation type, or another customer location.")
    allowed_source_location_ids = fields.Many2many(
        'stock.location', compute='_compute_bn_allowed_locations', string='Source Location Choices')
    allowed_destination_location_ids = fields.Many2many(
        'stock.location', compute='_compute_bn_allowed_locations', string='Destination Location Choices')

    # --- what the inheriting model gives -------------------------------------
    def _bn_location_depends(self):
        """Fields the default locations follow (branch, products, quantities)."""
        return []

    def _bn_location_branch(self):
        """The Branch / Site whose warehouses the goods come from."""
        self.ensure_one()
        return self.env['account.analytic.account']

    def _bn_location_user(self):
        self.ensure_one()
        return self.env.user

    def _bn_location_needs(self):
        """[(product, quantity)] the document delivers."""
        self.ensure_one()
        return []

    # --- computes --------------------------------------------------------------
    def _bn_user_locations(self, locations):
        """``locations`` the document's user may use: those of their warehouses
        (their Allowed Branches / Sites); all for a national or unrestricted user."""
        self.ensure_one()
        user = self._bn_location_user().sudo()
        if (user._is_superuser() or user.all_nodes or user.has_group('base.group_system')
                or user.has_group('bn_stock_location.stock_scope_unrestricted_group')):
            return locations
        warehouses = user.scope_warehouse_ids
        return locations.filtered(lambda location: location.sudo().warehouse_id in warehouses)

    def _bn_allowed_sources(self):
        self.ensure_one()
        return self._bn_user_locations(
            self.env['stock.warehouse']._stock_locations(self._bn_location_branch(), self._bn_location_user()))

    def _bn_allowed_destinations(self):
        self.ensure_one()
        Location = self.env['stock.location']
        # customer locations shared by all (Partners/Customers) or of the document's own
        # warehouses; never another branch's, nor a Donation Box location (boxes only)
        warehouses = self.env['stock.warehouse']._document_warehouses(
            self._bn_location_branch(), self._bn_location_user()).sudo()
        return Location.sudo().search([
            ('usage', '=', 'customer'), ('is_donation_box_location', '=', False),
            '|', ('warehouse_id', '=', False), ('warehouse_id', 'in', warehouses.ids),
        ], order='complete_name').sudo(False) | self._bn_default_destination()

    def _bn_default_destination(self):
        self.ensure_one()
        source = self.source_location_id
        warehouse = source.sudo().warehouse_id if source else self.env['stock.warehouse']
        if warehouse and self._bn_location_program:
            picking_type = warehouse._program_type(self._bn_location_program)
            if picking_type.default_location_dest_id:
                return picking_type.default_location_dest_id
        return self.env.ref('stock.stock_location_customers', raise_if_not_found=False) or self.env['stock.location']

    def _bn_default_source(self):
        """The Source Location a document starts with: the source of its
        operation type in the branch warehouse holding its goods (none before
        it has goods, or when that cannot be decided: the user chooses)."""
        self.ensure_one()
        needs = self._bn_location_needs()
        if not self._bn_location_program or not any(product for product, _qty in needs):
            return self.env['stock.location']
        return self.env['stock.warehouse']._default_program_source(
            self._bn_location_program, needs, self._bn_location_branch(), self._bn_location_user())

    @api.depends(lambda self: self._bn_location_depends())
    def _compute_bn_allowed_locations(self):
        for record in self:
            record.allowed_source_location_ids = record._bn_allowed_sources()
            record.allowed_destination_location_ids = (
                record._bn_allowed_destinations() if record._bn_location_destination else False)

    @api.depends(lambda self: self._bn_location_depends())
    def _compute_bn_source_location(self):
        for record in self:
            allowed = record._bn_allowed_sources()
            # the user's choice stays while it is a location of the branch
            if record.source_location_id and (not allowed or record.source_location_id in allowed):
                continue
            source = record._bn_default_source()
            record.source_location_id = source if (not allowed or source in allowed) else False

    @api.depends('source_location_id')
    def _compute_bn_destination_location(self):
        for record in self:
            if not record._bn_location_destination:
                record.destination_location_id = False
            elif not record.destination_location_id or not record.source_location_id:
                record.destination_location_id = record._bn_default_destination() if record.source_location_id else False

    # --- use -------------------------------------------------------------------
    def _bn_route(self, needs=None):
        """(operation type, source, destination) of the delivery: the chosen
        locations (checked against the branch), else the defaults."""
        self.ensure_one()
        return self.env['stock.warehouse']._program_route(
            self._bn_location_program, self._bn_location_needs() if needs is None else needs,
            branch=self._bn_location_branch(), user=self._bn_location_user(),
            source=self.source_location_id or None,
            destination=(self.destination_location_id or None) if self._bn_location_destination else None)

    def _bn_on_hand(self, product):
        """On hand of ``product`` where the goods will leave from: the Source
        Location (and its sub-locations), else the branch's warehouses."""
        self.ensure_one()
        product = product.sudo()
        if not product or product.type != 'product':
            return 0.0
        if self.source_location_id:
            return product.with_context(location=self.source_location_id.id).qty_available
        return self.env['stock.warehouse']._on_hand_for_branch(product, self._bn_location_branch())
