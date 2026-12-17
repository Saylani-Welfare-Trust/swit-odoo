# -*- coding: utf-8 -*-
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)


class BnManagementDashboard(models.AbstractModel):
    _name = 'bn.management.dashboard'
    _description = 'Management Dashboard (summary / launcher)'

    # Static registry of every dashboard this hub can surface.
    # 'count_model'/'count_domain' are optional: when given, a lightweight
    # search_count is used as the card KPI. Leave them out for dashboards
    # whose underlying model isn't a simple countable record set.
    # 'lines' (optional) replaces the single counter with a per-model
    # breakdown: each entry is (label, model_name, domain).
    _CARDS = [
        {'key': 'treasury', 'title': 'Treasury', 'icon': 'fa-bank', 'color': 'primary',
         'tag': 'treasury_dashboard', 'group': 'bn_dashboard.group_treasury_dashboard_user',
         'lines': [
             ('Cheques', 'pos.cheque', []),
             ('Direct Deposits', 'direct.deposit', []),
             ('Journal Transfers', 'journal.transfer', []),
         ]},
        {'key': 'balance_sheet', 'title': 'Balance Sheet', 'icon': 'fa-balance-scale', 'color': 'success',
         'tag': 'balance_sheet_dashboard', 'group': 'bn_dashboard.group_balance_sheet_dashboard_user'},
        {'key': 'profit_loss', 'title': 'Profit & Loss', 'icon': 'fa-line-chart', 'color': 'warning',
         'tag': 'profit_loss_dashboard', 'group': 'bn_dashboard.group_profit_loss_dashboard_user',
         'count_model': 'account.move', 'count_domain': [('state', '=', 'posted')]},
        {'key': 'donation_box', 'title': 'Donation Box', 'icon': 'fa-archive', 'color': 'info',
         'tag': 'donation_box_dashboard', 'group': 'bn_dashboard.group_donation_box_dashboard_user'},
        {'key': 'donation_in_kind', 'title': 'Donation In Kind', 'icon': 'fa-gift', 'color': 'info',
         'tag': 'donation_dashboard', 'group': 'bn_dashboard.group_din_dashboard_user'},
        {'key': 'donation_inflow', 'title': 'Donation Inflows', 'icon': 'fa-exchange', 'color': 'info',
         'tag': 'donation_inflow_dashboard', 'group': 'bn_dashboard.group_donation_inflow_dashboard_user'},
        {'key': 'pos_order', 'title': 'POS Orders', 'icon': 'fa-shopping-cart', 'color': 'secondary',
         'tag': 'pos_order_menu', 'group': 'bn_dashboard.group_pos_order_dashboard_user',
         'count_model': 'pos.order', 'count_domain': []},
        {'key': 'profile_management', 'title': 'Profile Management', 'icon': 'fa-users', 'color': 'dark',
         'tag': 'profile_management_dashboard', 'group': 'bn_dashboard.group_profile_dashboard_user',
         'count_model': 'hr.employee', 'count_domain': []},
        {'key': 'livestock', 'title': 'Livestock', 'icon': 'fa-paw', 'color': 'success',
         'tag': 'livestock_dashboard', 'group': 'bn_dashboard.group_livestock_dashboard_user'},
        {'key': 'shariah', 'title': 'Shariah Law', 'icon': 'fa-balance-scale', 'color': 'primary',
         'tag': 'shariah_dashboard', 'group': 'bn_dashboard.group_shariah_dashboard_user'},
    ]

    @api.model
    def _model_summary(self, model_name, domain=None, state_field=None):
        """Return reliable count/amount totals using Odoo's _read_group API."""
        domain = domain or []
        if not model_name or model_name not in self.env:
            return {'count': 0, 'amount': 0.0, 'states': []}

        Model = self.env[model_name].sudo()
        if not Model.check_access_rights('read', raise_exception=False):
            return {'count': 0, 'amount': 0.0, 'states': []}

        amount_field = next(
            (name for name in ('amount', 'amount_total', 'total_amount') if name in Model._fields),
            None,
        )
        actual_state = state_field if state_field in Model._fields else None
        if not actual_state:
            actual_state = next((name for name in ('state', 'status') if name in Model._fields), None)

        aggregates = ['__count']
        if amount_field:
            aggregates.append(f'{amount_field}:sum')
        groupby = [actual_state] if actual_state else []

        try:
            groups = Model._read_group(domain, groupby, aggregates)
        except Exception:
            return {'count': 0, 'amount': 0.0, 'states': []}

        total_count = 0
        total_amount = 0.0
        states = []
        for group in groups:
            if actual_state:
                state_value, count = group[0], group[1]
                amount = (group[2] or 0.0) if amount_field else 0.0
                state_label = dict(Model._fields[actual_state].selection).get(state_value, state_value) if Model._fields[actual_state].type == 'selection' else str(state_value or 'Undefined')
                states.append({'label': state_label or 'Undefined', 'count': count, 'amount': amount})
            else:
                count = group[0]
                amount = (group[1] or 0.0) if amount_field else 0.0
            total_count += count
            total_amount += amount

        return {'count': total_count, 'amount': total_amount, 'states': states}

    @api.model
    def get_cards(self):
        """Return cards visible to the current user, with consistent KPIs."""
        user = self.env.user
        cards = []
        for card in self._CARDS:
            if not user.has_group(card['group']):
                continue

            lines = None
            summary = {'count': 0, 'amount': 0.0, 'states': []}
            if card.get('lines'):
                lines = []
                for label, model_name, domain in card['lines']:
                    # Treasury's transfer model uses `status`; the others use `state`.
                    state_field = 'status' if model_name == 'journal.transfer' else 'state'
                    data = self._model_summary(model_name, domain, state_field)
                    lines.append({
                        'label': label,
                        'count': data['count'],
                        'amount': data['amount'],
                        'states': data['states'],
                    })
            elif card['key'] == 'shariah':
                # Shariah Law is a ledger-style model. Its closing balance must
                # come from the dashboard's latest-per-segment calculation;
                # summing every historical closing_balance row would double count.
                try:
                    Law = self.env['shariah.law'].sudo()
                    ShariahDashboard = self.env['shariah.dashboard']
                    allowed_segments = ShariahDashboard._allowed_segments()
                    law_domain = (
                        [('analytic_account_id', 'in', allowed_segments.ids)]
                        if allowed_segments is not False else []
                    )
                    record_count = Law.search_count(law_domain)
                    figures = ShariahDashboard.get_dashboard_data()
                    kpis = figures.get('kpis', {})
                    summary = {
                        'count': record_count,
                        'amount': kpis.get('total_closing', 0.0) or 0.0,
                        'states': [],
                    }
                except Exception:
                    _logger.exception('Management Dashboard: unable to load Shariah Law summary')
                    summary = {'count': 0, 'amount': 0.0, 'states': []}
            elif card.get('count_model'):
                summary = self._model_summary(
                    card['count_model'], card.get('count_domain', [])
                )

            cards.append({
                'key': card['key'],
                'title': card['title'],
                'icon': card['icon'],
                'color': card['color'],
                'tag': card['tag'],
                'value': summary['count'],
                'amount': summary['amount'],
                'states': summary['states'],
                'lines': lines,
            })
        return cards
