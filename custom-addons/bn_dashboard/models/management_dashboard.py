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

        # as the user: their Branch / Site rules limit the totals
        Model = self.env[model_name]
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
    def _safe_dashboard_data(self, model_name, method_name, args=None):
        """Call an existing dashboard data method without hiding the failure in logs."""
        try:
            return getattr(self.env[model_name], method_name)(*(args or []))
        except Exception:
            _logger.exception('Management Dashboard: %s.%s failed', model_name, method_name)
            return {}

    @api.model
    def _money(self, value):
        return 'Rs. %s' % format(float(value or 0.0), ',.2f')

    @api.model
    def get_cards(self):
        """Return management cards using the same KPI sources as each dashboard."""
        user = self.env.user
        cards = []

        for card in self._CARDS:
            if not user.has_group(card['group']):
                continue

            metrics = []
            if card['key'] == 'treasury':
                for label, model_name, domain in card['lines']:
                    state_field = 'status' if model_name == 'journal.transfer' else 'state'
                    data = self._model_summary(model_name, domain, state_field)
                    metrics.append({'label': label, 'count': data['count'],
                                    'amount': self._money(data['amount'])})

            elif card['key'] == 'balance_sheet':
                data = self._safe_dashboard_data('bn.balance.sheet.dashboard', 'get_report_data')
                report = data.get('data') or {}
                metrics = [
                    {'label': 'Total Assets', 'value': report.get('total_assets', 'Rs. 0.00')},
                    {'label': 'Total Liabilities', 'value': report.get('total_liability', 'Rs. 0.00')},
                    {'label': 'Total Equity', 'value': report.get('total_equity', 'Rs. 0.00')},
                    {'label': 'Net Profit', 'value': report.get('total_earnings', 'Rs. 0.00')},
                ]

            elif card['key'] == 'profit_loss':
                data = self._safe_dashboard_data('profit.loss.dashboard', 'get_dashboard_data')
                income = float(data.get('total_income') or 0.0)
                expense = float(data.get('total_expense') or 0.0)
                profit = float(data.get('net_profit') or income - expense)
                margin = (profit / income * 100.0) if income else 0.0
                metrics = [
                    {'label': 'Total Income', 'value': self._money(income)},
                    {'label': 'Total Expenses', 'value': self._money(expense)},
                    {'label': 'Net Profit', 'value': self._money(profit)},
                    {'label': 'Profit Margin', 'value': '%.1f %%' % margin},
                ]

            elif card['key'] == 'donation_box':
                data = self._safe_dashboard_data('donation.box.dashboard', 'get_dashboard_data')
                kpi = data.get('kpi') or {}
                metrics = [
                    {'label': 'Total Collection', 'value': self._money(
                        float(str(kpi.get('total_collection') or '0').replace(',', '')))},
                    {'label': 'Available Boxes', 'value': kpi.get('available', 0)},
                    {'label': 'Not Collected', 'value': kpi.get('not_collected_count', 0)},
                ]

            elif card['key'] == 'donation_in_kind':
                data = self._safe_dashboard_data('donation.in.kind', 'get_din_dashboard_data')
                kpi = data.get('kpi') or {}
                metrics = [
                    {'label': 'Total Records', 'value': kpi.get('total_records', 0)},
                    {'label': 'Total Quantity', 'value': kpi.get('total_quantity', '0')},
                    {'label': 'Total Value', 'value': kpi.get('total_value', 'Rs. 0.00')},
                ]

            elif card['key'] == 'donation_inflow':
                data = self._safe_dashboard_data('donation.inflow.dashboard', 'get_dashboard_data')
                kpi = data.get('kpi') or {}
                metrics = [
                    {'label': 'Total Amount', 'value': kpi.get('total_amount', 'Rs. 0.00')},
                    {'label': 'Total Records', 'value': kpi.get('total_records', 0)},
                ]

            elif card['key'] == 'profile_management':
                data = self._safe_dashboard_data('profile.management.dashboard', 'get_dashboard_data')
                kpi = data.get('kpi') or {}
                metrics = [
                    {'label': 'Registered', 'value': kpi.get('registered', 0)},
                    {'label': 'Drafts', 'value': kpi.get('draft', 0)},
                    {'label': 'Rejected', 'value': kpi.get('rejected', 0)},
                    {'label': 'Donors', 'value': kpi.get('donors', 0)},
                    {'label': 'Donees', 'value': kpi.get('donees', 0)},
                ]

            elif card['key'] == 'livestock':
                data = self._safe_dashboard_data('livestock.dashboard', 'get_dashboard_data')
                state_counts = {row.get('key'): row.get('count', 0)
                                for row in data.get('state_chart', [])}
                metrics = [
                    {'label': 'Draft', 'value': state_counts.get('not_received', 0)},
                    {'label': 'Slaughter', 'value': state_counts.get('slaughtered', 0)},
                    {'label': 'Cutting', 'value': state_counts.get('cutting', 0)},
                    {'label': 'Split', 'value': state_counts.get('material_request', 0)},
                    {'label': 'Done', 'value': state_counts.get('done', 0)},
                ]

            elif card['key'] == 'shariah':
                data = self._safe_dashboard_data('shariah.dashboard', 'get_dashboard_data')
                kpi = data.get('kpis') or {}
                metrics = [
                    {'label': 'Total Closing Balance', 'value': self._money(kpi.get('total_closing'))},
                    {'label': 'Total Inflows', 'value': self._money(kpi.get('total_inflow'))},
                    {'label': 'Total Outflows', 'value': self._money(kpi.get('total_outflow'))},
                ]

            elif card.get('count_model'):
                summary = self._model_summary(card['count_model'], card.get('count_domain', []))
                metrics = [
                    {'label': 'Total Records', 'value': summary['count']},
                    {'label': 'Total Amount', 'value': self._money(summary['amount'])},
                ]

            cards.append({
                'key': card['key'], 'title': card['title'], 'icon': card['icon'],
                'color': card['color'], 'tag': card['tag'], 'metrics': metrics,
            })
        return cards
