from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResUsers(models.Model):
    """What a user may see comes from one setting: their Branches / Sites (the
    Location tree: Province > City > Zone > Branch / Site), or All Branches /
    Sites (national). Their warehouses, locations, operation types and analytic
    accounts in scope are computed from it; every record rule reads these."""
    _inherit = 'res.users'

    allowed_product_category_ids = fields.Many2many('product.category', string="Allowed Categories")

    all_nodes = fields.Boolean(
        string='All Branches / Sites (Pakistan)',
        help="National access: every province, city, zone, branch and site "
             "(Administrators, Accounts, Audit, CFO).")
    all_nodes_by_role = fields.Boolean(
        string='All Branches / Sites from a Role', readonly=True,
        help="Set by a national role (Administrator, Accounts, Audit, CFO): removed with the role. "
             "Ticked by hand, All Branches / Sites stays until it is unticked.")
    allowed_node_ids = fields.Many2many(
        'account.analytic.account', 'res_users_allowed_node_rel', 'user_id', 'node_id',
        string='Allowed Branches / Sites',
        help="Any level of the Location tree: a province, city or zone gives everything under it.")
    node_scope_ids = fields.Many2many(
        'account.analytic.account', string='Branches / Sites in Scope', compute='_compute_node_scope',
        compute_sudo=True, help="The allowed nodes and everything under them.")
    node_warehouse_ids = fields.Many2many(
        'stock.warehouse', string='Warehouses (from Branches / Sites)', compute='_compute_node_scope',
        compute_sudo=True)
    node_location_ids = fields.Many2many(
        'stock.location', string='Locations (from Branches / Sites)', compute='_compute_node_scope',
        compute_sudo=True)
    node_picking_type_ids = fields.Many2many(
        'stock.picking.type', string='Operation Types (from Branches / Sites)', compute='_compute_node_scope',
        compute_sudo=True)

    # What the record rules use (every location, warehouse, branch and city rule).
    # National users get everything.
    scope_location_ids = fields.Many2many(
        'stock.location', string="Locations in Scope", compute='_compute_scope', compute_sudo=True,
        help="The locations of the user's Branches / Sites.")
    scope_warehouse_ids = fields.Many2many(
        'stock.warehouse', string="Warehouses in Scope", compute='_compute_scope', compute_sudo=True,
        help="The warehouses of the user's Branches / Sites.")
    scope_analytic_account_ids = fields.Many2many(
        'account.analytic.account', string="Analytic Accounts in Scope",
        compute='_compute_scope', compute_sudo=True,
        help="The user's Branches / Sites and everything under them: records without a location "
             "are matched on these.")

    # Program stock: the warehouses and source locations the user's program
    # documents (Welfare, Sadqa e Jariya, Direct Deposit, Donation Home Service,
    # Medical Equipment, Microfinance) take goods from. Set per user, independent
    # of the Branches / Sites; they are added to what the user may see.
    program_warehouse_ids = fields.Many2many(
        'stock.warehouse', 'res_users_program_warehouse_rel', 'user_id', 'warehouse_id',
        string='Program Allowed Warehouses',
        help="The warehouses this user's program documents may take goods from.")
    program_location_ids = fields.Many2many(
        'stock.location', 'res_users_program_location_rel', 'user_id', 'location_id',
        string='Program Allowed Source Locations', domain="[('usage', '=', 'internal')]",
        help="The stock locations (their sub-locations included) this user's program documents may "
             "take goods from, inside the Allowed Warehouses. None listed for a warehouse: all its stock locations.")
    program_default_warehouse_id = fields.Many2one(
        'stock.warehouse', string='Program Default Warehouse',
        help="The Warehouse a new program document starts with (one of the Allowed Warehouses).")
    program_default_location_id = fields.Many2one(
        'stock.location', string='Program Default Source Location', domain="[('usage', '=', 'internal')]",
        help="The Source Location a new program document starts with, when it is in its Warehouse.")

    @api.constrains('program_warehouse_ids', 'program_location_ids', 'program_default_warehouse_id',
                    'program_default_location_id')
    def _check_program_stock(self):
        for user in self.sudo():
            if user.program_default_warehouse_id and user.program_warehouse_ids \
                    and user.program_default_warehouse_id not in user.program_warehouse_ids:
                raise ValidationError(_('The Default Warehouse of %s must be one of their Allowed Warehouses.') % user.name)
            location = user.program_default_location_id
            listed = user.program_location_ids.filtered(lambda l: l.warehouse_id == location.warehouse_id)
            if location and listed and not any(location._child_of(other) for other in listed):
                raise ValidationError(_('The Default Source Location of %s must be one of their Allowed Source '
                                        'Locations.') % user.name)
            outside = user.program_location_ids.filtered(
                lambda l: user.program_warehouse_ids and l.warehouse_id not in user.program_warehouse_ids)
            if outside:
                raise ValidationError(_('%(locations)s of %(user)s are not in their Allowed Warehouses.') % {
                    'locations': ', '.join(outside.mapped('display_name')), 'user': user.name})

    def _program_unrestricted(self):
        """Administrators and Unrestricted Custom Access choose any warehouse and location."""
        self.ensure_one()
        user = self.sudo()
        return (user._is_superuser() or user.has_group('base.group_system')
                or user.has_group('bn_stock_location.stock_scope_unrestricted_group'))

    def _program_warehouses(self, company=None):
        """The warehouses the user's program documents may use (of ``company``)."""
        self.ensure_one()
        company = company or self.env.company
        Warehouse = self.env['stock.warehouse'].sudo()
        if self._program_unrestricted():
            warehouses = Warehouse.search([('company_id', '=', company.id)])
        else:
            warehouses = self.sudo().program_warehouse_ids.filtered(lambda w: w.company_id == company)
        return warehouses.sudo(False)

    def _program_locations(self, warehouse):
        """The internal locations of ``warehouse`` the user's program documents may
        take goods from (sub-locations of their Allowed Source Locations included)."""
        self.ensure_one()
        Location = self.env['stock.location'].sudo()
        if not warehouse or warehouse not in self._program_warehouses(warehouse.sudo().company_id):
            return Location.browse().sudo(False)
        domain = [('usage', '=', 'internal'), ('id', 'child_of', warehouse.sudo().view_location_id.id)]
        allowed = self.sudo().program_location_ids.filtered(lambda l: l.warehouse_id == warehouse.sudo())
        if allowed and not self._program_unrestricted():
            # none listed in this warehouse: every stock location of it
            domain.append(('id', 'child_of', allowed.ids))
        return Location.search(domain, order='complete_name').sudo(False)

    def _program_all_locations(self, company=None):
        """Every location the user's program documents may take goods from."""
        self.ensure_one()
        Location = self.env['stock.location']
        return Location.union(*[self._program_locations(w) for w in self._program_warehouses(company)]) \
            if self._program_warehouses(company) else Location

    @api.depends('all_nodes', 'allowed_node_ids')
    @api.depends_context('company')
    def _compute_node_scope(self):
        Account = self.env['account.analytic.account'].sudo()
        Warehouse = self.env['stock.warehouse'].sudo()
        Location = self.env['stock.location'].sudo()
        for user in self:
            if user.all_nodes:
                # national: the whole Location tree and every warehouse
                nodes = Account.search([('plan_id.name', '=', 'Location')])
                warehouses = Warehouse.search([])
            else:
                nodes = Account.search([('id', 'child_of', user.allowed_node_ids.ids)]) if user.allowed_node_ids else Account
                warehouses = Warehouse.search([('node_id', 'in', nodes.ids)]) if nodes else Warehouse
            user.node_scope_ids = nodes
            user.node_warehouse_ids = warehouses
            locations = Location.search([('id', 'child_of', warehouses.view_location_id.ids)]) if warehouses else Location
            if nodes:
                # locations outside any warehouse (e.g. Qurbani city / slaughter points): by their own tag
                tagged = Location.search([('warehouse_id', '=', False), ('analytic_account_id', 'in', nodes.ids)])
                if tagged:
                    locations |= Location.search([('id', 'child_of', tagged.ids)])
            user.node_location_ids = locations
            user.node_picking_type_ids = self.env['stock.picking.type'].sudo().search(
                [('warehouse_id', 'in', warehouses.ids)]) if warehouses else self.env['stock.picking.type']
            user._keep_own_companies('node_warehouse_ids', 'node_location_ids', 'node_picking_type_ids')

    def _keep_own_companies(self, *names):
        """Records of a company the user is not in are never theirs (the company
        rules hide them): left out, so that the user form can show these fields."""
        companies = self.sudo().company_ids
        for name in names:
            records = self[name]
            self[name] = records.filtered(lambda r: not r.company_id or r.company_id in companies)

    @api.depends('all_nodes', 'allowed_node_ids', 'program_warehouse_ids', 'program_location_ids')
    @api.depends_context('company')
    def _compute_scope(self):
        for user in self:
            if user.all_nodes:
                user.scope_location_ids = self.env['stock.location'].sudo().with_context(active_test=False).search(
                    [('usage', 'in', ('internal', 'view'))])
                user.scope_warehouse_ids = self.env['stock.warehouse'].sudo().with_context(active_test=False).search([])
                user.scope_analytic_account_ids = self.env['account.analytic.account'].sudo().with_context(
                    active_test=False).search([])
            else:
                # the Allowed Warehouses / Source Locations of program stock are seen too
                program_locations = user.program_location_ids
                if program_locations:
                    program_locations = self.env['stock.location'].sudo().with_context(active_test=False).search(
                        [('id', 'child_of', program_locations.ids)])
                user.scope_location_ids = user.node_location_ids | program_locations \
                    | user.program_warehouse_ids.view_location_id
                user.scope_warehouse_ids = user.node_warehouse_ids | user.program_warehouse_ids
                user.scope_analytic_account_ids = user.node_scope_ids
            user._keep_own_companies('scope_location_ids', 'scope_warehouse_ids')

    def _default_node(self):
        """The Branch / Site a new document of this user belongs to by default:
        their own branch (employee) when it is one of theirs, else their only
        Allowed Branch / Site; several and no own branch: none (chosen)."""
        self.ensure_one()
        user = self.sudo()
        Account = self.env['account.analytic.account']
        branch = user.employee_ids[:1].analytic_account_id
        if branch and (user.all_nodes or branch in user.node_scope_ids):
            return branch.sudo(False)
        if not user.all_nodes and len(user.allowed_node_ids) == 1:
            return user.allowed_node_ids.sudo(False)
        return Account

    @api.model
    def _scope_changed(self):
        """Record rule domains are cached per user, and the users' computed scope
        in the current transaction."""
        self.env.registry.clear_cache()
        self.env['res.users'].invalidate_model()

    def _grant_national(self):
        """Users of the national groups (Administrators, Accounts, Audit, CFO,
        Unrestricted Custom Access) get All Branches / Sites; a user who loses
        the last of them loses it again, unless it was ticked by hand."""
        users = self.sudo().filtered(lambda u: not u.share)
        if not users:
            return
        national = self.env['node.setup'].sudo()._national_users(users)
        granted = (national - national.filtered('all_nodes'))
        if granted:
            granted.write({'all_nodes': True, 'all_nodes_by_role': True})
        lost = (users - national).filtered('all_nodes_by_role')
        if lost:
            lost.write({'all_nodes': False, 'all_nodes_by_role': False})

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        users._grant_national()
        return users

    def write(self, vals):
        if 'all_nodes' in vals and 'all_nodes_by_role' not in vals:
            # ticked or unticked by hand: it no longer follows the roles
            vals = dict(vals, all_nodes_by_role=False)
        res = super().write(vals)
        if any(key == 'groups_id' or key.startswith('in_group_') or key.startswith('sel_groups_') for key in vals):
            self._grant_national()
        if {'all_nodes', 'allowed_node_ids', 'allowed_product_category_ids',
                'program_warehouse_ids', 'program_location_ids'} & set(vals):
            self._scope_changed()
        return res


class PosConfigNode(models.Model):
    _inherit = 'pos.config'

    # one warehouse per POS: its orders belong to the warehouse's Branch / Site
    node_id = fields.Many2one(related='warehouse_id.node_id', string='Branch / Site', store=True, index=True)
