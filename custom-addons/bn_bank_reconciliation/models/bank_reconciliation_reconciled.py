from odoo import fields, models, api, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools.sql import column_exists


class BankReconciliationReconciled(models.Model):
    _name = 'bank.reconciliation.reconciled'
    _description = 'Bank Reconciliation Reconciled Transaction'
    _order = 'reconciliation_date desc, id'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'description'

    master_id = fields.Many2one(
        'bank.reconciliation.master',
        string='Reconciliation Master',
        required=True,
        ondelete='cascade'
    )
    transaction_id = fields.Many2one(
        'bank.reconciliation.transaction',
        string='Original Transaction',
        required=True,
        ondelete='cascade'
    )
    company_id = fields.Many2one(
        'res.company',
        related='master_id.company_id',
        string='Company',
        store=True
    )
    currency_id = fields.Many2one(
        'res.currency',
        related='master_id.currency_id',
        string='Currency'
    )

    date = fields.Date(
        string='Transaction Date',
        required=True
    )
    description = fields.Text(
        string='Description',
        required=True
    )
    
    debit = fields.Monetary(
        string='Debit',
        currency_field='currency_id',
        help='Debit amount for this transaction',
        default=0.0
    )
    credit = fields.Monetary(
        string='Credit',
        currency_field='currency_id',
        help='Credit amount for this transaction',
        default=0.0
    )
    amount = fields.Monetary(
        string='Net Amount',
        compute='_compute_amount',
        store=True,
        currency_field='currency_id',
        help='Net amount (Debit - Credit)'
    )
    
    reference = fields.Char(
        string='Reference'
    )
    partner_id = fields.Many2one(
        'res.partner',
        string='Partner'
    )

    account_id = fields.Many2one(
        'account.account',
        string='Account',
        required=True,
        domain="[('deprecated', '=', False)]"
    )
    matched_move_id = fields.Many2one(
        'account.move',
        string='Reconciled Entry'
    )
    matched_move_line_id = fields.Many2one(
        'account.move.line',
        string='Reconciled Journal Item'
    )
    confidence_level = fields.Selection([
        ('high', 'High Match'),
        ('medium', 'Medium Match'),
        ('low', 'Low Match')
    ], string='Confidence Level', default='low')

    reconciled_by = fields.Many2one(
        'res.users',
        string='Reconciled By',
        required=True,
        default=lambda self: self.env.user
    )
    reconciliation_date = fields.Datetime(
        string='Reconciliation Date',
        required=True,
        default=fields.Datetime.now
    )

    notes = fields.Text(string='Notes')
    adjustment_type = fields.Selection([
        ('bank_charge', 'Bank Charge'),
        ('withholding_tax', 'Withholding Tax'),
        ('interest_income', 'Interest Income'),
        ('miscellaneous', 'Miscellaneous Expense'),
        ('transfer', 'Bank Transfer')
    ], string='Adjustment Type')
    
    is_posted = fields.Boolean(
        string='Is Posted',
        default=False,
        help='Indicates if this reconciled transaction has been posted to accounting'
    )
    reconciliation_move_id = fields.Many2one(
        'account.move',
        string='Reconciliation Entry',
        readonly=True,
        copy=False,
        help='Entry moving this line from the holding account to the Posted Account, '
             'created on Accept and posted by Validate & Complete'
    )
    
    journal_line_id = fields.Many2one(
        'account.move.line',
        string='Journal Entry Line',
        help='The journal entry line created for this reconciled transaction'
    )
    
    match_score = fields.Integer(
        string='Match Score',
        help='Score indicating how well this transaction matched',
        default=0
    )
    matched_by_amount = fields.Boolean(string='Matched by Amount', default=False)
    matched_by_reference = fields.Boolean(string='Matched by Reference', default=False)
    matched_by_partner = fields.Boolean(string='Matched by Partner', default=False)
    matched_by_invoice = fields.Boolean(string='Matched by Invoice', default=False)
    matched_by_date = fields.Boolean(string='Matched by Date', default=False)
    matched_by_description = fields.Boolean(string='Matched by Description', default=False)
    matched_by_manual = fields.Boolean(string='Matched Manually', default=False)
    # Unreconciling archives the record instead of deleting it
    active = fields.Boolean(string='Active', default=True)

    def init(self):
        # Only one live reconciled record per transaction; archived ones are history
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS bank_reconciliation_reconciled_active_transaction_uniq
            ON bank_reconciliation_reconciled (transaction_id) WHERE active
        """)
        # entries posted for statement lines with no entry in Odoo, made before
        # they were tagged: tagged, so unreconciling reverses them (on a new
        # database the column comes later, with account_move.py: nothing to tag)
        if not column_exists(self.env.cr, 'account_move', 'bank_reconciliation_created_id'):
            return
        self.env.cr.execute("""
            UPDATE account_move m
               SET bank_reconciliation_created_id = r.master_id
              FROM bank_reconciliation_reconciled r
             WHERE r.matched_move_id = m.id
               AND m.bank_reconciliation_created_id IS NULL
               AND m.narration::text LIKE '%%Bank Reconciliation:%%Transaction:%%'
        """)

    def _undo_created_moves(self, moves, reason):
        """Entries the reconciliation made are not needed any more: a draft
        one is cancelled, a posted one reversed (both stay, for the audit)."""
        moves = moves.filtered('bank_reconciliation_created_id')
        moves.filtered(lambda move: move.state == 'draft').button_cancel()
        posted = moves.filtered(lambda move: move.state == 'posted' and not move.reversal_move_id)
        if posted:
            posted._reverse_moves(default_values_list=[{
                'ref': _('Reversal of %(move)s: %(reason)s', move=move.name, reason=reason),
                'date': fields.Date.context_today(self),
            } for move in posted], cancel=True)

    @api.constrains('debit', 'credit')
    def _check_amounts(self):
        for record in self:
            if record.debit < 0 or record.credit < 0:
                raise ValidationError(_('Debit and Credit amounts cannot be negative.'))
            if record.debit == 0 and record.credit == 0:
                raise ValidationError(_('Debit and Credit cannot both be zero.'))

    @api.depends('debit', 'credit')
    def _compute_amount(self):
        for record in self:
            # money in (Credit on the statement) positive, as the Closing Balance
            record.amount = (record.credit or 0.0) - (record.debit or 0.0)

    def action_unreconcile(self):
        self.ensure_one()
        if self.master_id.state == 'completed':
            raise UserError(_('Cannot unreconcile from a completed reconciliation.'))
        
        # Statement lines matched together with one entry are unreconciled together
        group = self
        if self.matched_move_line_id:
            group |= self.search([
                ('master_id', '=', self.master_id.id),
                ('matched_move_line_id', '=', self.matched_move_line_id.id),
            ])

        # Reconciled records are never deleted: archive to keep the history
        group.write({'active': False})

        # The matched entry is the journal's own accounting entry: it is only
        # released for matching again, never cancelled or deleted.
        transactions = group.mapped('transaction_id')
        if transactions:
            released_lines = transactions._release_move_lines()
            transactions.write({
                'state': 'matched',
                'reconciled': False,
                'reconciled_date': False,
                'reconciled_by': False,
            })
            if len(group) > 1 or len(released_lines.mapped('move_id')) > 1:
                # Only one entry is kept as the pending match of one statement line,
                # so a match against several entries or of several lines has to be
                # done again
                for transaction in transactions:
                    transaction.action_reject_match()

        # Entries the reconciliation created for these lines are not needed any more
        self._undo_created_moves(group.mapped('matched_move_id') | group.mapped('reconciliation_move_id'),
                                 _('unreconciled'))
        
        return True

    def _check_bank_side(self):
        """Each line must be matched with the bank side of its entry: never a
        receivable or payable item, and a debit for money in (Credit on the
        statement), a credit for money out. Otherwise the reconciliation entry
        would move the wrong account, the wrong way."""
        wrong = self.filtered(lambda r: r.matched_move_line_id and (
            r.matched_move_line_id.account_id.account_type in ('asset_receivable', 'liability_payable')
            or (r.transaction_id.credit > r.transaction_id.debit) != (r.matched_move_line_id.balance > 0)
        ))
        if wrong:
            raise UserError(_(
                'These lines are matched with the wrong item of their journal entry (a receivable or '
                'payable item, or the wrong side). Reject or unreconcile them and match them again:\n%s'
            ) % '\n'.join('- %s: %s %s' % (
                r.description, r.matched_move_id.display_name, r.matched_move_line_id.account_id.display_name
            ) for r in wrong[:20]))

    def _create_reconciliation_move(self):
        """Move each line's amount from the account holding it (the account of
        the matched journal item) to the Posted Account, on the analytic accounts
        of the matched item: when the holding account was debited it is credited
        and the Posted Account debited, and vice versa. The entry stays in draft
        until Validate & Complete posts it."""
        for record in self:
            master = record.master_id
            line = record.matched_move_line_id
            # Nothing to move when the entry is already on the Posted Account
            if record.reconciliation_move_id or not line.balance or line.account_id == master.posted_account_id:
                continue
            record._check_bank_side()
            amount = master.currency_id.round(abs(record.amount))
            holding_side, bank_side = ('credit', 'debit') if line.balance > 0 else ('debit', 'credit')
            common = {
                'is_bank_reconciled': True,
                'bank_reconciliation_id': master.id,
                'bank_reconciliation_date': master.date,
                'analytic_distribution': line.analytic_distribution or False,
            }
            # The reference names the original entry this line was matched with
            reference = '%s - %s' % (master.name, line.move_id.ref or line.move_id.name)
            record.reconciliation_move_id = self.env['account.move'].create({
                'journal_id': master.journal_id.id,
                'date': record.date or master.date,
                'ref': reference,
                'company_id': master.company_id.id,
                'narration': _('Bank Reconciliation: %s - Statement line: %s %s') % (
                    master.name, record.reference or '', record.description),
                'bank_reconciliation_created_id': master.id,
                'line_ids': [
                    (0, 0, dict(common, account_id=line.account_id.id,
                                name=_('Reconciliation: %s') % reference, **{holding_side: amount})),
                    (0, 0, dict(common, account_id=master.posted_account_id.id,
                                name=_('Contra - %s') % reference, **{bank_side: amount})),
                ],
            })

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # Strict duplicate check - prevent any duplicate creation
            if vals.get('transaction_id'):
                existing = self.search([
                    ('transaction_id', '=', vals['transaction_id'])
                ], limit=1)
                if existing:
                    raise UserError(_(
                        'This transaction (ID: %s) is already reconciled. '
                        'Cannot create another reconciled record.'
                    ) % vals['transaction_id'])

            if 'amount' in vals and 'debit' not in vals and 'credit' not in vals:
                if vals['amount'] >= 0:
                    vals['credit'] = vals['amount']
                    vals['debit'] = 0.0
                else:
                    vals['credit'] = 0.0
                    vals['debit'] = abs(vals['amount'])

            if vals.get('transaction_id'):
                transaction = self.env['bank.reconciliation.transaction'].browse(vals['transaction_id'])
                if transaction.exists():
                    vals['match_score'] = transaction.match_score or 0
                    vals['matched_by_amount'] = transaction.matched_by_amount or False
                    vals['matched_by_reference'] = transaction.matched_by_reference or False
                    vals['matched_by_partner'] = transaction.matched_by_partner or False
                    vals['matched_by_invoice'] = transaction.matched_by_invoice or False
                    vals['matched_by_date'] = transaction.matched_by_date or False
                    vals['matched_by_description'] = transaction.matched_by_description or False
                    vals['matched_by_manual'] = transaction.matched_by_manual or False
        records = super().create(vals_list)
        for record in records:
            if record.master_id and record.master_id.state == 'completed':
                record.is_posted = True
        return records

    def write(self, vals):
        if 'amount' in vals and 'debit' not in vals and 'credit' not in vals:
            if vals['amount'] >= 0:
                vals['credit'] = vals['amount']
                vals['debit'] = 0.0
            else:
                vals['credit'] = 0.0
                vals['debit'] = abs(vals['amount'])
        return super(BankReconciliationReconciled, self).write(vals)

    def unlink(self):
        raise UserError(_('You cannot delete a reconciled transaction.'))