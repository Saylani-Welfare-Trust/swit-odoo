# -*- coding: utf-8 -*-
import datetime
from dateutil.relativedelta import relativedelta
import odoo
from odoo import api, fields, models
from odoo.tools.date_utils import get_month, get_fiscal_year, get_quarter, subtract

VIEW_TYPE = 'list' if odoo.release.version_info[0] >= 17 else 'tree'

VIEW_FIELD_TYPE = VIEW_TYPE



class PurchaseDashboard(models.TransientModel):
    _name = 'bn.purchase.dashboard'
    _description = 'Purchase Dashboard'

    # ------------------------------------------------------------------ #
    #  Helpers                                                            #
    # ------------------------------------------------------------------ #
    @api.model
    def _resolve_dates(self, filters):
        today = fields.Date.today()
        date_from = filters.get('date_from')
        date_to = filters.get('date_to')
        shortcut = filters.get('shortcut')

        if shortcut == 'month':
            date_from, date_to = get_month(today)
        elif shortcut == 'quarter':
            date_from, date_to = get_quarter(today)
        elif shortcut == 'year':
            date_from, date_to = get_fiscal_year(today)
        elif shortcut == 'last-month':
            d = subtract(today, months=1)
            date_from, date_to = get_month(d)
        elif shortcut == 'last-quarter':
            d = subtract(today, months=3)
            date_from, date_to = get_quarter(d)
        elif shortcut == 'last-year':
            d = subtract(today, years=1)
            date_from, date_to = get_fiscal_year(d)

        if isinstance(date_from, str) and date_from:
            date_from = fields.Date.to_date(date_from)
        if isinstance(date_to, str) and date_to:
            date_to = fields.Date.to_date(date_to)

        if not date_from or not date_to:
            # Dashboard default: rolling last 30 calendar days, including today.
            date_from, date_to = today - datetime.timedelta(days=29), today

        return date_from, date_to

    @api.model
    def _allowed_order_ids_for_user(self, orders):
        """Filter purchase orders by user's node/analytic scope."""
        user = self.env.user

        if not hasattr(user, 'all_nodes') or user.all_nodes:
            return orders

        scope_ids = (
            set(user.node_scope_ids.ids)
            if hasattr(user, 'node_scope_ids')
            else set()
        )
        if not scope_ids:
            return orders.browse([])

        allowed = self.env['purchase.order']
        Order = self.env['purchase.order']
        PickingType = self.env['stock.picking.type']
        OrderLine = self.env['purchase.order.line']

        has_order_analytic = 'analytic_account_id' in Order._fields
        has_picking_type_analytic = 'analytic_account_id' in PickingType._fields
        has_line_analytic_dist = 'analytic_distribution' in OrderLine._fields

        for order in orders:
            ok = False

            if has_order_analytic and order.analytic_account_id:
                account = order.analytic_account_id
                account_ids = {account.id}
                if account.parent_path:
                    account_ids.update(
                        int(x)
                        for x in account.parent_path.strip('/').split('/')
                        if x
                    )
                if account_ids.intersection(scope_ids):
                    ok = True

            if not ok and has_picking_type_analytic and order.picking_type_id:
                account = order.picking_type_id.analytic_account_id
                if account and account.id in scope_ids:
                    ok = True

            if not ok and has_line_analytic_dist:
                for line in order.order_line:
                    distribution = line.analytic_distribution or {}
                    for key in distribution.keys():
                        try:
                            if int(key) in scope_ids:
                                ok = True
                                break
                        except (ValueError, TypeError):
                            continue
                    if ok:
                        break

            if ok:
                allowed |= order

        return allowed

    # ------------------------------------------------------------------ #
    #  Main Dashboard Data                                                #
    # ------------------------------------------------------------------ #
    @api.model
    def get_dashboard_data(self, filters=None):
        filters = filters or {}
        company = self.env.company
        date_from, date_to = self._resolve_dates(filters)

        states = filters.get('states') or ['purchase', 'done']
        if isinstance(states, str):
            states = [states]

        domain = [
            ('company_id', '=', company.id),
            ('date_order', '>=', datetime.datetime.combine(date_from, datetime.time.min)),
            ('date_order', '<=', datetime.datetime.combine(date_to, datetime.time.max)),
        ]
        if states and 'all' not in states:
            domain.append(('state', 'in', states))

        vendor_id = filters.get('partner_id')
        if vendor_id:
            try:
                domain.append(('partner_id', '=', int(vendor_id)))
            except (ValueError, TypeError):
                pass

        Order = self.env['purchase.order']
        orders = Order.search(domain, order='date_order desc, id desc')
        orders = self._allowed_order_ids_for_user(orders)

        # ---- Totals ----
        amount_total = sum(orders.mapped('amount_total'))
        amount_untaxed = sum(orders.mapped('amount_untaxed'))
        amount_tax = sum(orders.mapped('amount_tax'))
        order_count = len(orders)
        avg_order = (amount_total / order_count) if order_count else 0.0

        lines = orders.mapped('order_line')
        total_qty = sum(lines.mapped('product_qty'))

        # ---- Pending receipts ----
        has_receipt_status = 'receipt_status' in Order._fields
        if has_receipt_status:
            pending_receipts = orders.filtered(
                lambda o: o.state == 'purchase' and o.receipt_status in ('pending', 'partial')
            )
        else:
            pending_receipts = orders.filtered(lambda o: o.state == 'purchase')

        pending_receipts_count = len(pending_receipts)
        pending_receipts_amount = sum(pending_receipts.mapped('amount_total'))

        # ---- All orders in period (independent of state tab) ----
        all_orders_domain = [
            ('company_id', '=', company.id),
            ('date_order', '>=', datetime.datetime.combine(date_from, datetime.time.min)),
            ('date_order', '<=', datetime.datetime.combine(date_to, datetime.time.max)),
        ]
        if vendor_id:
            try:
                all_orders_domain.append(('partner_id', '=', int(vendor_id)))
            except (ValueError, TypeError):
                pass
        all_orders = Order.search(all_orders_domain)
        all_orders = self._allowed_order_ids_for_user(all_orders)

        # ---- RFQs ----
        rfq_orders = all_orders.filtered(lambda o: o.state in ('draft', 'sent'))
        rfq_count = len(rfq_orders)
        rfq_amount = sum(rfq_orders.mapped('amount_total'))

        # ---- State breakdown ----
        state_labels = {
            'draft': 'RFQ',
            'sent': 'RFQ Sent',
            'to approve': 'To Approve',
            'purchase': 'Purchase Order',
            'done': 'Locked / Done',
            'cancel': 'Cancelled',
        }
        state_rows = []
        total_all_amount = sum(all_orders.mapped('amount_total')) or 1.0
        for st, label in state_labels.items():
            st_orders = all_orders.filtered(lambda o, s=st: o.state == s)
            amt = sum(st_orders.mapped('amount_total'))
            cnt = len(st_orders)
            state_rows.append({
                'state': st,
                'label': label,
                'count': cnt,
                'amount': self._fmt(amt),
                'pct': round((amt / total_all_amount) * 100, 1) if total_all_amount else 0.0,
                'amount_raw': amt,
            })

        # ---- Purchase status change history (chatter tracking) ----
        status_history = []
        if 'mail.message' in self.env:
            # Filter history by the date of the status change, not the PO creation
            # date, so older purchase orders changed during this period are included.
            history_order_domain = [('company_id', '=', company.id)]
            if vendor_id:
                try:
                    history_order_domain.append(('partner_id', '=', int(vendor_id)))
                except (ValueError, TypeError):
                    pass
            history_orders = self._allowed_order_ids_for_user(Order.search(history_order_domain))
            Message = self.env['mail.message']
            history_domain = [
                ('model', '=', 'purchase.order'),
                ('res_id', 'in', history_orders.ids),
                ('date', '>=', datetime.datetime.combine(date_from, datetime.time.min)),
                ('date', '<=', datetime.datetime.combine(date_to, datetime.time.max)),
                ('tracking_value_ids.field_id.name', '=', 'state'),
            ]
            history_messages = Message.search(history_domain, order='date desc, id desc', limit=500)
            for message in history_messages:
                order = history_orders.filtered(lambda o: o.id == message.res_id)[:1]
                for tracking in message.tracking_value_ids.filtered(lambda v: v.field_id.name == 'state'):
                    old_state = tracking.old_value_char or tracking.old_value_text or ''
                    new_state = tracking.new_value_char or tracking.new_value_text or ''
                    status_history.append({
                        'date': fields.Datetime.context_timestamp(self, message.date).strftime('%Y-%m-%d %H:%M:%S') if message.date else '',
                        'order_id': message.res_id,
                        'order_name': order.name if order else (message.record_name or ''),
                        'vendor': order.partner_id.display_name if order else '',
                        'old_state': old_state,
                        'new_state': new_state,
                        'user': message.author_id.display_name or '',
                    })

        # ---- Top vendors (ADDED 'id' for drill-down) ----
        vendor_map = {}
        for order in orders:
            partner_id = order.partner_id.id
            if partner_id not in vendor_map:
                vendor_map[partner_id] = {
                    'id': partner_id,
                    'name': order.partner_id.display_name,
                    'count': 0,
                    'amount_raw': 0.0,
                }
            vendor_map[partner_id]['count'] += 1
            vendor_map[partner_id]['amount_raw'] += order.amount_total

        top_vendors = sorted(
            vendor_map.values(), key=lambda x: x['amount_raw'], reverse=True
        )[:8]
        for vendor in top_vendors:
            vendor['amount'] = self._fmt(vendor['amount_raw'])
            vendor['pct'] = round((vendor['amount_raw'] / amount_total) * 100, 1) if amount_total else 0.0

        # ---- Top products (ADDED 'id' for drill-down) ----
        product_map = {}
        for line in lines:
            product_id = line.product_id.id or 0
            name = line.product_id.display_name if line.product_id else (line.name or 'Unknown')
            if product_id not in product_map:
                product_map[product_id] = {
                    'id': product_id,
                    'name': name,
                    'qty': 0.0,
                    'subtotal_raw': 0.0,
                }
            product_map[product_id]['qty'] += line.product_qty
            product_map[product_id]['subtotal_raw'] += line.price_subtotal

        top_products = sorted(
            product_map.values(), key=lambda x: x['subtotal_raw'], reverse=True
        )[:8]
        for product in top_products:
            product['subtotal'] = self._fmt(product['subtotal_raw'])
            product['qty_display'] = "{:,.2f}".format(product['qty'])

        # ---- Monthly trend ----
        trend = []
        cursor = date_from.replace(day=1)
        end_month = date_to.replace(day=1)
        guard = 0
        while cursor <= end_month and guard < 24:
            next_month = cursor + relativedelta(months=1)
            month_orders = all_orders.filtered(
                lambda o, c=cursor, n=next_month:
                    o.date_order and c <= o.date_order.date() < n
            )
            amount = sum(month_orders.mapped('amount_total'))
            trend.append({
                'label': cursor.strftime('%b %y'),
                'amount_raw': amount,
                'amount': self._fmt(amount),
                'count': len(month_orders),
            })
            cursor = next_month
            guard += 1

        max_trend = max([t['amount_raw'] for t in trend] or [0.0]) or 1.0
        for item in trend:
            item['height_pct'] = round((item['amount_raw'] / max_trend) * 100, 1) if item['amount_raw'] else 2.0

        # ---- Recent orders ----
        recent_orders = [self._order_row(o) for o in orders[:12]]

        # ---- Pending / attention orders ----
        attention = all_orders.filtered(
            lambda o: o.state in ('draft', 'sent', 'to approve') or (
                o.state == 'purchase' and (
                    not has_receipt_status or o.receipt_status in ('pending', 'partial', '')
                )
            )
        )[:12]
        pending_orders = [self._order_row(o) for o in attention]

        # ---- Vendors dropdown ----
        vendor_ids = list(vendor_map.keys()) + list(all_orders.mapped('partner_id').ids)
        vendor_recs = self.env['res.partner'].search_read(
            [('id', 'in', vendor_ids)], ['display_name'], order='display_name asc'
        )
        vendors = [{'id': r['id'], 'name': r['display_name']} for r in vendor_recs]

        return {
            'date_from': date_from.strftime('%Y-%m-%d'),
            'date_to': date_to.strftime('%Y-%m-%d'),
            'company_name': company.name,
            'currency': company.currency_id.symbol or '',

            'total_amount': self._fmt(amount_total),
            'total_amount_raw': amount_total,
            'untaxed_amount': self._fmt(amount_untaxed),
            'tax_amount': self._fmt(amount_tax),
            'order_count': order_count,
            'avg_order': self._fmt(avg_order),
            'total_qty': "{:,.2f}".format(total_qty),

            'pending_receipts_count': pending_receipts_count,
            'pending_receipts_amount': self._fmt(pending_receipts_amount),
            'pending_receipts_amount_raw': pending_receipts_amount,

            'rfq_count': rfq_count,
            'rfq_amount': self._fmt(rfq_amount),
            'rfq_amount_raw': rfq_amount,

            'state_rows': state_rows,
            'status_history': status_history,
            'top_vendors': top_vendors,
            'top_products': top_products,
            'trend': trend,
            'recent_orders': recent_orders,
            'pending_orders': pending_orders,
            'vendors': vendors,
        }

    @api.model
    def _order_row(self, order):
        has_receipt_status = 'receipt_status' in self.env['purchase.order']._fields
        return {
            'id': order.id,
            'name': order.name,
            'partner': order.partner_id.display_name or '',
            'date_order': (
                fields.Datetime.context_timestamp(self, order.date_order).strftime('%Y-%m-%d')
                if order.date_order else ''
            ),
            'state': order.state,
            'state_label': dict(order._fields['state'].selection).get(order.state, order.state),
            'receipt_status': order.receipt_status if has_receipt_status else '',
            'amount_total': self._fmt(order.amount_total),
        }

    @api.model
    def _fmt(self, val):
        return "{:,.2f}".format(val or 0.0)

    # ------------------------------------------------------------------ #
    #  Drill-Down Actions (ALL with 'views' to fix .map crash)            #
    # ------------------------------------------------------------------ #
    @api.model
    def _order_list_action(self, name, domain, context=None):
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': 'purchase.order',
            'view_mode': f'{VIEW_TYPE},form',
            # ⚠ use 'tree' here even on Odoo 17 — 'list' can break
            #   _preprocessAction on some 17.0 builds
            'views': [[False, VIEW_FIELD_TYPE], [False, 'form']],
            'domain': domain,
            'context': context or {},
            'target': 'current',
        }

    @api.model
    def open_orders_action(self, filters=None):
        filters = filters or {}
        company = self.env.company
        date_from, date_to = self._resolve_dates(filters)
        states = filters.get('states') or ['purchase', 'done']
        if isinstance(states, str):
            states = [states]

        domain = [
            ('company_id', '=', company.id),
            ('date_order', '>=', datetime.datetime.combine(date_from, datetime.time.min)),
            ('date_order', '<=', datetime.datetime.combine(date_to, datetime.time.max)),
        ]
        if states and 'all' not in states:
            domain.append(('state', 'in', states))
        if filters.get('partner_id'):
            try:
                domain.append(('partner_id', '=', int(filters['partner_id'])))
            except (ValueError, TypeError):
                pass

        return self._order_list_action('Purchase Orders', domain, {'create': True})

    @api.model
    def open_pending_receipts_action(self, filters=None):
        filters = filters or {}
        company = self.env.company
        date_from, date_to = self._resolve_dates(filters)

        domain = [
            ('company_id', '=', company.id),
            ('date_order', '>=', datetime.datetime.combine(date_from, datetime.time.min)),
            ('date_order', '<=', datetime.datetime.combine(date_to, datetime.time.max)),
            ('state', '=', 'purchase'),
        ]
        if filters.get('partner_id'):
            try:
                domain.append(('partner_id', '=', int(filters['partner_id'])))
            except (ValueError, TypeError):
                pass
        if 'receipt_status' in self.env['purchase.order']._fields:
            domain.append(('receipt_status', 'in', ('pending', 'partial')))

        return self._order_list_action('Pending Receipts', domain)

    @api.model
    def open_rfq_action(self, filters=None):
        filters = filters or {}
        company = self.env.company
        date_from, date_to = self._resolve_dates(filters)

        domain = [
            ('company_id', '=', company.id),
            ('date_order', '>=', datetime.datetime.combine(date_from, datetime.time.min)),
            ('date_order', '<=', datetime.datetime.combine(date_to, datetime.time.max)),
            ('state', 'in', ('draft', 'sent')),
        ]
        if filters.get('partner_id'):
            try:
                domain.append(('partner_id', '=', int(filters['partner_id'])))
            except (ValueError, TypeError):
                pass

        return self._order_list_action('RFQs', domain, {'create': True})

    @api.model
    def open_order_lines_action(self, filters=None, product_id=None):
        filters = filters or {}
        company = self.env.company
        date_from, date_to = self._resolve_dates(filters)
        states = filters.get('states') or ['purchase', 'done']
        if isinstance(states, str):
            states = [states]

        domain = [
            ('company_id', '=', company.id),
            ('order_id.date_order', '>=', datetime.datetime.combine(date_from, datetime.time.min)),
            ('order_id.date_order', '<=', datetime.datetime.combine(date_to, datetime.time.max)),
        ]
        if states and 'all' not in states:
            domain.append(('order_id.state', 'in', states))
        if filters.get('partner_id'):
            try:
                domain.append(('order_id.partner_id', '=', int(filters['partner_id'])))
            except (ValueError, TypeError):
                pass
        if product_id:
            try:
                domain.append(('product_id', '=', int(product_id)))
            except (ValueError, TypeError):
                pass

        return {
            'type': 'ir.actions.act_window',
            'name': 'Purchase Order Lines',
            'res_model': 'purchase.order.line',
            'view_mode': f'{VIEW_TYPE},form',
            'views': [[False, VIEW_FIELD_TYPE], [False, 'form']],
            'domain': domain,
            'target': 'current',
        }

    @api.model
    def open_new_rfq_action(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'New RFQ',
            'res_model': 'purchase.order',
            'view_mode': 'form',
            'views': [[False, 'form']],
            'target': 'current',
        }

    @api.model
    def open_order_form(self, order_id):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Purchase Order',
            'res_model': 'purchase.order',
            'res_id': int(order_id),
            'view_mode': 'form',
            'views': [[False, 'form']],
            'target': 'current',
        }