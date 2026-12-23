from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError
from odoo.osv import expression


class ProgramLocationMixin(models.AbstractModel):
    """Warehouse and Source Location of a program document that delivers goods
    (Welfare, Sadqa e Jariya, Direct Deposit, Donation Home Service, Medical
    Equipment).

    The choices are the warehouses and stock locations the user may use (those
    of their Branches / Sites; every one for national users and
    administrators). The document's own Branch / Site is not changed by the
    warehouse chosen. It starts with the POS warehouse, else one holding its
    goods. Its transfer is made with the program's operation type of
    that warehouse, from that Source Location. Both stay changeable until the
    transfer exists; then the storekeeper may change the source on the transfer
    and the document follows it.

    No Warehouse (a user without any warehouse): the transfer starts from the
    program's operation type of the branch warehouse holding the goods.

    The inheriting model sets ``_bn_location_program`` (the program of its
    operation type) and gives its branch, user and goods."""
    _name = 'bn.program.location.mixin'
    _description = 'Program delivery locations'

    _bn_location_program = None

    warehouse_id = fields.Many2one(
        'stock.warehouse', string='Warehouse', compute='_compute_bn_warehouse', store=True, readonly=False,
        domain="[('id', 'in', allowed_warehouse_ids)]", copy=False, index='btree_not_null',
        help="The warehouse the goods leave from: one of the warehouses of your Branches / Sites.")
    source_location_id = fields.Many2one(
        'stock.location', string='Source Location', compute='_compute_bn_source_location', store=True,
        readonly=False, domain="[('id', 'in', allowed_source_location_ids)]", copy=False, index='btree_not_null',
        help="Where the goods leave from: a stock location of the Warehouse. "
             "The transfer starts here, with the Warehouse's operation type of the program.")
    allowed_warehouse_ids = fields.Many2many(
        'stock.warehouse', compute='_compute_bn_allowed_locations', string='Warehouse Choices')
    allowed_source_location_ids = fields.Many2many(
        'stock.location', compute='_compute_bn_allowed_locations', string='Source Location Choices')
    bn_location_locked = fields.Boolean(
        compute='_compute_bn_location_locked', string='Transfer Made',
        help="The transfer exists: its Source Location is changed on the transfer.")

    # --- what the inheriting model gives -------------------------------------
    def _bn_location_depends(self):
        """Fields the default Warehouse follows (branch, products, quantities)."""
        return []

    def _bn_location_branch(self):
        """The Branch / Site of the document (its analytic account, reports)."""
        self.ensure_one()
        return self.env['account.analytic.account']

    def _bn_location_user(self):
        """Whose warehouses and locations give the choices and defaults: the
        document's creator (its defaults may be computed as the system)."""
        self.ensure_one()
        creator = self.create_uid if isinstance(self.id, int) or self._origin.id else self.env['res.users']
        return (creator or self.env.user).sudo(False)

    def _bn_location_needs(self):
        """[(product, quantity)] the document delivers."""
        self.ensure_one()
        return []

    def _bn_location_pos_warehouse(self):
        """The warehouse of the POS the document was made at, if any."""
        self.ensure_one()
        if 'pos_config_id' in self._fields:
            return self.sudo().pos_config_id.picking_type_id.warehouse_id.sudo(False)
        return self.env['stock.warehouse']

    def _bn_location_pickings(self):
        """The document's deliveries: transfers of the program's operation type
        that link to it (a field of the transfer, or its source document)."""
        self.ensure_one()
        Picking = self.env['stock.picking'].sudo()
        if not self.id or not isinstance(self.id, int):
            return Picking
        domains = [[(name, '=', self.id)] for name, field in Picking._fields.items()
                   if field.type == 'many2one' and field.store and field.comodel_name == self._name]
        if 'source_record_ref' in Picking._fields:
            domains.append([('source_record_ref', '=', '%s,%s' % (self._name, self.id))])
        if not domains:
            return Picking
        domain = expression.OR(domains)
        return Picking.search(expression.AND([domain, [
            ('picking_type_id.program_type', '=', self._bn_location_program)]]))

    def _auto_init(self):
        """On update, the Warehouse / Source Location columns are added empty:
        existing documents are not given guessed values (and thousands of
        records are not computed during the update); those with a transfer
        take where it left from at the end of the update (end-migrate)."""
        if not self._abstract and tools.table_exists(self.env.cr, self._table):
            for name in ('warehouse_id', 'source_location_id'):
                field = self._fields.get(name)
                if field and field.store and field.compute \
                        and not tools.column_exists(self.env.cr, self._table, name):
                    tools.create_column(self.env.cr, self._table, name, 'int4', field.string)
        return super()._auto_init()

    # --- what a user may choose (their Branches / Sites; nothing on res.users) ---
    @api.model
    def _bn_user_unrestricted(self, user):
        user = user.sudo()
        return (user._is_superuser() or user.all_nodes or user.has_group('base.group_system')
                or user.has_group('bn_stock_location.stock_scope_unrestricted_group'))

    @api.model
    def _bn_user_warehouses(self, user, company=None):
        """The warehouses ``user`` may take program goods from (of ``company``)."""
        company = company or self.env.company
        if self._bn_user_unrestricted(user):
            warehouses = self.env['stock.warehouse'].sudo().search([('company_id', '=', company.id)])
        else:
            warehouses = user.sudo().scope_warehouse_ids.filtered(lambda w: w.company_id == company)
        return warehouses.sudo(False)

    @api.model
    def _bn_user_locations(self, user, warehouse):
        """The stock locations of ``warehouse`` (sub-locations included), when the
        user may use it."""
        Location = self.env['stock.location'].sudo()
        if not warehouse or warehouse not in self._bn_user_warehouses(user, warehouse.sudo().company_id):
            return Location.browse().sudo(False)
        return Location.search([('usage', '=', 'internal'),
                                ('id', 'child_of', warehouse.sudo().view_location_id.id)]).sudo(False)

    # --- defaults ----------------------------------------------------------------
    def _bn_holds(self, warehouse, locations, needs):
        stocked = [(product, qty) for product, qty in needs if product and product.type == 'product' and qty > 0]
        if not stocked or not locations:
            return False
        return all(product.sudo().with_context(location=locations.ids).qty_available >= qty
                   for product, qty in stocked)

    def _bn_default_warehouse(self):
        """The POS's warehouse, else one of the user's warehouses holding the
        goods (of the document's branch first), else the first of the branch's,
        else their first."""
        self.ensure_one()
        user = self._bn_location_user()
        allowed = self._bn_user_warehouses(user)
        if not allowed:
            return allowed
        pos = self._bn_location_pos_warehouse()
        if pos and pos in allowed:
            return pos
        branch = self._bn_location_branch()
        ours = (self.env['stock.warehouse']._branch_warehouses(branch) & allowed) if branch else allowed.browse()
        needs = self._bn_location_needs()
        for warehouse in ours | allowed:
            if self._bn_holds(warehouse, self._bn_user_locations(user, warehouse), needs):
                return warehouse
        return (ours or allowed)[:1]

    def _bn_default_source(self, warehouse):
        """The source of the program's operation type in ``warehouse``, else its
        stock location, else the first allowed one."""
        self.ensure_one()
        if not warehouse:
            return self.env['stock.location']
        user = self._bn_location_user()
        allowed = self._bn_user_locations(user, warehouse)
        if not allowed:
            return allowed
        candidates = []
        if self._bn_location_program:
            picking_type = warehouse.sudo()._program_type(self._bn_location_program).sudo()
            candidates.append(picking_type.default_location_src_id)
        candidates.append(warehouse.sudo().lot_stock_id)
        for location in candidates:
            if location and location.id in allowed.ids:
                return location.sudo(False)
        return allowed[:1]

    # --- computes ----------------------------------------------------------------
    @api.depends(lambda self: self._bn_location_depends())
    def _compute_bn_warehouse(self):
        for record in self:
            if not record.warehouse_id:
                record.warehouse_id = record._bn_default_warehouse()

    @api.depends('warehouse_id')
    def _compute_bn_source_location(self):
        for record in self:
            warehouse = record.warehouse_id
            if not warehouse:
                record.source_location_id = False
            elif not (record.source_location_id and record.source_location_id.sudo().warehouse_id == warehouse.sudo()):
                record.source_location_id = record._bn_default_source(warehouse)

    @api.depends('warehouse_id')
    @api.depends_context('uid')
    def _compute_bn_allowed_locations(self):
        user = self.env.user
        for record in self:
            record.allowed_warehouse_ids = self._bn_user_warehouses(user) | record.warehouse_id
            record.allowed_source_location_ids = (self._bn_user_locations(user, record.warehouse_id)
                                                  if record.warehouse_id else False) or record.source_location_id

    def _compute_bn_location_locked(self):
        for record in self:
            record.bn_location_locked = bool(
                record.id and record.sudo()._bn_location_pickings().filtered(lambda p: p.state != 'cancel'))

    # --- choices checked ------------------------------------------------------------
    def _bn_check_choice(self, vals):
        """A user chooses among their own warehouses and locations; nothing once the
        transfer exists (it is changed on the transfer)."""
        if self.env.su or self.env.context.get('bn_location_sync'):
            return
        user = self.env.user
        Warehouse, Location = self.env['stock.warehouse'], self.env['stock.location']
        for record in self:
            if record.bn_location_locked:
                raise UserError(_('The transfer of %s exists: change its Source Location on the transfer.')
                                % record.display_name)
            warehouse = Warehouse.browse(vals['warehouse_id']) if vals.get('warehouse_id') else record.warehouse_id
            if vals.get('warehouse_id') and warehouse not in self._bn_user_warehouses(user, warehouse.sudo().company_id):
                raise UserError(_('%s is not a warehouse of your Branches / Sites.') % warehouse.sudo().display_name)
            if vals.get('source_location_id'):
                source = Location.browse(vals['source_location_id'])
                if source.id not in self._bn_user_locations(user, warehouse).ids:
                    raise UserError(_('%(location)s is not a stock location of %(warehouse)s you may use.') % {
                        'location': source.sudo().display_name, 'warehouse': warehouse.sudo().display_name})

    @api.model_create_multi
    def create(self, vals_list):
        if not (self.env.su or self.env.context.get('bn_location_sync')):
            for vals in vals_list:
                if vals.get('warehouse_id') or vals.get('source_location_id'):
                    self.browse()._bn_check_choice_new(vals)
        return super().create(vals_list)

    def _bn_check_choice_new(self, vals):
        user = self.env.user
        warehouse = self.env['stock.warehouse'].browse(vals.get('warehouse_id'))
        if warehouse and warehouse not in self._bn_user_warehouses(user, warehouse.sudo().company_id):
            raise UserError(_('%s is not a warehouse of your Branches / Sites.') % warehouse.sudo().display_name)
        if vals.get('source_location_id'):
            source = self.env['stock.location'].browse(vals['source_location_id'])
            if not warehouse:
                warehouse = source.sudo().warehouse_id.sudo(False)
            if source.id not in self._bn_user_locations(user, warehouse).ids:
                raise UserError(_('%s is not a stock location you may use.') % source.sudo().display_name)

    def write(self, vals):
        if ('warehouse_id' in vals or 'source_location_id' in vals) and self:
            changed = self.filtered(lambda r: (
                'warehouse_id' in vals and r.warehouse_id.id != (vals['warehouse_id'] or False)) or (
                'source_location_id' in vals and r.source_location_id.id != (vals['source_location_id'] or False)))
            if changed:
                changed._bn_check_choice(vals)
        return super().write(vals)

    # --- use -------------------------------------------------------------------
    def _bn_route(self, needs=None):
        """(operation type, source, destination) of the delivery: the program's
        operation type of the document's Warehouse, from its Source Location. No
        Warehouse: the branch warehouse holding the goods, its default source."""
        self.ensure_one()
        source = self.source_location_id.sudo()
        warehouse = source.warehouse_id or self.warehouse_id.sudo()
        if source and warehouse:
            picking_type = warehouse._program_type(self._bn_location_program)
            destination = picking_type.sudo().default_location_dest_id or self.env.ref('stock.stock_location_customers')
            return picking_type, source.sudo(False), destination
        return self.env['stock.warehouse']._program_route(
            self._bn_location_program, self._bn_location_needs() if needs is None else needs,
            branch=self._bn_location_branch(), user=self._bn_location_user())

    def _bn_on_hand(self, product):
        """On hand of ``product`` where the goods leave from: the Source Location
        (sub-locations included); none chosen, the branch's warehouses."""
        self.ensure_one()
        product = product.sudo()
        if not product or product.type != 'product':
            return 0.0
        if self.source_location_id:
            return product.with_context(location=self.source_location_id.ids).qty_available
        branch = self._bn_location_branch()
        warehouses = self.env['stock.warehouse'].sudo()._branch_warehouses(branch) if branch else False
        if warehouses:
            return product.with_context(warehouse=warehouses.ids).qty_available
        return self.env['stock.warehouse']._on_hand_for_branch(product, branch)

    def _bn_follow_picking(self, picking):
        """The storekeeper changed the Source Location of the document's transfer:
        the document shows where the goods really leave from."""
        source = picking.location_id
        if source.usage != 'internal':
            return
        for record in self.sudo().with_context(bn_location_sync=True):
            if record.source_location_id != source:
                record.write({'warehouse_id': source.warehouse_id.id or record.warehouse_id.id,
                              'source_location_id': source.id})
