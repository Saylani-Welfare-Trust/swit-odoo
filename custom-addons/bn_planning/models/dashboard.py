from collections import defaultdict
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.osv import expression

from .planning_line import COUNTED

STATE_COLORS = {
    'draft': '#6c757d',
    'submitted': '#0dcaf0',
    'manager': '#fd7e14',
    'approved': '#0d6efd',
    'done': '#198754',
    'closed': '#343a40',
}


class PlanningDashboard(models.AbstractModel):
    """Figures of the Planning Dashboard (an OWL screen, like the bn_dashboard
    dashboards). No records of its own: everything is read with the user's
    rights, so a Branch / Site user only counts their own plans and lines."""
    _name = 'planning.dashboard'
    _description = 'Planning Dashboard'

    # ── filters ────────────────────────────────────────────────────────────
    @api.model
    def get_filter_options(self):
        """Programs and the Location tree (Province › City › Branch / Site) the
        user may filter on. Names only, read as superuser; the figures keep
        their own record rules."""
        Account = self.env['account.analytic.account'].sudo()
        user = self.env.user.sudo()
        tree = Account.search([('plan_id.name', '=', 'Location')])
        # a single top node of the whole tree (Pakistan) is not a Province:
        # the Provinces are below it
        provinces = tree.filtered(lambda a: not a.parent_id)
        while len(provinces) == 1 and tree.filtered(lambda a: a.parent_id == provinces):
            top = provinces
            provinces = tree.filtered(lambda a: a.parent_id == top)
        if not user.all_nodes:
            scope = user.node_scope_ids
            ancestors = {int(x) for node in scope for x in (node.parent_path or '').split('/') if x}
            tree = tree.filtered(lambda a: a.id in ancestors or a in scope)
            provinces &= tree
        cities = tree.filtered(lambda a: a.parent_id in provinces)
        province_ids, city_ids = set(provinces.ids), set(cities.ids)
        branches = []
        for node in tree:
            path = [int(x) for x in (node.parent_path or '').split('/') if x][:-1]
            if node.id in province_ids or node.id in city_ids or not province_ids.intersection(path):
                continue
            city = next((x for x in path if x in city_ids), False)
            branches.append({'id': node.id, 'name': node.name, 'city_id': city})
        programs = self.env['planning.program'].search([])
        return {
            'programs': [{'id': p.id, 'name': p.name} for p in programs],
            'provinces': [{'id': p.id, 'name': p.name} for p in provinces.sorted('name')],
            'cities': [{'id': c.id, 'name': c.name, 'province_id': c.parent_id.id} for c in cities.sorted('name')],
            'branches': sorted(branches, key=lambda b: b['name'] or ''),
        }

    @api.model
    def _filters(self, filters):
        filters = dict(filters or {})
        today = fields.Date.context_today(self)
        date_from = fields.Date.to_date(filters.get('date_from') or False)
        date_to = fields.Date.to_date(filters.get('date_to') or False)
        location = filters.get('branch_id') or filters.get('city_id') or filters.get('province_id')
        return {
            'today': today,
            'date_from': date_from,
            'date_to': date_to,
            'program_id': int(filters['program_id']) if filters.get('program_id') else False,
            'location_id': int(location) if location else False,
            'plan_kind': filters.get('plan_kind') or False,
        }

    @api.model
    def _plan_domain(self, f, kind=None):
        """Plans whose dates overlap the filter dates."""
        domain = [('legacy', '=', False)]
        kind = kind or f['plan_kind']
        if kind:
            domain.append(('plan_kind', '=', kind))
        if f['program_id']:
            domain.append(('program_id', '=', f['program_id']))
        if f['location_id']:
            # a consolidated plan has no Branch / Site: it follows its location plans
            domain += ['|', ('node_id', 'child_of', f['location_id']),
                       ('location_plan_ids.node_id', 'child_of', f['location_id'])]
        if f['date_from']:
            domain.append(('to_date', '>=', f['date_from']))
        if f['date_to']:
            domain.append(('from_date', '<=', f['date_to']))
        return domain

    @api.model
    def _line_domain(self, f):
        domain = []
        if f['program_id']:
            domain.append(('program_id', '=', f['program_id']))
        if f['location_id']:
            domain.append(('node_id', 'child_of', f['location_id']))
        return domain

    # ── figures ────────────────────────────────────────────────────────────
    @api.model
    def get_dashboard_data(self, filters=None):
        f = self._filters(filters)
        return {
            'cards': self._cards(f),
            'by_program': self._by_program(f),
            'by_state': self._by_state(f),
            'transfers': self._transfers(f),
            'cash': self._cash(f),
            'top_locations': self._top_locations(f),
            'recent_plans': self._recent_plans(f),
            'currency': self._currency(),
        }

    @api.model
    def _currency(self):
        currency = self.env.company.currency_id
        return {'symbol': currency.symbol or '', 'position': currency.position or 'before'}

    @api.model
    def _cards(self, f):
        Plan = self.env['monthly.planning']
        Line = self.env['planning.line']
        today = f['today']
        base_line = self._line_domain(f)
        cash_dates = []
        if f['date_from']:
            cash_dates.append(('date', '>=', f['date_from']))
        if f['date_to']:
            cash_dates.append(('date', '<=', f['date_to']))
        plan_cards = [
            ('draft', _('Draft Location Plans'), 'fa-pencil', '#6c757d', 'location',
             [('state', '=', 'draft')]),
            ('manager', _('Waiting for the Manager'), 'fa-user', '#0dcaf0', 'consolidated',
             [('state', '=', 'submitted')]),
            ('hod', _('Waiting for the HOD'), 'fa-user-secret', '#fd7e14', 'consolidated',
             [('state', '=', 'manager')]),
            ('transfer', _('Approved, to Transfer'), 'fa-truck', '#0d6efd', 'location',
             [('state', '=', 'approved')]),
            ('done', _('Done / Closed'), 'fa-check', '#198754', 'location',
             [('state', 'in', ('done', 'closed'))]),
        ]
        cards = []
        for key, label, icon, color, kind, extra in plan_cards:
            domain = expression.AND([self._plan_domain(f, kind=kind), extra])
            cards.append({'key': key, 'label': label, 'icon': icon, 'color': color, 'model': 'monthly.planning',
                          'count': Plan.search_count(domain), 'domain': domain})
        line_cards = [
            ('overdue', _('Overdue Program Lines'), 'fa-exclamation-triangle', '#dc3545',
             [('status', '=', 'planned'), ('date', '<', today)]),
            ('next7', _('Due in the Next 7 Days'), 'fa-calendar', '#6f42c1',
             [('status', '=', 'planned'), ('date', '>=', today), ('date', '<=', today + timedelta(days=7))]),
            ('tentative', _('Tentative (not approved yet)'), 'fa-hourglass-half', '#ffc107',
             [('status', '=', 'tentative'), ('date', '>=', today)]),
        ]
        for key, label, icon, color, extra in line_cards:
            domain = base_line + extra
            cards.append({'key': key, 'label': label, 'icon': icon, 'color': color, 'model': 'planning.line',
                          'count': Line.search_count(domain), 'domain': domain})
        cash_domain = base_line + cash_dates + [('kind', '=', 'cash'), ('status', 'in', COUNTED)]
        totals = Line.read_group(cash_domain, ['cash_in:sum', 'cash_out:sum'], [])
        cash_in = (totals and totals[0]['cash_in']) or 0.0
        cash_out = (totals and totals[0]['cash_out']) or 0.0
        money = [
            ('cash_in', _('Cash In (forecast)'), 'fa-arrow-down', '#198754', cash_in),
            ('cash_out', _('Cash Out (forecast)'), 'fa-arrow-up', '#dc3545', cash_out),
            ('net', _('Net Cash'), 'fa-balance-scale', '#0d6efd', cash_in - cash_out),
        ]
        return {
            'plans': cards[:len(plan_cards)],
            'lines': cards[len(plan_cards):],
            'money': [{'key': key, 'label': label, 'icon': icon, 'color': color, 'amount': amount,
                       'model': 'planning.line', 'domain': cash_domain}
                      for key, label, icon, color, amount in money],
        }

    @api.model
    def _product_lines(self, f):
        """Location plan lines of the plans in the filters (user's rules)."""
        plans = self.env['monthly.planning'].search(self._plan_domain(f, kind='location'))
        return self.env['monthly.planning.product'].search([('plan_id', 'in', plans.ids)])

    @api.model
    def _by_program(self, f):
        """Requested, approved and transferred per program, valued at cost (the
        products have different units, so quantities cannot be added up)."""
        totals = defaultdict(lambda: [0.0, 0.0, 0.0])
        for line in self._product_lines(f):
            cost = line.product_id.standard_price
            row = totals[line.program_id.name or _('None')]
            row[0] += line.requested_qty * cost
            row[1] += line.approved_qty * cost
            row[2] += line.transferred_qty * cost
        labels = sorted(totals)
        return {
            'labels': labels,
            'requested': [round(totals[k][0], 2) for k in labels],
            'approved': [round(totals[k][1], 2) for k in labels],
            'transferred': [round(totals[k][2], 2) for k in labels],
        }

    @api.model
    def _by_state(self, f):
        Plan = self.env['monthly.planning']
        names = dict(Plan._fields['state']._description_selection(self.env))
        groups = Plan.read_group(self._plan_domain(f, kind='location'), ['state'], ['state'])
        return [{'state': g['state'], 'label': names.get(g['state'], g['state']), 'count': g['state_count'],
                 'color': STATE_COLORS.get(g['state'], '#adb5bd')} for g in groups]

    @api.model
    def _buckets(self, f):
        """Day buckets for up to two months, month buckets beyond."""
        start = f['date_from'] or (f['today'] - relativedelta(months=5)).replace(day=1)
        end = f['date_to'] or f['today']
        if end < start:
            return 'day', []
        if (end - start).days <= 62:
            return 'day', [start + timedelta(days=n) for n in range((end - start).days + 1)]
        months, cursor = [], start.replace(day=1)
        while cursor <= end:
            months.append(cursor)
            cursor += relativedelta(months=1)
        return 'month', months

    @api.model
    def _bucket_of(self, step, value):
        return value if step == 'day' else value.replace(day=1)

    @api.model
    def _bucket_label(self, step, value):
        return value.strftime('%d %b') if step == 'day' else value.strftime('%b %Y')

    @api.model
    def _transfers(self, f):
        """Value at cost of the goods transferred to the locations, per day or
        month. The moves are read as superuser, limited to the plan lines the
        user can see."""
        step, buckets = self._buckets(f)
        lines = self._product_lines(f)
        values = dict.fromkeys(buckets, 0.0)
        if lines and buckets:
            moves = self.env['stock.move'].sudo().search([
                ('planning_product_id', 'in', lines.ids), ('state', '=', 'done'),
                ('date', '>=', fields.Datetime.to_datetime(buckets[0])),
                ('date', '<', fields.Datetime.to_datetime(
                    buckets[-1] + (timedelta(days=1) if step == 'day' else relativedelta(months=1))))])
            for move in moves:
                key = self._bucket_of(step, fields.Date.context_today(self, move.date))
                if key in values:
                    values[key] += move.product_qty * move.product_id.standard_price
        return {'labels': [self._bucket_label(step, b) for b in buckets],
                'values': [round(values[b], 2) for b in buckets]}

    @api.model
    def _cash(self, f):
        """Cash forecast in / out per day or month (counted program lines)."""
        step, buckets = self._buckets(f)
        cash_in = dict.fromkeys(buckets, 0.0)
        cash_out = dict.fromkeys(buckets, 0.0)
        if buckets:
            domain = self._line_domain(f) + [
                ('kind', '=', 'cash'), ('status', 'in', COUNTED), ('date', '>=', buckets[0]),
                ('date', '<', buckets[-1] + (timedelta(days=1) if step == 'day' else relativedelta(months=1)))]
            groups = self.env['planning.line'].read_group(domain, ['cash_in:sum', 'cash_out:sum'], ['date:day'])
            for group in groups:
                day = group['__range']['date:day']['from'] if '__range' in group else False
                day = fields.Date.to_date(day[:10]) if day else False
                if not day:
                    continue
                key = self._bucket_of(step, day)
                if key in cash_in:
                    cash_in[key] += group['cash_in'] or 0.0
                    cash_out[key] += group['cash_out'] or 0.0
        return {'labels': [self._bucket_label(step, b) for b in buckets],
                'cash_in': [round(cash_in[b], 2) for b in buckets],
                'cash_out': [round(cash_out[b], 2) for b in buckets]}

    @api.model
    def _top_locations(self, f, limit=10):
        """Branches / Sites with the most still to transfer (at cost)."""
        rows = {}
        for line in self._product_lines(f):
            node = line.plan_id.node_id
            row = rows.setdefault(node.id, {'node_id': node.id, 'name': node.name or _('None'),
                                            'approved': 0.0, 'transferred': 0.0, 'remaining': 0.0, 'plans': set()})
            cost = line.product_id.standard_price
            row['approved'] += line.approved_qty * cost
            row['transferred'] += line.transferred_qty * cost
            row['remaining'] += line.remaining_qty * cost
            row['plans'].add(line.plan_id.id)
        result = sorted(rows.values(), key=lambda r: (-r['remaining'], r['name']))[:limit]
        for row in result:
            row['plan_ids'] = sorted(row.pop('plans'))
            row['progress'] = round(100.0 * row['transferred'] / row['approved'], 1) if row['approved'] else 0.0
            for key in ('approved', 'transferred', 'remaining'):
                row[key] = round(row[key], 2)
        return result

    @api.model
    def _recent_plans(self, f, limit=10):
        Plan = self.env['monthly.planning']
        names = dict(Plan._fields['state']._description_selection(self.env))
        kinds = dict(Plan._fields['plan_kind']._description_selection(self.env))
        result = []
        for plan in Plan.search(self._plan_domain(f), order='from_date desc, id desc', limit=limit):
            lines = plan.product_line_ids
            approved = sum(lines.mapped('approved_qty'))
            transferred = sum(lines.mapped('transferred_qty'))
            result.append({
                'id': plan.id,
                'name': plan.name or '',
                'kind': kinds.get(plan.plan_kind, ''),
                'program': plan.program_id.name or '',
                'node': plan.node_id.name or '',
                'from_date': fields.Date.to_string(plan.from_date) if plan.from_date else '',
                'state': plan.state,
                'state_label': names.get(plan.state, plan.state),
                'color': STATE_COLORS.get(plan.state, '#adb5bd'),
                'progress': round(100.0 * transferred / approved, 1) if approved else 0.0,
            })
        return result

    @api.model
    def default_dates(self):
        """This month, as the screen opens."""
        today = fields.Date.context_today(self)
        start = date(today.year, today.month, 1)
        return {'date_from': fields.Date.to_string(start),
                'date_to': fields.Date.to_string(start + relativedelta(months=1, days=-1))}
