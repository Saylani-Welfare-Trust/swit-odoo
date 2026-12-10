from odoo import api, fields, models, _
from odoo.tools import split_every
from collections import defaultdict
import logging
import time

_logger = logging.getLogger(__name__)

# records flagged and summed per batch by the sync
SYNC_BATCH = 1000

# sync amount key: ledger field
AMOUNT_FIELDS = {
    'pos_donation': 'pos_donation_amount',   # POSITIVE
    'api_donation': 'api_donation_amount',   # POSITIVE
    'dik': 'dik_amount',                     # POSITIVE
    'po': 'po_amount',                       # NEGATIVE
    'welfare': 'welfare_amount',             # NEGATIVE
    'microfinance': 'microfinance_amount',   # NEGATIVE
    'expense': 'expense_amount',             # NEGATIVE
    'transfer': 'transfer_amount',           # POSITIVE for IN, NEGATIVE for OUT
}

class ShariahLaw(models.Model):
    _name = 'shariah.law'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = "Shariah Law Aggregated Totals"
    _rec_name = 'analytic_account_id'
    _order = 'date desc, analytic_account_id'

    parent_id = fields.Many2one('account.analytic.account', string="Parent Analytic Account")
    analytic_account_id = fields.Many2one('account.analytic.account', string="Analytic Account", required=True)
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id)
    
    # Date tracking
    date = fields.Date(string='Date', default=fields.Date.context_today, required=True, index=True)
    
    # Transaction amounts by source (cumulative totals for the day)
    # POSITIVE transactions (increase balance)
    pos_donation_amount = fields.Monetary('POS Donation', currency_field='currency_id', default=0)
    api_donation_amount = fields.Monetary('API / Wallet', currency_field='currency_id', default=0)
    dik_amount = fields.Monetary('DIK', currency_field='currency_id', default=0)
    
    # NEGATIVE transactions (decrease balance)
    po_amount = fields.Monetary('PO', currency_field='currency_id', default=0)
    welfare_amount = fields.Monetary('Welfare (Cash)', currency_field='currency_id', default=0)
    microfinance_amount = fields.Monetary('Microfinance (Cash)', currency_field='currency_id', default=0)
    expense_amount = fields.Monetary('Expense', currency_field='currency_id', default=0)
    
    # Transfer amounts (cumulative totals) - positive for in, negative for out
    transfer_amount = fields.Monetary('Transfer', currency_field='currency_id', default=0)
    
    # Balance fields
    opening_balance = fields.Monetary(
        string='Opening Balance',
        currency_field='currency_id',
        compute='_compute_opening_balance',
        store=True
    )
    closing_balance = fields.Monetary(
        string='Closing Balance',
        currency_field='currency_id',
        compute='_compute_closing_balance',
        store=True
    )
    total_donation = fields.Monetary(
        string='Total Donation',
        currency_field='currency_id',
        compute='_compute_total_donation',
        store=True
    )

    @api.depends('pos_donation_amount', 'api_donation_amount', 'dik_amount')
    def _compute_total_donation(self):
        """Compute total donation from all positive sources."""
        for rec in self:
            rec.total_donation = (
                rec.pos_donation_amount + 
                rec.api_donation_amount + 
                rec.dik_amount
            )

    @api.depends('date', 'analytic_account_id')
    def _compute_opening_balance(self):
        """Opening balance: the closing balance of the latest earlier record."""
        for rec in self:
            # the latest earlier record: a day without one does not reset the balance to 0
            prev_record = self.search([
                ('analytic_account_id', '=', rec.analytic_account_id.id),
                ('date', '<', rec.date)
            ], order='date desc', limit=1) if rec.date and rec.analytic_account_id else self.browse()
            rec.opening_balance = prev_record.closing_balance

    @api.depends(
        'opening_balance', 'pos_donation_amount', 'api_donation_amount', 
        'dik_amount', 'po_amount', 'welfare_amount', 'microfinance_amount',
        'expense_amount', 'transfer_amount'
    )
    def _compute_closing_balance(self):
        """
        Compute closing balance.
        Closing = Opening + Total Donation + Transfer + PO + Welfare + Microfinance + Expense
        Note: PO, Welfare, Microfinance, and Expense are already negative
        """
        for rec in self:
            rec.closing_balance = (
                rec.opening_balance +
                rec.pos_donation_amount +
                rec.api_donation_amount +
                rec.dik_amount +
                rec.transfer_amount +
                rec.po_amount +
                rec.welfare_amount +
                rec.microfinance_amount +
                rec.expense_amount
            )

    def action_transfer(self):
        return {
            'name': _('Transfer From'),
            'type': 'ir.actions.act_window',
            'res_model': 'shariah.transfer.wizard',
            'view_mode': 'form',
            'target': 'new',
        }
    
    def get_closing_balance(self, analytic_account_id):
        """Get the closing balance for a specific analytic account."""
        record = self.search([
            ('analytic_account_id', '=', analytic_account_id),
        ], limit=1)
        
        return record.closing_balance if record else 0.0

    @api.model
    def get_shortfalls(self, amounts):
        """Compare the amount required per segment with its closing balance.

        :param amounts: {analytic_account_id: amount required}
        :return: [(analytic account, required, closing balance)] for every
                 segment whose closing balance does not cover the amount.
        """
        analytic_model = self.env['account.analytic.account']
        shortfalls = []
        for analytic_id, required in amounts.items():
            balance = self.get_closing_balance(analytic_id)
            if required > balance:
                shortfalls.append((analytic_model.browse(analytic_id), required, balance))
        return shortfalls

    # ============================================================
    # TODAY'S RECORDS AND THE DAILY RESET
    # ============================================================

    @api.model
    def _previous_closing(self, account_ids, day):
        """{account id: closing balance of its latest record before day}: a day
        without a record (the server was down, the cron did not run) does not
        bring the balance back to 0. Accounts without a ledger record yet take
        the closing of their latest daily balance."""
        account_ids = list(account_ids)
        if not account_ids:
            return {}
        self.flush_model(['analytic_account_id', 'date', 'closing_balance'])
        self.env['shariah.daily.balance'].flush_model(['analytic_account_id', 'date', 'closing_balance'])
        closing = {}
        for table in ('shariah_daily_balance', 'shariah_law'):
            self.env.cr.execute(f"""
                SELECT DISTINCT ON (analytic_account_id) analytic_account_id, closing_balance
                  FROM {table}
                 WHERE analytic_account_id = ANY(%s) AND date < %s
              ORDER BY analytic_account_id, date DESC
            """, [account_ids, day])
            closing.update(self.env.cr.fetchall())
        return closing

    @api.model
    def _today_records(self, account_ids, day=None):
        """{account id: its ledger record of the day}, the missing ones created
        together, each opening with the latest closing before the day."""
        day = day or fields.Date.context_today(self)
        account_ids = {account_id for account_id in account_ids if account_id}
        records = self.search([('analytic_account_id', 'in', list(account_ids)), ('date', '=', day)])
        by_account = {record.analytic_account_id.id: record for record in records}
        missing = self.env['account.analytic.account'].browse(sorted(account_ids - set(by_account))).exists()
        if missing:
            closing = self._previous_closing(missing.ids, day)
            created = self.create([{
                'parent_id': account.parent_id.id,
                'analytic_account_id': account.id,
                'date': day,
                'opening_balance': closing.get(account.id, 0.0),
            } for account in missing])
            by_account.update((record.analytic_account_id.id, record) for record in created)
        return by_account

    @api.model
    def _reset_daily_balances(self):
        """Midnight: today's record of every analytic account, opening with its
        latest closing. A record already made today keeps its amounts (a sync
        that ran before this cron is not wiped out)."""
        today = fields.Date.context_today(self)
        self.flush_model(['analytic_account_id'])
        self.env.cr.execute("SELECT DISTINCT analytic_account_id FROM shariah_law")
        account_ids = {row[0] for row in self.env.cr.fetchall()}
        account_ids |= set(self.env['account.analytic.account'].search([]).ids)
        existing = self.search_count([('date', '=', today)])
        self._today_records(account_ids, today)
        created = self.search_count([('date', '=', today)]) - existing
        _logger.info("Shariah daily reset: %s accounts, %s records created", len(account_ids), created)
        return {'processed_accounts': len(account_ids), 'records_created': created}

    @api.model
    def _reset_daily_balances_cron(self):
        """Cron job wrapper for daily reset."""
        try:
            result = self._reset_daily_balances()
            _logger.info("Daily reset cron completed successfully: %s", result)
        except Exception as e:
            _logger.error("Error in daily reset cron: %s", e)
            raise

    # ============================================================
    # SYNC ENGINE
    # ============================================================

    # sync method: (configuration switch, model, log label)
    _SYNC_SOURCES = {
        '_sync_pos_orders': ('enable_pos_sync', 'pos.order', 'POS Donations'),
        '_sync_donations': ('enable_donations_sync', 'donation', 'Donations'),
        '_sync_donation_in_kind': ('enable_dik_sync', 'donation.in.kind', 'Donation In Kind (DIK)'),
        '_sync_api_donations': ('enable_api_donation_sync', 'api.donation', 'API / Wallet Donations'),
        '_sync_expenses': ('enable_expense_sync', 'hr.expense', 'Expenses'),
        '_sync_purchase_orders': ('enable_purchase_sync', 'purchase.order', 'Purchase Orders (PO)'),
        '_sync_welfare': ('enable_welfare_sync', 'welfare', 'Welfare (Cash)'),
        '_sync_microfinance': ('enable_microfinance_sync', 'microfinance', 'Microfinance (Cash)'),
        '_sync_transfers': ('enable_transfer_sync', 'shariah.transfer', 'Transfers (Cron Backup)'),
    }

    def _is_sync_enabled(self, method_name):
        """Check if a specific sync method is enabled in configuration."""
        source = self._SYNC_SOURCES.get(method_name)
        if not source:
            return False
        return bool(self.env['shariah.law.config'].get_config()[source[0]])

    def _create_sync_log(self, config, module_name, status, message, records_synced=0, error_details='', duration=0):
        """Create a sync log entry."""
        self.env['shariah.law.sync.log'].sudo().create({
            'config_id': config.id,
            'module_name': module_name,
            'status': status,
            'message': message,
            'records_synced': records_synced,
            'error_details': error_details,
            'duration': duration,
            'company_id': self.env.company.id,
        })

    @api.model
    def _run_sync(self, method_name, domain, collect):
        """Shared by every source: the records not synced yet, read in batches;
        collect(batch) yields (analytic account id, amount key, amount); the
        batch is flagged synced with one write (no chatter tracking line per
        record), then the totals go once to today's ledger (account and its
        parents) and daily balances. All or nothing: a failure rolls back the
        flags and the amounts together."""
        switch, model, label = self._SYNC_SOURCES[method_name]
        if model not in self.env:
            return {'records_synced': 0, 'skipped': True}
        config = self.env['shariah.law.config'].get_config()
        if not config[switch]:
            _logger.info("%s sync is disabled in configuration", label)
            return {'records_synced': 0, 'skipped': True}
        start = time.monotonic()
        Model = self.env[model].sudo().with_context(tracking_disable=True, mail_notrack=True, active_test=False)
        try:
            with self.env.cr.savepoint():
                ids = Model.search(domain + [('is_sync_shariah_law', '=', False)], order='id').ids
                if not ids:
                    return {'records_synced': 0}
                changes = defaultdict(self._get_default_record)
                for batch_ids in split_every(SYNC_BATCH, ids):
                    batch = Model.browse(batch_ids)
                    for analytic_id, key, amount in collect(batch):
                        if analytic_id and amount:
                            changes[analytic_id][key] += amount
                    batch.write({'is_sync_shariah_law': True})
                    # keep memory flat on a large first sync
                    self.env.invalidate_all()
                self._apply_changes(changes)
                config.sudo().last_sync_date = fields.Datetime.now()
                self._create_sync_log(config, label, 'success', f"Synced {len(ids)} records",
                                      records_synced=len(ids), duration=time.monotonic() - start)
                return {'records_synced': len(ids)}
        except Exception as e:
            _logger.exception("Shariah Law %s sync failed", label)
            self._create_sync_log(config, label, 'error', f"Sync failed: {e}", error_details=str(e),
                                  duration=time.monotonic() - start)
            if config.stop_on_error:
                raise
            return {'records_synced': 0, 'error': str(e)}

    @api.model
    def _sync_all(self):
        """Every enabled source, one after the other (Sync Now)."""
        return {method: getattr(self, method)() for method in self._SYNC_SOURCES}

    def _excluded_product_names(self):
        """Products left out of the Shariah totals (deposits and installments
        are not donations): the product names set on the company by the
        installed programs (Medical Equipment security deposit, Microfinance
        installment), lower case."""
        company = self.env.company
        names = (company[field] for field in ('medical_equipment_security_depsoit_product',
                                              'microfinance_intallement_product') if field in company._fields)
        return {name.strip().lower() for name in names if name and name.strip()}

    @api.model
    def _is_excluded_product(self, product, excluded):
        """By its name, with or without its internal reference ([REF] Name)."""
        return bool(excluded) and bool({(product.name or '').strip().lower(),
                                        (product.display_name or '').strip().lower()} & excluded)

    # ============================================================
    # SOURCES (sign: donations in POSITIVE, spending NEGATIVE)
    # ============================================================

    @api.model
    def _sync_pos_orders(self):
        """POS Donation (POSITIVE), per line, on the line product's analytic account."""
        excluded = self._excluded_product_names()

        def collect(orders):
            for line in orders.lines:
                product = line.product_id
                if product and not self._is_excluded_product(product, excluded):
                    yield product.analytic_account_id.id, 'pos_donation', line.price_subtotal_incl
        return self._run_sync('_sync_pos_orders', [('state', '=', 'done')], collect)

    @api.model
    def _sync_donations(self):
        """Donations (POSITIVE)."""
        def collect(donations):
            for donation in donations:
                yield donation.product_id.analytic_account_id.id, 'api_donation', donation.amount
        return self._run_sync('_sync_donations', [('state', '=', 'posted')], collect)

    @api.model
    def _sync_api_donations(self):
        """API / Wallet (POSITIVE): each item's product from the gateway configuration line of its name."""
        def collect(api_donations):
            lines = api_donations.donation_item_ids
            names = {line: f"{line.donation_type or ''}{line.item or ''}{line.type or ''}" for line in lines}
            products = {}
            # one search for the batch (not one per item); the first match per name, as before
            for gateway in self.env['gateway.config.line'].sudo().search([('name', 'in', list(set(names.values()) - {''}))]):
                products.setdefault(gateway.name, gateway.product_id)
            for line, name in names.items():
                product = products.get(name)
                if product:
                    yield product.analytic_account_id.id, 'api_donation', line.total
        return self._run_sync('_sync_api_donations', [], collect)

    @api.model
    def _sync_expenses(self):
        """Expense (NEGATIVE)."""
        def collect(expenses):
            for expense in expenses:
                yield expense.product_id.analytic_account_id.id, 'expense', -expense.total_amount_currency
        return self._run_sync('_sync_expenses', [('state', '=', 'done')], collect)

    @api.model
    def _sync_purchase_orders(self):
        """PO (NEGATIVE), per line ('done' is a confirmed order that has been locked)."""
        def collect(purchases):
            for line in purchases.order_line:
                if line.product_id:
                    yield line.product_id.analytic_account_id.id, 'po', -line.price_subtotal
        return self._run_sync('_sync_purchase_orders', [('state', 'in', ('purchase', 'done'))], collect)

    @api.model
    def _sync_welfare(self):
        """Welfare (NEGATIVE): disbursed / collected one-time and recurring lines,
        each on its own product's analytic account (the first line's when its
        product has none). A welfare with recurring lines only is counted too."""
        paid = ('disbursed', 'collected')  # collected: cash handed to the inquiry officer

        def collect(welfares):
            for welfare in welfares:
                one_time = welfare.welfare_line_ids
                recurring = welfare.welfare_recurring_line_ids
                fallback = (one_time.product_id.analytic_account_id
                            or recurring.product_id.analytic_account_id)[:1]
                # two models: never added together into one recordset
                amounts = [(line.product_id, line.total_amount)
                           for line in one_time.filtered(lambda line: line.state in paid)]
                amounts += [(line.product_id, line.amount)
                            for line in recurring.filtered(lambda line: line.state in paid)]
                for product, amount in amounts:
                    analytic = product.analytic_account_id or fallback
                    yield analytic.id, 'welfare', -(amount or 0.0)
        return self._run_sync('_sync_welfare', [('state', '=', 'disbursed')], collect)

    @api.model
    def _sync_microfinance(self):
        """Microfinance, cash schemes (NEGATIVE): paid installments, read for the whole batch in one query."""
        def collect(records):
            paid = defaultdict(float)
            for row in self.env['microfinance.line'].sudo().search_read(
                    [('microfinance_id', 'in', records.ids), ('state', '=', 'paid'), ('payment_type', '=', 'installment')],
                    ['microfinance_id', 'paid_amount', 'amount']):
                paid[row['microfinance_id'][0]] += row['paid_amount'] or row['amount'] or 0.0
            for record in records:
                yield record.product_id.analytic_account_id.id, 'microfinance', -paid[record.id]
        return self._run_sync('_sync_microfinance', [('asset_type', '=', 'cash'), ('state', '=', 'done')], collect)

    @api.model
    def _sync_transfers(self):
        """Transfers posted without their instant sync: OUT (NEGATIVE) from the source, IN (POSITIVE) to the destination."""
        def collect(transfers):
            for transfer in transfers:
                yield transfer.source_analytic_account_id.id, 'transfer', -transfer.amount
                yield transfer.destination_analytic_account_id.id, 'transfer', transfer.amount
        return self._run_sync('_sync_transfers', [('state', '=', 'posted')], collect)

    @api.model
    def _sync_donation_in_kind(self):
        """Donation In Kind (POSITIVE)."""
        def collect(records):
            for dik in records:
                analytic = dik.analytical_account_id or dik.product_id.analytic_account_id
                yield analytic.id, 'dik', self._calculate_dik_amount(dik)
        return self._run_sync('_sync_donation_in_kind', [('state', '=', 'box_validate')], collect)

    def _calculate_dik_amount(self, dik_record):
        """Calculate the total amount for a DIK record."""
        if dik_record.account_move_id:
            return abs(dik_record.account_move_id.amount_total)
        if dik_record.donation_in_kind_line_ids:
            return sum(line.avg_price * line.quantity for line in dik_record.donation_in_kind_line_ids
                       if line.avg_price and line.quantity)
        if dik_record.product_id and dik_record.quantity:
            return dik_record.product_id.standard_price * dik_record.quantity
        return 0.0

    # ============================================================
    # HELPER METHODS
    # ============================================================

    def _get_default_record(self):
        """Return default record structure."""
        return dict.fromkeys(AMOUNT_FIELDS, 0.0)

    def _add_amounts(self, shariah_record, daily_changes, analytic_id, **kwargs):
        """Helper to add amounts to both shariah_record and daily_changes."""
        if not analytic_id:
            return
        for key, value in kwargs.items():
            if value:
                shariah_record[analytic_id][key] += value
                daily_changes[analytic_id][key] += value

    @api.model
    def _account_chain(self, account):
        """The account and its parents, nearest first (a loop in the parents is cut)."""
        chain = self.env['account.analytic.account']
        while account and account not in chain:
            chain |= account
            account = account.parent_id
        return chain

    @api.model
    def _apply_changes(self, changes):
        """{analytic account id: {amount key: amount}} to today's ledger record
        of the account and of each parent (summed first, one write per record)
        and to the account's daily balance."""
        changes = {account_id: values for account_id, values in changes.items()
                   if account_id and any(values.values())}
        if not changes:
            return
        self._update_cumulative_totals(changes)
        self._update_daily_balances(changes)

    def _update_cumulative_totals(self, shariah_record):
        """Today's ledger of every account and its parents."""
        totals = defaultdict(self._get_default_record)
        for account in self.env['account.analytic.account'].browse(list(shariah_record)).exists():
            for member in self._account_chain(account):
                for key, value in shariah_record[account.id].items():
                    totals[member.id][key] += value
        records = self._today_records(totals)
        for account_id, values in totals.items():
            record = records.get(account_id)
            vals = {AMOUNT_FIELDS[key]: record[AMOUNT_FIELDS[key]] + value
                    for key, value in values.items() if value} if record else {}
            if vals:
                record.write(vals)

    def _update_daily_balances(self, daily_changes):
        """Today's daily balance of each account: one search for all of them, the missing ones created together."""
        today = fields.Date.context_today(self)
        Daily = self.env['shariah.daily.balance']
        account_ids = [account_id for account_id in daily_changes if account_id]
        existing = {daily.analytic_account_id.id: daily for daily in Daily.search(
            [('analytic_account_id', 'in', account_ids), ('date', '=', today)])}
        to_create = []
        for account_id in account_ids:
            values = daily_changes[account_id]
            daily = existing.get(account_id)
            if daily:
                vals = {key: daily[key] + value for key, value in values.items() if value}
                if vals:
                    daily.write(vals)
            elif any(values.values()):
                to_create.append(dict(values, analytic_account_id=account_id, date=today))
        if to_create:
            Daily.create(to_create)

    def _recompute_balances(self):
        """Force recomputation of all balances for today."""
        today = fields.Date.context_today(self)
        all_today = self.env['shariah.daily.balance'].search([('date', '=', today)])
        if all_today:
            all_today._compute_balances()
            all_today._compute_total_donation()

    _sql_constraints = [
        ('unique_account_date', 'unique(analytic_account_id, date)', 
         'Only one record per account per day is allowed.')
    ]