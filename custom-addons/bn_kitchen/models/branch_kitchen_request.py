from odoo import _, api, models, fields
from odoo.exceptions import AccessError, UserError, ValidationError


month_selection = [
    ('jan', 'Januray'),
    ('feb', 'February'),
    ('mar', 'March'),
    ('apr', 'April'),
    ('may', 'May'),
    ('jun', 'June'),
    ('jul', 'July'),
    ('aug', 'August'),
    ('sep', 'September'),
    ('oct', 'October'),
    ('nov', 'November'),
    ('dec', 'December'),
]

type_selection = [
    ('daily', 'Daily'),
    ('monthly', 'Monthly'),
]

state_selection = [
    ('draft', 'Draft'),
    ('approve', 'Approve'),
    ('done', 'Done'),
]


class BranchKitchenRequest(models.Model):
    _name = 'branch.kitchen.request'
    _description = "Branch Kitchen Request"
    _inherit = ['step.activity.mixin', 'mail.thread', 'mail.activity.mixin']


    branch_id = fields.Many2one('stock.location', string="Branch")
    # the kitchen that cooks for the branch (a location marked Is Kitchen Location; a
    # warehouse may hold several): ingredients from its warehouse's stock, dishes into it
    kitchen_location_id = fields.Many2one(
        'stock.location', string="Kitchen", domain="[('id', 'in', allowed_kitchen_location_ids)]",
        default=lambda self: self._default_kitchen_location(),
        help="The kitchen that produces this request (a location marked Is Kitchen Location of your "
             "Branches / Sites' warehouses).")
    allowed_kitchen_location_ids = fields.Many2many(
        'stock.location', compute='_compute_allowed_locations', string='Kitchen Choices')
    # a warehouse may keep its ingredients in several locations
    ingredient_location_id = fields.Many2one(
        'stock.location', string="Ingredients From",
        compute='_compute_ingredient_location_id', store=True, readonly=False, precompute=True,
        domain="[('id', 'in', allowed_ingredient_location_ids)]",
        help="Where the ingredients are taken from: a stock location of the kitchen's warehouse "
             "(by default its main stock).")
    allowed_ingredient_location_ids = fields.Many2many(
        'stock.location', compute='_compute_allowed_locations', string='Ingredient Location Choices')

    @api.model
    def _user_kitchens(self):
        """The kitchens of the user's Branches / Sites' warehouses."""
        # read as the user: the Branch / Site location rule keeps their own
        return self.env['stock.location']._role_locations('is_kitchen_location')

    @api.model
    def _default_kitchen_location(self):
        """The only kitchen of the user's warehouses (several: chosen on the request)."""
        kitchens = self._user_kitchens()
        return kitchens if len(kitchens) == 1 else self.env['stock.location']

    def _kitchen_stock_locations(self):
        self.ensure_one()
        warehouse = self.kitchen_location_id.sudo().warehouse_id
        if not warehouse:
            return self.env['stock.location']
        return self.env['stock.location'].sudo().search(
            [('usage', '=', 'internal'), ('warehouse_id', '=', warehouse.id),
             ('id', '!=', self.kitchen_location_id.id)], order='complete_name').sudo(False)

    @api.depends('kitchen_location_id')
    @api.depends_context('uid')
    def _compute_allowed_locations(self):
        kitchens = self._user_kitchens()
        for request in self:
            request.allowed_kitchen_location_ids = kitchens | request.kitchen_location_id
            request.allowed_ingredient_location_ids = request._kitchen_stock_locations()

    @api.depends('kitchen_location_id')
    def _compute_ingredient_location_id(self):
        for request in self:
            # kept while it is a location of the kitchen's warehouse
            if request.ingredient_location_id and request.ingredient_location_id in request._kitchen_stock_locations():
                continue
            request.ingredient_location_id = request.kitchen_location_id.sudo().warehouse_id.lot_stock_id.sudo(False)

    type = fields.Selection(selection=type_selection, string="Type")

    month = fields.Selection(selection=month_selection, string="Month")

    date = fields.Date('Date', default=fields.Date.context_today)

    name = fields.Char(related='branch_id.name', string="Name")
    year = fields.Char('Year', size=4)

    state = fields.Selection(selection=state_selection, string="State", default='draft')

    is_daily_request = fields.Boolean('Is daily Request')

    branch_kitchen_request_line_ids = fields.One2many('branch.kitchen.request.line', 'branch_kitchen_request_id', string="Branch Kitchen Request Line")
    daily_branch_kitchen_request_line_ids = fields.One2many('daily.branch.kitchen.request.line', 'branch_kitchen_request_id', string='Daily Branch Kitchen Request Lines')


    def action_approve(self):
        # the button is the group's: also refused over RPC
        if not self.env.su and not any(self.env.user.has_group(group) for group in ('bn_kitchen.kitchen_manager_group',)):
            raise AccessError(_('You are not allowed to do this action.'))
        if any(rec.state != 'draft' for rec in self):
            raise UserError(_('Only a draft kitchen request can be approved.'))
        self.state = 'approve'

    def action_manufacture(self):
        self.ensure_one()
        if self.state != 'approve':
            raise UserError(_('Only an approved kitchen request can be manufactured.'))
        Production = self.env['mrp.production']
        if not self.kitchen_location_id:
            raise UserError(_('Choose the Kitchen of %s.') % (self.name or self.branch_id.display_name))
        # the kitchen: ingredients from its warehouse's stock, dishes into it
        kitchen_loc = self.kitchen_location_id
        if not kitchen_loc.warehouse_id:
            raise UserError(_('The kitchen %s is not in a warehouse.') % kitchen_loc.display_name)
        # the request's Ingredients From location (a location of the kitchen's warehouse)
        warehouse_loc = self.ingredient_location_id or kitchen_loc.warehouse_id.lot_stock_id
        if warehouse_loc.warehouse_id != kitchen_loc.warehouse_id:
            raise UserError(_('The ingredients of %(kitchen)s come from its own warehouse, not %(location)s.',
                              kitchen=kitchen_loc.display_name, location=warehouse_loc.display_name))

        mo_ids = []

        for request_line in self.branch_kitchen_request_line_ids:
            for line in request_line.kitchen_menu_id.kitchen_menu_line_ids:
                bom = self.env['mrp.bom'].search([
                    '|',
                    ('product_id', '=', line.product_id.id),
                    ('product_tmpl_id', '=', line.product_id.product_tmpl_id.id),
                    ('company_id', '=', self.env.company.id),
                ], order='sequence, product_id', limit=1)
                
                if not bom:
                    raise ValidationError(f"No BOM found for {line.product_id.display_name}")
                
                mo = Production.create({
                    'product_id': line.product_id.id,
                    'product_qty': line.quantity,
                    'product_uom_id': line.product_id.uom_id.id,
                    'bom_id': bom.id,
                    # the Kitchen Production operation type of the stock's warehouse
                    'picking_type_id': self.env['stock.warehouse']._get_program_type('kitchen', warehouse_loc).id,
                    'location_src_id': warehouse_loc.id,
                    'location_dest_id': kitchen_loc.id,
                    'origin': f"Kitchen Request {self.id}",
                })

                # confirm and reserve components
                mo.action_confirm()

                mo_ids.append(mo.id)

        self.state = 'done'