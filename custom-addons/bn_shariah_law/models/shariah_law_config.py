from odoo import api, fields, models, _

class ShariahLawConfig(models.Model):
    _name = 'shariah.law.config'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Shariah Law Configuration'
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)
    
    # Enable/Disable sync for each module
    enable_pos_sync = fields.Boolean(string='Sync POS', default=True)
    enable_donations_sync = fields.Boolean(string='Sync Donations', default=True)
    enable_dik_sync = fields.Boolean(string='Sync Donation In Kind', default=True)
    enable_api_donation_sync = fields.Boolean(string='Sync API Donations', default=True)
    enable_expense_sync = fields.Boolean(string='Sync Expenses', default=True)
    enable_purchase_sync = fields.Boolean(string='Sync Purchase Orders (PO)', default=True)
    enable_welfare_sync = fields.Boolean(string='Sync Welfare (Cash)', default=True)
    enable_microfinance_sync = fields.Boolean(string='Sync Microfinance (Cash)', default=True)
    enable_transfer_sync = fields.Boolean(string='Sync Transfers', default=True)
    
    # Sync schedule configuration
    sync_frequency = fields.Selection([
        ('daily', 'Daily'),
        ('hourly', 'Hourly'),
        ('manual', 'Manual Only'),
    ], string='Sync Frequency', default='daily')
    
    last_sync_date = fields.Datetime(string='Last Sync Date')
    next_sync_date = fields.Datetime(string='Next Sync Date', compute='_compute_next_sync_date',
                                     help="When the scheduled sync runs next (none when Manual Only).")
    
    # Error handling
    stop_on_error = fields.Boolean(string='Stop on Error', default=True)
    
    # Logging
    sync_log_ids = fields.One2many('shariah.law.sync.log', 'config_id', string='Sync Logs')
    
    _sql_constraints = [
        ('unique_company', 'unique(company_id)', 'Only one configuration per company is allowed!')
    ]

    # the scheduled actions that sync a source (the daily reset is not one: it always runs)
    _SYNC_CRONS = ('cron_sync_pos_orders', 'cron_sync_donations', 'cron_sync_api_donations', 'cron_sync_expenses',
                   'cron_sync_purchase_orders', 'cron_sync_transfers', 'cron_sync_welfare',
                   'cron_sync_microfinance', 'cron_sync_donation_in_kind')

    def _sync_crons(self):
        crons = self.env['ir.cron'].sudo().with_context(active_test=False)
        for xmlid in self._SYNC_CRONS:
            crons |= self.env.ref(f'bn_shariah_law.{xmlid}', raise_if_not_found=False) or crons.browse()
        return crons

    def _compute_next_sync_date(self):
        crons = self._sync_crons().filtered('active')
        for config in self:
            config.next_sync_date = min(crons.mapped('nextcall')) if crons else False

    def _apply_sync_frequency(self):
        """The scheduled syncs follow Sync Frequency: every day, every hour, or
        off (Manual Only: the Sync Now button)."""
        frequency = self[:1].sync_frequency or 'daily'
        values = {'active': frequency != 'manual'}
        if frequency != 'manual':
            values.update(interval_number=1, interval_type='hours' if frequency == 'hourly' else 'days')
        self._sync_crons().write(values)
        self.invalidate_recordset(['next_sync_date'])

    @api.model_create_multi
    def create(self, vals_list):
        configs = super().create(vals_list)
        if any('sync_frequency' in vals for vals in vals_list):
            configs._apply_sync_frequency()
        return configs

    def write(self, vals):
        result = super().write(vals)
        if 'sync_frequency' in vals:
            self._apply_sync_frequency()
        return result

    def action_sync_now(self):
        """Run every enabled sync now."""
        self.ensure_one()
        results = self.env['shariah.law'].with_company(self.company_id or self.env.company)._sync_all()
        synced = sum(result.get('records_synced', 0) for result in results.values())
        errors = [method for method, result in results.items() if result.get('error')]
        message = _("%s records synced.", synced)
        if errors:
            message += ' ' + _("%s source(s) failed, see View Logs.", len(errors))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'title': _('Shariah Law Sync'), 'message': message,
                       'type': 'warning' if errors else 'success', 'sticky': False,
                       'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}},
        }

    @api.model
    def get_config(self):
        """Get the configuration for the current company."""
        config = self.search([('company_id', '=', self.env.company.id)], limit=1)
        if not config:
            config = self.create({'company_id': self.env.company.id})
        return config

    def action_view_logs(self):
        """View sync logs."""
        return {
            'type': 'ir.actions.act_window',
            'name': _('Shariah Law Sync Logs'),
            'res_model': 'shariah.law.sync.log',
            'view_mode': 'tree,form',
            'domain': [('config_id', '=', self.id)],
            'target': 'current',
        }