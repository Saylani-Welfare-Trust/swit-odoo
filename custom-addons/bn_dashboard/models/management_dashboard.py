# -*- coding: utf-8 -*-
import logging
from odoo import api, models

_logger = logging.getLogger(__name__)


class BnManagementDashboard(models.AbstractModel):
    _name = 'bn.management.dashboard'
    _description = 'Management Dashboard (summary / launcher)'

    _GROUP_KEYS = {'livestock', 'donation_inflow', 'donation_in_kind', 'donation_box', 'pos_order'}
    # The order here is also the display order inside the Operational group.
    _CARDS = [
        {'key': 'livestock', 'title': 'Livestock', 'icon': 'fa-paw', 'color': 'success', 'tag': 'livestock_dashboard', 'group': 'bn_dashboard.group_livestock_dashboard_user'},
        {'key': 'donation_inflow', 'title': 'Online Donation', 'icon': 'fa-exchange', 'color': 'info', 'tag': 'donation_inflow_dashboard', 'group': 'bn_dashboard.group_donation_inflow_dashboard_user'},
        {'key': 'donation_in_kind', 'title': 'Donation In Kind', 'icon': 'fa-gift', 'color': 'info', 'tag': 'donation_dashboard', 'group': 'bn_dashboard.group_din_dashboard_user'},
        {'key': 'donation_box', 'title': 'Donation Box', 'icon': 'fa-archive', 'color': 'info', 'tag': 'donation_box_dashboard', 'group': 'bn_dashboard.group_donation_box_dashboard_user'},
        {'key': 'pos_order', 'title': 'POS Order Dashboard', 'icon': 'fa-shopping-cart', 'color': 'secondary', 'tag': 'pos_order_menu', 'group': 'bn_dashboard.group_pos_order_dashboard_user'},
        {'key': 'purchase', 'title': 'Purchase Dashboard', 'icon': 'fa-truck', 'color': 'warning', 'tag': 'purchase_dashboard', 'group': 'purchase.group_purchase_user'},
        {'key': 'treasury', 'title': 'Treasury', 'icon': 'fa-bank', 'color': 'primary', 'tag': 'treasury_dashboard', 'group': 'bn_dashboard.group_treasury_dashboard_user',
         'lines': [('Cheques', 'pos.cheque', []), ('Direct Deposits', 'direct.deposit', []), ('Journal Transfers', 'journal.transfer', [])]},
        {'key': 'balance_sheet', 'title': 'Balance Sheet', 'icon': 'fa-balance-scale', 'color': 'success', 'tag': 'balance_sheet_dashboard', 'group': 'bn_dashboard.group_balance_sheet_dashboard_user'},
        {'key': 'profit_loss', 'title': 'Profit & Loss', 'icon': 'fa-line-chart', 'color': 'warning', 'tag': 'profit_loss_dashboard', 'group': 'bn_dashboard.group_profit_loss_dashboard_user'},
        {'key': 'profile_management', 'title': 'Profile Management', 'icon': 'fa-users', 'color': 'dark', 'tag': 'profile_management_dashboard', 'group': 'bn_dashboard.group_profile_dashboard_user'},
        {'key': 'shariah', 'title': 'Shariah Law', 'icon': 'fa-balance-scale', 'color': 'primary', 'tag': 'shariah_dashboard', 'group': 'bn_dashboard.group_shariah_dashboard_user'},
    ]

    @api.model
    def _money(self, value):
        return 'Rs. %s' % format(float(value or 0.0), ',.2f')

    @api.model
    def _model_summary(self, model_name, domain=None, amount_field=None):
        if model_name not in self.env:
            return {'count': 0, 'amount': 0.0}
        Model = self.env[model_name]
        if not Model.check_access_rights('read', raise_exception=False):
            return {'count': 0, 'amount': 0.0}
        field = amount_field if amount_field in Model._fields else next(
            (f for f in ('amount', 'amount_total', 'total_amount') if f in Model._fields), None)
        aggregates = ['__count'] + ([field + ':sum'] if field else [])
        try:
            row = Model._read_group(domain or [], [], aggregates)[0]
            return {'count': row[0], 'amount': (row[1] or 0.0) if field else 0.0}
        except Exception:
            _logger.exception('Management Dashboard summary failed for %s', model_name)
            return {'count': 0, 'amount': 0.0}

    @api.model
    def _safe_call(self, model, method, args=None):
        try:
            return getattr(self.env[model], method)(*(args or []))
        except Exception:
            _logger.exception('Management Dashboard: %s.%s failed', model, method)
            return {}

    @api.model
    def get_filter_options(self):
        try:
            return self.env['pos.order'].get_location_hierarchy()
        except Exception:
            _logger.exception('Unable to load Management Dashboard segment filters')
            return {'segments_l1': [], 'segments_l2': [], 'segments_l3': [], 'segments_l4': []}

    @api.model
    def get_cards(self, date_from=None, date_to=None, segment_type=None,
                  segment_l1=None, segment_l2=None, segment_l3=None, segment_l4=None,
                  province_id=None, city_id=None, zone_id=None, location_id=None,
                  category_id=None, amount_min=None, amount_max=None, card_keys=None):
        user, cards = self.env.user, []
        segment_id = segment_l4 or segment_l3 or segment_l2 or segment_l1 or False
        for card in self._CARDS:
            if not user.has_group(card['group']):
                continue
            key, metrics = card['key'], []
            # The launcher first requests metadata only. KPI queries run only
            # when a user expands a specific card.
            if card_keys is not None and key not in card_keys:
                cards.append({'key': key, 'title': card['title'], 'icon': card['icon'], 'color': card['color'],
                              'tag': card['tag'], 'grouped': key in self._GROUP_KEYS, 'metrics': []})
                continue
            if key == 'treasury':
                for label, model_name, domain in card['lines']:
                    date_domain = list(domain)
                    TreasuryModel = self.env[model_name] if model_name in self.env else False
                    date_field = next((f for f in ('date', 'cheque_date', 'deposit_date', 'create_date') if TreasuryModel and f in TreasuryModel._fields), None)
                    if date_field and date_from: date_domain.append((date_field, '>=', date_from))
                    if date_field and date_to: date_domain.append((date_field, '<=', date_to + (' 23:59:59' if date_field == 'create_date' else '')))
                    summary = self._model_summary(model_name, date_domain)
                    metrics.append({'label': label, 'value': summary['count'], 'amount': self._money(summary['amount'])})
            elif key == 'balance_sheet':
                data = self._safe_call('bn.balance.sheet.dashboard', 'get_report_data')
                report = data.get('data') or {}
                metrics = [{'label': label, 'value': report.get(field, 'Rs. 0.00')} for label, field in
                           [('Total Assets', 'total_assets'), ('Total Liabilities', 'total_liability'), ('Total Equity', 'total_equity'), ('Net Profit', 'total_earnings')]]
            elif key == 'profit_loss':
                data = self._safe_call('profit.loss.dashboard', 'get_dashboard_data', [date_from, date_to])
                income, expense = float(data.get('total_income') or 0), float(data.get('total_expense') or 0)
                profit = float(data.get('net_profit') or income - expense)
                metrics = [{'label': 'Total Income', 'value': self._money(income)}, {'label': 'Total Expenses', 'value': self._money(expense)},
                           {'label': 'Net Profit', 'value': self._money(profit)}]
            elif key == 'livestock':
                data = self._safe_call(
                    'livestock.dashboard',
                    'get_dashboard_data',
                    [
                        date_from,
                        date_to,
                        False,
                        False,
                        False,
                        False,
                        segment_id,
                        segment_type,
                    ],
                )

                # Map the actual livestock state keys to dashboard labels.
                state_labels = [
                    ('Draft', 'not_received'),
                    ('Slaughter', 'slaughtered'),
                    ('Cutting', 'cutting'),
                    ('Split', 'material_request'),
                    ('Done', 'done'),
                ]

                state_data = {
                    row.get('key'): row
                    for row in data.get('state_chart', [])
                }

                metrics = []

                for label, state in state_labels:
                    row = state_data.get(state, {})

                    metrics.append({
                        'label': label,
                        'value': row.get('count', 0),
                        'amount': self._money(row.get('amount', 0.0)),
                    })

                # -------------------------------------------------
                # Livestock purchase history (existing calculation)
                # -------------------------------------------------
                move_domain = [
                    ('purchase_line_id', '!=', False),
                    ('state', '=', 'done'),
                    ('product_id.is_livestock', '=', True),
                ]

                if date_from:
                    move_domain.append(
                        ('date', '>=', date_from + ' 00:00:00')
                    )

                if date_to:
                    move_domain.append(
                        ('date', '<=', date_to + ' 23:59:59')
                    )

                if segment_id or segment_type:
                    segment_domain = []

                    if segment_id:
                        segment_domain.append(
                            ('id', 'child_of', int(segment_id))
                        )

                    if segment_type:
                        segment_domain.append(
                            ('name', 'ilike', '(%s)' % segment_type)
                        )

                    matching_segments = self.env[
                        'account.analytic.account'
                    ].sudo().search(segment_domain)

                    move_domain.append(
                        (
                            'product_id.product_tmpl_id.analytic_account_id',
                            'in',
                            matching_segments.ids,
                        )
                    )

                move = self._model_summary(
                    'stock.move',
                    move_domain,
                )

                Move = self.env['stock.move']
                qty = 0.0
                amount = 0.0

                if (
                    'stock.move' in self.env
                    and Move.check_access_rights('read', raise_exception=False)
                ):
                    try:
                        rows = Move.search(move_domain)

                        quantity_field = (
                            'quantity'
                            if 'quantity' in Move._fields
                            else 'product_uom_qty'
                        )

                        qty = sum(
                            getattr(record, quantity_field) or 0.0
                            for record in rows
                        )

                        amount = sum(
                            (
                                getattr(record, quantity_field) or 0.0
                            ) * (
                                record.purchase_line_id.price_unit or 0.0
                            )
                            for record in rows
                            if record.purchase_line_id
                        )

                    except Exception:
                        _logger.exception(
                            'Unable to calculate livestock purchase move history'
                        )

                metrics.extend([
                    {
                        'label': 'Purchase Quantity',
                        'value': qty,
                    },
                    {
                        'label': 'Purchase Amount',
                        'value': self._money(amount),
                    },
                    {
                        'label': 'Purchase History',
                        'value': move['count'],
                        'button': True,
                        'button_label': 'View Purchase History',
                        'action': {
                            'model': 'stock.move',
                            'domain': move_domain,
                            'name': 'Livestock Purchase Move History',
                        },
                    },
                ])
            elif key == 'donation_inflow':
                data = self._safe_call('donation.inflow.dashboard', 'get_dashboard_data', [date_from, date_to, segment_l1, segment_l2, segment_l3, segment_l4, segment_type])
                kpi = data.get('kpi') or {}
                direct_domain = []
                Direct = self.env['direct.deposit'] if 'direct.deposit' in self.env else False
                if Direct and 'date' in Direct._fields:
                    if date_from: direct_domain.append(('date', '>=', date_from))
                    if date_to: direct_domain.append(('date', '<=', date_to))
                direct = self._model_summary('direct.deposit', direct_domain)
                metrics = [
                    {'label': 'API Collection', 'value': kpi.get('api_amount', self._money(0)), 'amount': '%s records' % (kpi.get('api_records', 0))},
                    {'label': 'Wallet', 'value': kpi.get('file_amount', self._money(0)), 'amount': '%s records' % (kpi.get('file_records', 0))},
                    {'label': 'Direct Deposit', 'value': self._money(direct['amount']), 'amount': '%s records' % direct['count']},
                ]
            elif key == 'donation_in_kind':
                data = self._safe_call('donation.in.kind', 'get_din_dashboard_data', [date_from, date_to, segment_id, segment_type])
                kpi = data.get('kpi') or {}
                labels = kpi.get('state_labels') or {}
                validated_keys = [s for s, label in labels.items() if str(label).lower() in ('validated', 'done', 'approved')]
                amounts = kpi.get('state_amounts') or {}
                validated_amount = sum(amounts.get(s, 0.0) for s in validated_keys)
                not_validated_amount = sum(amount for state, amount in amounts.items() if state not in validated_keys)
                metrics = [{'label': 'Total Records', 'value': kpi.get('total_records', 0)},
                           {'label': 'Total Quantity', 'value': kpi.get('total_quantity', '0')},
                           {'label': 'Total Value', 'value': kpi.get('total_value', 'Rs. 0.00')},
                           {'label': 'Validated Amount', 'value': self._money(validated_amount)},
                           {'label': 'Not Validated Amount', 'value': self._money(not_validated_amount)}]
            elif key == 'donation_box':
                data = self._safe_call('donation.box.dashboard', 'get_dashboard_data', [date_from, date_to])
                kpi = data.get('kpi') or {}
                collection_domain = [('state', 'in', ['donation_submit', 'pending', 'paid'])]
                if date_from: collection_domain.append(('date', '>=', date_from))
                if date_to: collection_domain.append(('date', '<=', date_to))
                collection = self._model_summary('rider.collection', collection_domain, 'amount')
                metrics = [{'label': 'Collection Quantity', 'value': collection['count'], 'button': True, 'button_label': 'View Quantity',
                            'action': {'model': 'rider.collection', 'domain': collection_domain, 'name': 'Donation Box Collections'}},
                           {'label': 'Collection Amount', 'value': self._money(collection['amount']), 'button': True, 'button_label': 'View Amount',
                            'action': {'model': 'rider.collection', 'domain': collection_domain, 'name': 'Donation Box Collections'}},
                           {'label': 'Available Boxes', 'value': kpi.get('available', 0)},
                           {'label': 'Not Collected', 'value': kpi.get('not_collected_count', 0)}]
            elif key == 'purchase':
                # Use the active company and the Management Dashboard date range.
                # Keep normal ACLs and record rules; do not silently elevate access.
                Purchase = self.env['purchase.order']
                purchase_domain = [('company_id', '=', self.env.company.id)]
                if date_from:
                    purchase_domain.append(('date_order', '>=', str(date_from) + ' 00:00:00'))
                if date_to:
                    purchase_domain.append(('date_order', '<=', str(date_to) + ' 23:59:59'))

                if not Purchase.check_access_rights('read', raise_exception=False):
                    _logger.warning(
                        'Management Dashboard Purchase card: user %s has no read access to purchase.order',
                        self.env.user.display_name,
                    )
                    metrics = [
                        {'label': 'Purchase Orders', 'value': 'No Access'},
                        {'label': 'Pending Receipts', 'value': 'No Access'},
                        {'label': 'RFQs', 'value': 'No Access'},
                    ]
                else:
                    # Calculate each KPI independently so a problem in one does
                    # not force every Purchase KPI to display zero.
                    confirmed_domain = purchase_domain + [('state', 'in', ['purchase', 'done'])]
                    rfq_domain = purchase_domain + [('state', 'in', ['draft', 'sent'])]
                    order_count = total_amount = pending_count = rfq_count = 0
                    try:
                        confirmed_orders = Purchase.search(confirmed_domain)
                        order_count = len(confirmed_orders)
                        total_amount = sum(confirmed_orders.mapped('amount_total'))
                    except Exception:
                        _logger.exception('Management Dashboard: Purchase Orders KPI failed')

                    pending_domain = purchase_domain + [('state', '=', 'purchase')]
                    try:
                        if 'receipt_status' in Purchase._fields:
                            pending_domain.append(('receipt_status', 'in', ['pending', 'partial']))
                        pending_count = Purchase.search_count(pending_domain)
                    except Exception:
                        _logger.exception('Management Dashboard: Pending Receipts KPI failed')

                    try:
                        rfq_count = Purchase.search_count(rfq_domain)
                    except Exception:
                        _logger.exception('Management Dashboard: RFQs KPI failed')

                    metrics = [
                        {'label': 'Purchase Orders', 'value': order_count,
                         'amount': self._money(total_amount), 'button': True,
                         'button_label': 'View Purchase Orders',
                         'action': {'model': 'purchase.order', 'domain': confirmed_domain,
                                    'name': 'Purchase Orders'}},
                        {'label': 'Pending Receipts', 'value': pending_count, 'button': True,
                         'button_label': 'View Pending Receipts',
                         'action': {'model': 'purchase.order', 'domain': pending_domain,
                                    'name': 'Pending Purchase Receipts'}},
                        {'label': 'RFQs', 'value': rfq_count, 'button': True,
                         'button_label': 'View RFQs',
                         'action': {'model': 'purchase.order', 'domain': rfq_domain,
                                    'name': 'Requests for Quotation'}},
                    ]
            elif key == 'pos_order':
                pos_domain = self.env['pos.order']._get_order_domain(
                    config_id=False, date_from=date_from, date_to=date_to,
                    province_id=province_id, city_id=city_id, zone_id=zone_id,
                    segment_id=segment_id, segment_type=segment_type)
                if location_id:
                    location_id = int(location_id)
                    pos_domain = ['&', '|', '|', ('analytic_account_id', 'child_of', location_id), ('session_id.analytic_account_id', 'child_of', location_id), ('config_id.analytic_account_id', 'child_of', location_id)] + pos_domain
                pos_domain = self.env['pos.order']._apply_dashboard_filters(
                    pos_domain, category_id=category_id, amount_min=amount_min, amount_max=amount_max)
                order_summary = self._model_summary('pos.order', pos_domain, 'amount_total')
                Pos = self.env['pos.order']
                top_customers = Pos.get_the_top_customer(date_from=date_from, date_to=date_to, segment_id=segment_id, segment_type=segment_type)
                customer_values, customer_names = top_customers[0][:3], top_customers[1][:3]
                top_locations = []
                try:
                    # A location may have multiple POS configurations. Sum the
                    # money collected by all its configurations before ranking.
                    config_groups = Pos._read_group(
                        pos_domain + [('config_id.analytic_account_id', '!=', False)],
                        ['config_id'], ['amount_total:sum'],
                    )
                    location_totals = {}
                    for config, amount in config_groups:
                        location = config.analytic_account_id if config else False
                        if location:
                            location_totals[location.id] = {
                                'record': location,
                                'amount': location_totals.get(location.id, {}).get('amount', 0.0) + (amount or 0.0),
                            }
                    # Some deployments assign the Location analytic account to
                    # products/order lines rather than to the POS configuration.
                    # If no POS config has a location, derive the collection by
                    # the product's analytic account so the Management Dashboard
                    # does not incorrectly show zero locations.
                    if not location_totals:
                        orders = Pos.search(pos_domain)
                        if orders:
                            line_domain = [
                                ('order_id', 'in', orders.ids),
                                ('product_id.product_tmpl_id.analytic_account_id', '!=', False),
                            ]
                            Line = self.env['pos.order.line']
                            lines = Line.search(line_domain)
                            for line in lines:
                                location = line.product_id.product_tmpl_id.analytic_account_id
                                if not location:
                                    continue
                                line_amount = (
                                    line.price_subtotal_incl
                                    if 'price_subtotal_incl' in line._fields
                                    else line.price_subtotal
                                )
                                current = location_totals.get(location.id, {}).get('amount', 0.0)
                                location_totals[location.id] = {
                                    'record': location,
                                    'amount': current + (line_amount or 0.0),
                                }

                    ranked_locations = sorted(
                        location_totals.values(), key=lambda row: row['amount'], reverse=True
                    )[:3]
                    top_locations = [
                        {'name': row['record'].display_name, 'amount': self._money(row['amount'])}
                        for row in ranked_locations
                    ]
                except Exception:
                    _logger.exception('Unable to calculate POS top collection locations')
                metrics = [{'label': 'Total POS Orders', 'value': order_summary['count'], 'amount': self._money(order_summary['amount'])}]
                metrics += [{'label': 'Top Collection Location: ' + row['name'], 'value': row['amount']} for row in top_locations]
                metrics += [{'label': 'Top Customer: ' + str(name), 'value': self._money(value)} for name, value in zip(customer_names, customer_values)]
            elif key == 'profile_management':
                data = self._safe_call('profile.management.dashboard', 'get_dashboard_data', [date_from, date_to])
                kpi = data.get('kpi') or {}
                metrics = [{'label': label, 'value': kpi.get(field, 0)} for label, field in
                           [('Registered', 'registered'), ('Drafts', 'draft'), ('Rejected', 'rejected'), ('Donors', 'donors'), ('Donees', 'donees')]]
            elif key == 'shariah':
                data = self._safe_call('shariah.dashboard', 'get_dashboard_data', [date_from, date_to])
                kpi = data.get('kpis') or {}
                metrics = [{'label': label, 'value': self._money(kpi.get(field))} for label, field in
                           [('Total Closing Balance', 'total_closing'), ('Total Inflows', 'total_inflow'), ('Total Outflows', 'total_outflow')]]
            cards.append({'key': key, 'title': card['title'], 'icon': card['icon'], 'color': card['color'],
                          'tag': card['tag'], 'grouped': key in self._GROUP_KEYS, 'metrics': metrics})
        return cards
