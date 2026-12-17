# -*- coding: utf-8 -*-
from odoo import api, models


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
    def _count_amount(self, model_name, domain=None):
        """(count, amount) for a model, never raising: a missing model,
        renamed field or access error just yields zeros so one broken
        dependency can't take the whole hub down."""
        domain = domain or []
        if not model_name or model_name not in self.env:
            return 0, 0.0
        Model = self.env[model_name].sudo()
        try:
            count = Model.search_count(domain)
        except Exception:
            return 0, 0.0
        amount = 0.0
        for fname in ('amount', 'amount_total', 'total_amount'):
            if fname in Model._fields:
                try:
                    res = Model.read_group(domain, [f'{fname}:sum'], [])
                    amount = (res[0].get(f'{fname}_sum') or 0.0) if res else 0.0
                except Exception:
                    amount = 0.0
                break
        return count, amount

    @api.model
    def get_cards(self):
        """Cards the current user may see.

        Card visibility follows the same groups used by each dashboard's own
        menu item, so a user sees exactly the dashboards they already have
        access to. A card either shows a single KPI (count_model) or a
        per-model breakdown (lines): both are best-effort and never raise.
        """
        user = self.env.user
        cards = []
        for card in self._CARDS:
            if not user.has_group(card['group']):
                continue

            value = None
            lines = None

            if card.get('lines'):
                lines = []
                for label, model_name, domain in card['lines']:
                    count, amount = self._count_amount(model_name, domain)
                    lines.append({'label': label, 'count': count, 'amount': amount})
            elif card.get('count_model'):
                count, _amount = self._count_amount(
                    card['count_model'], card.get('count_domain', [])
                )
                value = count

            cards.append({
                'key': card['key'],
                'title': card['title'],
                'icon': card['icon'],
                'color': card['color'],
                'tag': card['tag'],
                'value': value,
                'lines': lines,
            })
        return cards
