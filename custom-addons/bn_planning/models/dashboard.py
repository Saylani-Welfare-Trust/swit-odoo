from datetime import timedelta

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .planning_line import COUNTED


class PlanningDashboard(models.TransientModel):
    """Planned vs actual per program and Branch / Site, lines overdue, the
    next 7 and 30 days, tentative lines apart, Qurbani read-only. Reads the
    plan lines the user may see (their Branches / Sites)."""
    _name = 'planning.dashboard'
    _description = 'Planning Dashboard'

    node_id = fields.Many2one('account.analytic.account', string='Branch / Site',
                              help='Empty: every Branch / Site you can see.')
    program_id = fields.Many2one('planning.program', string='Program')
    date_from = fields.Date('From', default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date('To', default=lambda self: fields.Date.context_today(self) + timedelta(days=30))

    overdue_count = fields.Integer(compute='_compute_cards')
    overdue_amount = fields.Float(compute='_compute_cards')
    next7_count = fields.Integer(compute='_compute_cards')
    next7_amount = fields.Float(compute='_compute_cards')
    next30_count = fields.Integer(compute='_compute_cards')
    next30_amount = fields.Float(compute='_compute_cards')
    tentative_count = fields.Integer(compute='_compute_cards')
    tentative_amount = fields.Float(compute='_compute_cards')
    unassigned_count = fields.Integer('Waiting for a plan', compute='_compute_cards')
    qurbani_count = fields.Integer('Qurbani bookings', compute='_compute_cards')
    has_qurbani = fields.Boolean(compute='_compute_cards')
    summary_html = fields.Html('Planned vs actual', compute='_compute_cards', sanitize=False)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)

    # ── domains ────────────────────────────────────────────────────────────
    def _base_domain(self):
        domain = []
        if self.node_id:
            domain.append(('node_id', '=', self.node_id.id))
        if self.program_id:
            domain.append(('program_id', '=', self.program_id.id))
        return domain

    def _card_domains(self):
        today = fields.Date.context_today(self)
        base = self._base_domain()
        return {
            'overdue': base + [('status', '=', 'planned'), ('date', '<', today)],
            'next7': base + [('status', '=', 'planned'), ('date', '>=', today),
                             ('date', '<=', today + timedelta(days=7))],
            'next30': base + [('status', '=', 'planned'), ('date', '>=', today),
                              ('date', '<=', today + timedelta(days=30))],
            'tentative': base + [('status', '=', 'tentative'), ('date', '>=', today)],
            'unassigned': base + [('plan_id', '=', False), ('status', 'in', COUNTED + ('tentative',)),
                                  ('date', '>=', today)],
        }

    @api.depends('node_id', 'program_id', 'date_from', 'date_to')
    def _compute_cards(self):
        Line = self.env['planning.line']
        for dash in self:
            for key, domain in dash._card_domains().items():
                groups = Line.read_group(domain, ['amount:sum'], [])
                count = Line.search_count(domain)
                setattr(dash, '%s_count' % key, count)
                if key != 'unassigned':
                    setattr(dash, '%s_amount' % key, groups[0]['amount'] if groups and groups[0]['amount'] else 0.0)
            dash.has_qurbani = 'qurbani.order' in self.env and self.env['qurbani.order'].check_access_rights(
                'read', raise_exception=False)
            dash.qurbani_count = self.env['qurbani.order'].search_count([]) if dash.has_qurbani else 0
            dash.summary_html = dash._summary_html()

    def _summary_html(self):
        """Per program and Branch / Site, over the dates: planned (frozen at
        approval), current, actual (done), variance."""
        Line = self.env['planning.line']
        domain = self._base_domain()
        if self.date_from:
            domain.append(('date', '>=', self.date_from))
        if self.date_to:
            domain.append(('date', '<=', self.date_to))
        groups = Line.read_group(domain, ['planned_amount:sum', 'counted_amount:sum', 'done_amount:sum',
                                          'variance_amount:sum'], ['program_id', 'node_id'], lazy=False)
        if not groups:
            return Markup('<p class="text-muted">%s</p>') % _('No plan lines in these dates.')
        currency = self.currency_id or self.env.company.currency_id

        def money(value):
            return escape(currency.format(value or 0.0) if hasattr(currency, 'format') else '%.2f' % (value or 0.0))

        rows = []
        for group in sorted(groups, key=lambda g: ((g['program_id'] or (0, ''))[1], (g['node_id'] or (0, ''))[1])):
            variance = group['variance_amount'] or 0.0
            rows.append(Markup(
                '<tr><td>%s</td><td>%s</td><td class="text-end">%s</td><td class="text-end">%s</td>'
                '<td class="text-end">%s</td><td class="text-end %s">%s</td></tr>') % (
                (group['program_id'] or (0, _('None')))[1], (group['node_id'] or (0, _('None')))[1],
                money(group['planned_amount']), money(group['counted_amount']), money(group['done_amount']),
                'text-danger' if variance > 0 else 'text-success' if variance < 0 else '', money(variance)))
        head = Markup('<thead><tr><th>%s</th><th>%s</th><th class="text-end">%s</th><th class="text-end">%s</th>'
                      '<th class="text-end">%s</th><th class="text-end">%s</th></tr></thead>') % (
            _('Program'), _('Branch / Site'), _('Planned (approved)'), _('Current'), _('Actual (done)'),
            _('Variance'))
        return Markup('<table class="table table-sm table-striped o_planning_summary">%s<tbody>%s</tbody></table>') % (
            head, Markup('').join(rows))

    # ── buttons ────────────────────────────────────────────────────────────
    def _open_lines(self, key, title):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': title, 'res_model': 'planning.line',
            'view_mode': 'tree,pivot,graph,form', 'domain': self._card_domains()[key],
            'context': {'create': False},
        }

    def action_open_overdue(self):
        return self._open_lines('overdue', _('Overdue lines'))

    def action_open_next7(self):
        return self._open_lines('next7', _('Next 7 days'))

    def action_open_next30(self):
        return self._open_lines('next30', _('Next 30 days'))

    def action_open_tentative(self):
        return self._open_lines('tentative', _('Tentative lines'))

    def action_open_unassigned(self):
        return self._open_lines('unassigned', _('Waiting for a plan'))

    def action_refresh(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'current', 'name': _('Planning Dashboard')}

    def action_open_qurbani(self):
        """Qurbani keeps its own planning: shown read-only."""
        self.ensure_one()
        if not self.has_qurbani:
            raise UserError(_('Qurbani is not installed, or you cannot see its bookings.'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Qurbani bookings (read-only)'), 'res_model': 'qurbani.order',
            'view_mode': 'tree,form', 'context': {'create': False, 'edit': False, 'delete': False},
        }
