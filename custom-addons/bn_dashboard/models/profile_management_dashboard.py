# -*- coding: utf-8 -*-
from odoo import api, models
import logging

_logger = logging.getLogger(__name__)

class ProfileManagementDashboard(models.AbstractModel):
    _name = 'profile.management.dashboard'
    _description = 'Profile Management Dashboard'

    # ------------------------------------------------------------------
    # Top 10 by partner, summed by PostgreSQL (no record loaded in Python)
    # ------------------------------------------------------------------
    @api.model
    def _partner_totals(self, model, domain, sql):
        """[(partner_id, amount, count)] of ``sql`` (``{ids}``: the records of
        ``domain``, record rules included)."""
        if not self.env[model].check_access_rights('read', raise_exception=False):
            return []   # a programme this user cannot see: its list stays empty, not the dashboard
        query = self.env[model]._search(domain)
        if query.is_empty():
            return []
        sub = query.subselect()
        self.env.cr.execute(sql.format(ids=sub.code), list(sub.params))
        return self.env.cr.fetchall()

    @api.model
    def _top_named(self, agg, limit=10):
        """{partner_id: [amount, count]} -> the ``limit`` largest, with names."""
        top = sorted(agg.items(), key=lambda item: item[1][0], reverse=True)[:limit]
        names = {p.id: p.name for p in self.env['res.partner'].sudo().browse([pid for pid, _v in top])}
        return [{'name': names.get(pid, ''), 'amount': value[0], 'count': value[1]} for pid, value in top]

    @api.model
    def _top_partners(self, model, domain, sql):
        agg = {pid: [float(amount or 0.0), count] for pid, amount, count in self._partner_totals(model, domain, sql)}
        return self._top_named(agg)

    @api.model
    def get_dashboard_data(self, date_from=None, date_to=None):
        try:
            return self._get_dashboard_data(date_from, date_to)
        except Exception as e:
            _logger.error(f"Dashboard Critical Error: {e}", exc_info=True)
            return {
                'kpi': {'registered': 0, 'draft': 0, 'rejected': 0, 'donors': 0, 'donees': 0, 'individuals': 0},
                'chart_regs': {'labels': [], 'data': []},
                'chart_cats': {'labels': [], 'data': []},
                'pos_top_donors': [], 'box_top_donors': [], 'home_top_donors': [], 
                'import_top_donors': [], 'online_top_donors': [], 'in_kind_top_donors': [],
                'welfare_top_donees': [], 'microfinance_top_donees': [], 'medical_top_donees': []
            }

    def _get_dashboard_data(self, date_from, date_to):
        domain = []
        if date_from: domain.append(('create_date', '>=', date_from + ' 00:00:00'))
        if date_to: domain.append(('create_date', '<=', date_to + ' 23:59:59'))

        Partner = self.env['res.partner']
        
        def safe_count(model, dom):
            try:
                return model.search_count(dom)
            except Exception as e:  # noqa: BLE001
                _logger.error("Profile dashboard: count of %s failed: %s", model._name, e)
                return 0

        # --- KPIs ---
        registered = safe_count(Partner, domain + [('state', '=', 'register')])
        draft = safe_count(Partner, domain + [('state', '=', 'draft')])
        rejected = safe_count(Partner, domain + [('state', '=', 'reject')])
        donors = safe_count(Partner, domain + [('category_id.name', 'ilike', 'Donor')])
        donees = safe_count(Partner, domain + [('category_id.name', 'ilike', 'Donee')])
        individuals = safe_count(Partner, domain + [('category_id.name', 'ilike', 'Individual')])

        # --- Charts ---
        regs_by_month = {}
        try:
            regs = Partner.read_group(domain, ['create_date'], ['create_date:month'])
            for r in regs:
                if r['create_date:month']: regs_by_month[r['create_date:month']] = r['create_date_count']
        except Exception as e:  # noqa: BLE001
            _logger.error("Profile dashboard: registrations by month failed: %s", e)

        cat_dist = {}
        try:
            cats = Partner.read_group(domain, ['category_id'], ['category_id'])
            for c in cats:
                if c['category_id']: cat_dist[c['category_id'][1]] = c['category_id_count']
        except Exception as e:  # noqa: BLE001
            _logger.error("Profile dashboard: tags by category failed: %s", e)

        # =========================================================================
        # HELPER: Dynamic Top 10 Aggregation (Scans fields automatically)
        # =========================================================================
        def get_top_orm(model_name, partner_fields, amount_fields, date_fields=['create_date', 'date', 'application_date']):
            if model_name not in self.env: return []
            Model = self.env[model_name]
            if not Model.check_access_rights('read', raise_exception=False): return []
            
            # Find Partner Field
            partner_field = next((f for f in partner_fields if f in Model._fields), None)
            if not partner_field:
                for f_name, f in Model._fields.items():
                    if f.type == 'many2one' and f.comodel_name == 'res.partner':
                        partner_field = f_name
                        break
            if not partner_field: return []
            
            # Find Amount Field
            amount_field = next((f for f in amount_fields if f in Model._fields), None)
            if not amount_field:
                for f_name, f in Model._fields.items():
                    if f.type in ['float', 'monetary'] and ('amount' in f_name or 'total' in f_name):
                        amount_field = f_name
                        break
                        
            # Find Date Field
            date_field = next((f for f in date_fields if f in Model._fields), None)
            
            # Build Domain
            dom = []
            if date_field:
                if date_from: dom.append((date_field, '>=', date_from + ' 00:00:00' if 'datetime' in Model._fields[date_field].type else date_from))
                if date_to: dom.append((date_field, '<=', date_to + ' 23:59:59' if 'datetime' in Model._fields[date_field].type else date_to))
                
            # Grouped in the database when the amount is stored; errors are logged, not hidden
            if amount_field and Model._fields[amount_field].store:
                try:
                    groups = Model._read_group(dom, [partner_field], [f'{amount_field}:sum', '__count'],
                                               order=f'{amount_field}:sum desc', limit=10)
                except Exception as e:  # noqa: BLE001 - one model must not stop the dashboard
                    _logger.error("Top 10 of %s failed: %s", model_name, e)
                    return []
                return [{'name': partner.name, 'amount': amount or 0.0, 'count': count}
                        for partner, amount, count in groups if partner]

            # Amount not stored (or none): add up every record in Python - no cap,
            # so the top 10 is right on a large database too
            try:
                agg = {}
                for rec in Model.search(dom):
                    partner = rec[partner_field]
                    if not partner:
                        continue
                    val = float(rec[amount_field] or 0.0) if amount_field else 0.0
                    entry = agg.setdefault(partner.id, {'name': partner.name, 'amount': 0.0, 'count': 0})
                    entry['amount'] += val
                    entry['count'] += 1
                return sorted(agg.values(), key=lambda x: x['amount'], reverse=True)[:10]
            except Exception as e:  # noqa: BLE001
                _logger.error("Top 10 of %s failed: %s", model_name, e)
                return []

        # =========================================================================
        # DONORS TOP 10
        # =========================================================================
        pos_top_donors = get_top_orm('pos.order', ['partner_id'], ['amount_total'], ['date_order'])
        
        box_top_donors = []
        if 'rider.collection' in self.env:
            box_dom = [('state', 'in', ['donation_submit', 'pending', 'paid'])]
            if date_from: box_dom.append(('date', '>=', date_from))
            if date_to: box_dom.append(('date', '<=', date_to))
            box_top_donors = self._top_partners('rider.collection', box_dom, """
                SELECT reg.donor_id, SUM(COALESCE(t.amount, 0)), COUNT(*)
                  FROM rider_collection t
                  JOIN donation_box_registration_installation reg ON reg.id = t.donation_box_registration_installation_id
                 WHERE reg.donor_id IS NOT NULL AND t.id IN ({ids})
                 GROUP BY 1""")

        home_top_donors = []
        if 'donation.home.service' in self.env:
            hs_dom = []
            if date_from: hs_dom.append(('create_date', '>=', date_from + ' 00:00:00'))
            if date_to: hs_dom.append(('create_date', '<=', date_to + ' 23:59:59'))
            home_top_donors = self._top_partners('donation.home.service', hs_dom, """
                SELECT t.donor_id, SUM(COALESCE(NULLIF(t.total_amount, 0), t.amount, 0)), COUNT(*)
                  FROM donation_home_service t
                 WHERE t.donor_id IS NOT NULL AND t.id IN ({ids})
                 GROUP BY 1""")

        import_top_donors = get_top_orm('donation', ['donor_id', 'partner_id'], ['amount', 'total_amount'])

        online_top_donors = []
        if 'api.donation' in self.env:
            on_dom = []
            if date_from: on_dom.append(('created_at', '>=', date_from + ' 00:00:00'))
            if date_to: on_dom.append(('created_at', '<=', date_to + ' 23:59:59'))
            # the amount is the text received: commas removed, not a number counts as 0
            online_top_donors = self._top_partners('api.donation', on_dom, """
                SELECT t.donor_id,
                       SUM(CASE WHEN replace(COALESCE(t.total_amount, '0'), ',', '')
                                     ~ '^\\s*[-+]?([0-9]+\\.?[0-9]*|\\.[0-9]+)([eE][-+]?[0-9]+)?\\s*$'
                                THEN replace(COALESCE(t.total_amount, '0'), ',', '')::numeric ELSE 0 END),
                       COUNT(*)
                  FROM api_donation t
                 WHERE t.donor_id IS NOT NULL AND t.id IN ({ids})
                 GROUP BY 1""")

        in_kind_top_donors = []
        if 'donation.in.kind' in self.env:
            ik_dom = []
            if date_from: ik_dom.append(('create_date', '>=', date_from + ' 00:00:00'))
            if date_to: ik_dom.append(('create_date', '<=', date_to + ' 23:59:59'))
            in_kind_top_donors = self._top_partners('donation.in.kind', ik_dom, """
                SELECT t.donor_id, SUM(COALESCE(v.value, 0)), COUNT(*)
                  FROM donation_in_kind t
                  LEFT JOIN (SELECT donation_in_kind_id, SUM(quantity * avg_price) AS value
                               FROM donation_in_kind_line GROUP BY 1) v ON v.donation_in_kind_id = t.id
                 WHERE t.donor_id IS NOT NULL AND t.id IN ({ids})
                 GROUP BY 1""")

        # =========================================================================
        # DONEES TOP 10
        # =========================================================================

        # 1. Welfare (one-time and recurring lines, by the donee of their welfare)
        welfare_top_donees = []
        if 'welfare.line' in self.env:
            wl_dom = []
            if date_from: wl_dom.append(('collection_date', '>=', date_from))
            if date_to: wl_dom.append(('collection_date', '<=', date_to))
            parts = [('welfare.line', 'welfare_line', 'total_amount')]
            if 'welfare.recurring.line' in self.env:
                parts.append(('welfare.recurring.line', 'welfare_recurring_line', 'amount'))
            agg = {}
            for model, table, amount in parts:
                for donee_id, total, count in self._partner_totals(model, wl_dom, f"""
                        SELECT w.donee_id, SUM(COALESCE(t.{amount}, 0)), COUNT(*)
                          FROM {table} t JOIN welfare w ON w.id = t.welfare_id
                         WHERE w.donee_id IS NOT NULL AND t.id IN ({{ids}})
                         GROUP BY 1"""):
                    entry = agg.setdefault(donee_id, [0.0, 0])
                    entry[0] += float(total or 0.0)
                    entry[1] += count
            welfare_top_donees = self._top_named(agg)

        # 2. Microfinance (Dynamic Model Finder)
        microfinance_top_donees = []
        micro_models = ['microfinance.application', 'microfinance.loan', 'microfinance.request', 'microfinance']
        for m in micro_models:
            if m in self.env:
                microfinance_top_donees = get_top_orm(m, ['donee_id', 'partner_id'], ['total_amount', 'loan_amount', 'amount', 'requested_amount'])
                if microfinance_top_donees: break

        # 3. Medical (Dynamic Model Finder)
        medical_top_donees = []
        med_models = ['medical.equipment', 'medical.equipment.request', 'medical.equipment.issue']
        for m in med_models:
            if m in self.env:
                medical_top_donees = get_top_orm(m, ['donee_id', 'partner_id'], ['total_amount', 'amount'])
                if medical_top_donees: break

        return {
            'kpi': {
                'registered': registered, 'draft': draft, 'rejected': rejected,
                'donors': donors, 'donees': donees, 'individuals': individuals,
            },
            'chart_regs': {'labels': list(regs_by_month.keys()), 'data': list(regs_by_month.values())},
            'chart_cats': {'labels': list(cat_dist.keys()), 'data': list(cat_dist.values())},
            'pos_top_donors': pos_top_donors,
            'box_top_donors': box_top_donors,
            'home_top_donors': home_top_donors,
            'import_top_donors': import_top_donors,
            'online_top_donors': online_top_donors,
            'in_kind_top_donors': in_kind_top_donors,
            'welfare_top_donees': welfare_top_donees,
            'microfinance_top_donees': microfinance_top_donees,
            'medical_top_donees': medical_top_donees,
        }

    @api.model
    def get_comparison_data(self, mode='month', period1=None, period2=None):
        """Return KPI counts for two periods so the dashboard can compare them."""
        import calendar
        from datetime import date

        def _parse_period(period_str, mode):
            if not period_str:
                return None, None
            try:
                if mode == 'month':
                    year, month = map(int, str(period_str).split('-'))
                    start = date(year, month, 1)
                    end = date(year, month, calendar.monthrange(year, month)[1])
                else:
                    year = int(period_str)
                    start = date(year, 1, 1)
                    end = date(year, 12, 31)
            except (ValueError, TypeError):
                return None, None
            return start.strftime('%Y-%m-%d'), end.strftime('%Y-%m-%d')

        p1_start, p1_end = _parse_period(period1, mode)
        p2_start, p2_end = _parse_period(period2, mode)

        empty = {
            'registered': 0, 'draft': 0, 'rejected': 0,
            'donors': 0, 'donees': 0, 'individuals': 0,
        }
        if not p1_start or not p2_start:
            return {'p1': empty, 'p2': empty, 'diffs': {}, 'mode': mode,
                    'period1': period1, 'period2': period2}

        Partner = self.env['res.partner']

        def _count_period(start, end):
            d = [
                ('create_date', '>=', start + ' 00:00:00'),
                ('create_date', '<=', end + ' 23:59:59'),
            ]
            return {
                'registered': Partner.search_count(d + [('state', '=', 'register')]),
                'draft': Partner.search_count(d + [('state', '=', 'draft')]),
                'rejected': Partner.search_count(d + [('state', '=', 'reject')]),
                'donors': Partner.search_count(d + [('category_id.name', 'ilike', 'Donor')]),
                'donees': Partner.search_count(d + [('category_id.name', 'ilike', 'Donee')]),
                'individuals': Partner.search_count(d + [('category_id.name', 'ilike', 'Individual')]),
            }

        p1 = _count_period(p1_start, p1_end)
        p2 = _count_period(p2_start, p2_end)

        diffs = {}
        for key in p1:
            v1 = p1[key]
            v2 = p2[key]
            diff = v2 - v1
            pct = 0.0
            if v1 > 0:
                pct = (diff / v1) * 100
            elif v2 > 0:
                pct = 100.0
            diffs[key] = {
                'diff': diff,
                'pct': pct,
                'is_positive': diff >= 0,
            }

        return {'p1': p1, 'p2': p2, 'diffs': diffs,
                'mode': mode, 'period1': period1, 'period2': period2}