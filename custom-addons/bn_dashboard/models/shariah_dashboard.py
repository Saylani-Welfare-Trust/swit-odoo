# -*- coding: utf-8 -*-
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

SHARIAH_GROUP = 'bn_dashboard.group_shariah_dashboard_user'
INFLOW_FIELDS = ('pos_donation_amount', 'api_donation_amount', 'dik_amount')
OUTFLOW_FIELDS = ('po_amount', 'welfare_amount', 'microfinance_amount', 'expense_amount')


class ShariahDashboard(models.AbstractModel):
    """Shared data provider for Segment and Location fund dashboards."""
    _name = 'shariah.dashboard'
    _description = 'Shariah Fund Dashboard'

    @api.model
    def _check_access(self):
        if not (self.env.su or self.env.user.has_group(SHARIAH_GROUP)
                or self.env.user.has_group('base.group_system')):
            raise AccessError(_("You are not allowed to see the Shariah Fund Dashboard."))

    @api.model
    def _plan_domain(self, plan_name):
        if plan_name not in ('Segment', 'Location'):
            raise AccessError(_("Invalid analytic plan for this dashboard."))
        return [('plan_id.name', '=', plan_name)]

    @api.model
    def _allowed_segments(self):
        allowed = self.env.user.sudo().shariah_analytic_ids
        if not allowed:
            return False
        return self.env['account.analytic.account'].sudo().search(
            [('id', 'child_of', allowed.ids)])

    @api.model
    def get_segments(self, plan_name='Segment'):
        """Return analytic accounts in the requested plan for the optional selector."""
        self._check_access()
        Account = self.env['account.analytic.account'].sudo()
        accounts = Account.search(self._plan_domain(plan_name), order='name')
        allowed = self._allowed_segments() if plan_name == 'Segment' else False
        if allowed is not False:
            accounts &= allowed
        return [{'id': a.id, 'name': a.display_name, 'parent_id': a.parent_id.id or False}
                for a in accounts]

    @api.model
    def get_dashboard_data(self, date_from=False, date_to=False, analytic_id=False,
                           plan_name='Segment'):
        self._check_access()
        Law = self.env['shariah.law'].sudo()
        Transfer = self.env['shariah.transfer'].sudo()
        Account = self.env['account.analytic.account'].sudo()
        plan_domain = self._plan_domain(plan_name)
        today = fields.Date.context_today(self)
        date_from = fields.Date.to_date(date_from) or False
        date_to = fields.Date.to_date(date_to) or False
        date_domain = ([('date', '>=', date_from)] if date_from else []) + (
            [('date', '<=', date_to)] if date_to else [])

        plan_accounts = Account.search(plan_domain)
        allowed = self._allowed_segments() if plan_name == 'Segment' else False
        if allowed is not False:
            plan_accounts &= allowed

        if analytic_id:
            selected = Account.browse(int(analytic_id)).exists()
            if not selected or selected not in plan_accounts:
                raise AccessError(_("You are not allowed to view this analytic account."))
            accounts = Account.search([('id', 'child_of', selected.id)])
            accounts &= plan_accounts
        else:
            accounts = plan_accounts

        account_ids = accounts.ids
        law_domain = [('analytic_account_id', 'in', account_ids)] + date_domain
        aggregates = ['%s:sum' % name for name in INFLOW_FIELDS + OUTFLOW_FIELDS]
        grouped = Law._read_group(law_domain, [], aggregates)
        raw_totals = dict(zip(INFLOW_FIELDS + OUTFLOW_FIELDS, grouped[0] if grouped else []))
        raw_totals = {key: value or 0.0 for key, value in raw_totals.items()}
        pos, api_amount, dik = (raw_totals[k] for k in INFLOW_FIELDS)
        po, welfare, micro, expense = (abs(raw_totals[k]) for k in OUTFLOW_FIELDS)

        transfer_domain = [('state', '=', 'posted')] + date_domain
        if account_ids:
            transfer_domain += ['|', ('source_analytic_account_id', 'in', account_ids),
                                ('destination_analytic_account_id', 'in', account_ids)]
        else:
            transfer_domain += [('id', '=', 0)]
        transfers = Transfer.search(transfer_domain)
        account_set = Account.browse(account_ids)
        transfer_in = sum(transfers.filtered(
            lambda t: t.destination_analytic_account_id in account_set
            and t.source_analytic_account_id not in account_set).mapped('amount'))
        transfer_out = sum(transfers.filtered(
            lambda t: t.source_analytic_account_id in account_set
            and t.destination_analytic_account_id not in account_set).mapped('amount'))

        # Latest closing balance for each analytic account up to the selected end date.
        Law.flush_model(['analytic_account_id', 'date', 'closing_balance'])
        where = ['analytic_account_id = ANY(%s)']
        params = [account_ids or [0]]
        if date_to:
            where.append('date <= %s')
            params.append(date_to)
        self.env.cr.execute("""
            SELECT DISTINCT ON (analytic_account_id) analytic_account_id, closing_balance
              FROM shariah_law
             WHERE %s
          ORDER BY analytic_account_id, date DESC, id DESC
        """ % ' AND '.join(where), params)
        latest = {account_id: (balance or 0.0)
                  for account_id, balance in self.env.cr.fetchall()}
        total_closing = sum(latest.values())

        # Monthly trend for the requested plan/subtree.
        first_this_month = today.replace(day=1)
        start = first_this_month - relativedelta(months=11)
        monthly = Law._read_group(
            [('analytic_account_id', 'in', account_ids)] +
            [('date', '>=', start), ('date', '<=', today)],
            ['date:month'], aggregates)
        by_month = {month: values for month, *values in monthly}
        trend = []
        for i in range(12):
            month = start + relativedelta(months=i)
            values = dict(zip(INFLOW_FIELDS + OUTFLOW_FIELDS,
                              by_month.get(month) or [0.0] * len(aggregates)))
            trend.append({
                'label': month.strftime('%b %y'),
                'inflow': sum(values[k] or 0.0 for k in INFLOW_FIELDS),
                'outflow': abs(sum(values[k] or 0.0 for k in OUTFLOW_FIELDS)),
            })

        per_account = Law._read_group(law_domain, ['analytic_account_id'], aggregates)
        flows = {account.id: dict(zip(INFLOW_FIELDS + OUTFLOW_FIELDS, values))
                 for account, *values in per_account if account}

        # Each node displays its own values plus all descendants, enabling accurate
        # parent totals and drill-down from Main Segment/Location to L2/L3/L4.
        nodes = []
        for account in accounts:
            descendant_ids = Account.search([
                ('id', 'child_of', account.id), ('id', 'in', account_ids)
            ]).ids
            inflow = outflow = closing = 0.0
            for descendant_id in descendant_ids:
                vals = flows.get(descendant_id, {})
                inflow += sum(vals.get(k) or 0.0 for k in INFLOW_FIELDS)
                outflow += abs(sum(vals.get(k) or 0.0 for k in OUTFLOW_FIELDS))
                closing += latest.get(descendant_id, 0.0)
            nodes.append({
                'id': account.id,
                'name': account.display_name,
                'parent_id': account.parent_id.id if account.parent_id in accounts else False,
                'inflow': inflow,
                'outflow': outflow,
                'closing_balance': closing,
            })
        nodes.sort(key=lambda row: row['name'].lower())

        return {
            'plan_name': plan_name,
            'kpis': {
                'total_closing': total_closing,
                'total_inflow': pos + api_amount + dik + transfer_in,
                'total_outflow': po + welfare + micro + expense + transfer_out,
            },
            'inflows': [
                {'label': _('POS'), 'amount': pos, 'color': '#007bff'},
                {'label': _('API / Wallet'), 'amount': api_amount, 'color': '#6f42c1'},
                {'label': _('DIK'), 'amount': dik, 'color': '#20c997'},
                {'label': _('Transfers In'), 'amount': transfer_in, 'color': '#17a2b8'},
            ],
            'outflows': [
                {'label': _('Purchase Orders'), 'amount': po, 'color': '#dc3545'},
                {'label': _('Welfare'), 'amount': welfare, 'color': '#fd7e14'},
                {'label': _('Microfinance'), 'amount': micro, 'color': '#ffc107'},
                {'label': _('Expenses'), 'amount': expense, 'color': '#6c757d'},
                {'label': _('Transfers Out'), 'amount': transfer_out, 'color': '#343a40'},
            ],
            'trend': trend,
            'segments': nodes,
            'recent_transfers': [{
                'id': t.id, 'date': fields.Date.to_string(t.date),
                'source': t.source_analytic_account_id.display_name,
                'destination': t.destination_analytic_account_id.display_name,
                'amount': t.amount,
            } for t in transfers[:10]],
        }
