from datetime import timedelta

from odoo import _, api, fields, models
from odoo.osv import expression

# where used goods go when a program has no operation type: given out
# (customers, beneficiaries) or consumed (kitchen, production)
USED_USAGES = ('customer', 'production')
# how far back the operation types used but in no program are looked for
UNASSIGNED_DAYS = 90


class PlanningProgram(models.Model):
    """What a plan is for (Welfare, Medical Equipment, Kitchen...). Its
    Avg. Used is read from the stock moves of its own operation types: what
    left the plan's location through them, wherever it went (beneficiaries,
    a transit location, production), less what came back."""
    _name = 'planning.program'
    _description = 'Planning Program'
    _order = 'sequence, name, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(help='Technical name (kept from the program list loaded with the module).')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    operation_type_ids = fields.Many2many(
        'stock.picking.type', 'planning_program_picking_type_rel', 'program_id', 'picking_type_id',
        string='Operation Types', domain="[('code', 'in', ('outgoing', 'internal', 'mrp_operation'))]",
        help="What the program gives out or consumes goes through these operation types. A type made for a "
             "program (Welfare Delivery, Medical Equipment...) counts in every warehouse: choosing it in one "
             "warehouse is enough. Empty: the goods given to customers or production count.")
    category_ids = fields.Many2many(
        'product.category', 'planning_program_category_rel', 'program_id', 'category_id',
        string='Product Categories',
        help='Only products of these categories (and their sub-categories) count. Empty: every product.')
    plan_count = fields.Integer('Plans', compute='_compute_plan_count')
    how_it_works = fields.Text(compute='_compute_how_it_works')
    setup_warning = fields.Char('Set-up', compute='_compute_setup_warning')
    unassigned_types = fields.Text(
        'Operation Types In No Program', compute='_compute_unassigned_types',
        help='Operation types that took goods out of a location in the last %s days and belong to no program: '
             'their goods count in no plan. Add each to the program it was for.' % UNASSIGNED_DAYS)

    _sql_constraints = [('code_unique', 'UNIQUE(code)', 'Each program code is used once.')]

    def _compute_plan_count(self):
        groups = self.env['monthly.planning']._read_group(
            [('program_id', 'in', self.ids), ('plan_kind', '=', 'location')], ['program_id'], ['__count'])
        counts = {program.id: count for program, count in groups}
        for program in self:
            program.plan_count = counts.get(program.id, 0)

    @api.depends('operation_type_ids', 'category_ids')
    def _compute_how_it_works(self):
        for program in self:
            if program.operation_type_ids:
                kinds = program._operation_kinds()
                what = ', '.join(sorted(set(
                    program.operation_type_ids.filtered(lambda t: t.program_type in kinds).mapped('name')
                    + program.operation_type_ids.filtered(lambda t: not t.program_type).mapped('display_name'))))
                text = _('Avg. Used = what left the location through %s (any destination), less returns.', what)
            else:
                text = _('Avg. Used = what the location gave to customers or production, less returns.')
            if program.category_ids:
                text += ' ' + _('Products of %s only.', ', '.join(program.category_ids.mapped('display_name')))
            program.how_it_works = text

    @api.depends('operation_type_ids')
    def _compute_setup_warning(self):
        for program in self:
            program.setup_warning = False if program.operation_type_ids else _(
                'No Operation Types: only what the locations gave to customers or production counts as used. '
                'Choose the operation types this program gives out or consumes through.')

    def _compute_unassigned_types(self):
        text = self._unassigned_types_text()
        for program in self:
            program.unassigned_types = text

    @api.model
    def _unassigned_types(self):
        """[(operation type, moves)] that took goods out of an internal
        location in the last days (to a customer, transit, production...) and
        belong to no active program, most used first."""
        programs = self.sudo().search([])
        exact = programs.operation_type_ids.filtered(lambda t: not t.program_type)
        kinds = set(programs.operation_type_ids.mapped('program_type')) - {False}
        since = fields.Datetime.now() - timedelta(days=UNASSIGNED_DAYS)
        groups = self.env['stock.move'].sudo()._read_group(
            [('state', '=', 'done'), ('date', '>=', since), ('picking_type_id', '!=', False),
             ('picking_type_id.code', 'in', ('outgoing', 'internal', 'mrp_operation')),
             ('location_id.usage', '=', 'internal'),
             ('location_dest_id.usage', 'not in', ('internal', 'inventory', 'view'))],
            ['picking_type_id'], ['__count'])
        found = [(picking_type, count) for picking_type, count in groups
                 if picking_type not in exact and not (picking_type.program_type and picking_type.program_type in kinds)]
        return sorted(found, key=lambda item: (-item[1], item[0].display_name or ''))

    @api.model
    def _unassigned_types_text(self):
        return '\n'.join('%s: %s' % (picking_type.display_name, _('%s move(s)', count))
                         for picking_type, count in self._unassigned_types()) or False

    def _operation_kinds(self):
        """The program kinds of the chosen types (Welfare Delivery...): those
        count in every warehouse."""
        return set(self.operation_type_ids.mapped('program_type')) - {False}

    def _move_domain(self, prefix=''):
        """Domain on stock.move (``prefix`` for a related move, e.g.
        'origin_returned_move_id.') of the moves of this program; [] = any."""
        self.ensure_one()
        domain = []
        kinds = self._operation_kinds()
        exact = self.operation_type_ids.filtered(lambda t: not t.program_type)
        if kinds or exact:
            parts = []
            if kinds:
                parts.append([(prefix + 'picking_type_id.program_type', 'in', sorted(kinds))])
            if exact:
                parts.append([(prefix + 'picking_type_id', 'in', exact.ids)])
            domain = expression.OR(parts)
        if self.category_ids:
            domain = expression.AND([domain, [('product_id.categ_id', 'child_of', self.category_ids.ids)]])
        return domain

    def action_view_plans(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Plans: %s', self.name), 'res_model': 'monthly.planning',
                'view_mode': 'tree,form', 'domain': [('program_id', '=', self.id)]}

    @api.model
    def _setup_default_types(self):
        """(data) The programs with a module of their own get its operation
        types, once: a program changed by hand is kept as it is."""
        mapping = {
            'welfare': ['welfare'], 'sadqa_jariya': ['sadqa_jariya'], 'medical_equipment': ['medical_equipment'],
            'microfinance': ['microfinance_delivery'], 'kitchen': ['kitchen'],
            'livestock': ['livestock', 'livestock_distribution'], 'qurbani': ['qurbani'],
            'direct_deposit': ['direct_deposit'], 'material_request': ['material_request'],
        }
        Type = self.env['stock.picking.type'].sudo().with_context(active_test=False)
        if 'program_type' not in Type._fields:
            return
        for program in self.sudo().with_context(active_test=False).search([('code', 'in', list(mapping))]):
            if not program.operation_type_ids:
                types = Type.search([('program_type', 'in', mapping[program.code])])
                if types:
                    program.operation_type_ids = types
