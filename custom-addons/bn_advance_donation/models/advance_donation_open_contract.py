"""Open Contract settled in the POS.

An open contract is an amount the donor gives in advance, with no product.
Its lines are not computed: each one is made from a POS order line when the
cashier settles an order against the contract (see pos_order.py). The donor's
paid receipts fund the contract (slip usage lines); every line uses that
funding, and with an active credit limit a line may go beyond it on credit,
which the donor's next receipts pay back.

Open contracts made before this flow (``is_legacy_open_contract``) keep their
single computed line, used by Welfare, Microfinance and Livestock.
"""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

MANAGER_GROUP = 'bn_advance_donation.group_adv_don_manager'
POS_GROUP = 'bn_advance_donation.advance_donation_pos_action_group'
# the extra_data key of the POS order settled against an open contract
POS_KEY = 'advance_donation_oc'
CREDIT_FIELDS = {'credit_limit_active', 'credit_limit'}

# What a POS open contract never has: it is an amount, not products
POS_OPEN_CONTRACT_EMPTY = {
    'product_id': False,
    'amount_percentage': 100.0,
    'no_of_product': 1,
    'total_no_of_product': 1,
    'service_charges': False,
    'service_charge_product_id': False,
    'service_charge_amount': 0.0,
}


class AdvanceDonationOpenContract(models.Model):
    _inherit = 'advance.donation'

    is_legacy_open_contract = fields.Boolean(
        'Legacy Open Contract', copy=False, readonly=True,
        help='Open contract made before the POS settlement: it keeps its single computed line.')
    is_pos_open_contract = fields.Boolean(
        'Settled in POS', compute='_compute_is_pos_open_contract', store=True,
        help='Open contract whose lines come from POS orders.')

    credit_limit_active = fields.Boolean(
        'Credit Allowed', tracking=True,
        help='When on, POS orders may go beyond the balance up to the credit limit (the cashier is warned). '
             'When off, no credit: orders use the balance only.')
    credit_limit = fields.Monetary('Credit Limit', currency_field='currency_id', tracking=True)

    oc_funded_amount = fields.Monetary(
        'Funded', currency_field='currency_id', compute='_compute_open_contract_amounts',
        help="The donor's receipts used by this contract.")
    oc_used_amount = fields.Monetary(
        'Used', currency_field='currency_id', compute='_compute_open_contract_amounts',
        help='Total of the lines settled from POS orders.')
    oc_balance = fields.Monetary(
        'Balance', currency_field='currency_id', compute='_compute_open_contract_amounts',
        help='Funded amount not used yet.')
    oc_credit_used = fields.Monetary(
        'Credit Used', currency_field='currency_id', compute='_compute_open_contract_amounts',
        search='_search_oc_credit_used',
        help='Lines settled on credit, not paid by receipts yet.')
    oc_available = fields.Monetary(
        'Available', currency_field='currency_id', compute='_compute_open_contract_amounts',
        help='What POS orders can still use: the balance plus the unused credit when credit is allowed.')
    is_closed = fields.Boolean('Closed', copy=False, readonly=True, tracking=True,
                               help='A closed contract is no longer offered in the POS.')
    closed_date = fields.Datetime('Closed On', copy=False, readonly=True)
    closed_by_id = fields.Many2one('res.users', 'Closed By', copy=False, readonly=True)
    close_remarks = fields.Text('Closing Remarks', copy=False, readonly=True, tracking=True)
    pos_order_ids = fields.One2many('pos.order', 'advance_donation_id', string='POS Orders', readonly=True)
    pos_order_count = fields.Integer('POS Order Count', compute='_compute_pos_order_count')
    oc_unfunded_amount = fields.Monetary(
        'To Fund', currency_field='currency_id', compute='_compute_open_contract_amounts',
        help='What receipts can still add: the contract amount (or the used amount when it is higher) '
             'less the funded amount.')

    @api.depends('contract_type', 'is_legacy_open_contract')
    def _compute_is_pos_open_contract(self):
        for rec in self:
            rec.is_pos_open_contract = rec.contract_type == 'open_contract' and not rec.is_legacy_open_contract

    @api.depends('donation_slip_usage_lines.usage_amount', 'advance_donation_lines.amount',
                 'advance_donation_lines.service_charge_amount', 'advance_donation_lines.paid_amount',
                 'advance_donation_lines.remaining_amount', 'credit_limit_active', 'credit_limit',
                 'total_product_amount')
    def _compute_open_contract_amounts(self):
        for rec in self:
            lines = rec.advance_donation_lines
            funded = sum(rec.donation_slip_usage_lines.mapped('usage_amount'))
            used = sum(lines.mapped('amount')) + sum(lines.mapped('service_charge_amount'))
            paid = sum(lines.mapped('paid_amount'))
            credit_used = sum(lines.mapped('remaining_amount'))
            balance = funded - paid
            credit_left = max((rec.credit_limit or 0.0) - credit_used, 0.0) if rec.credit_limit_active else 0.0
            rec.oc_funded_amount = funded
            rec.oc_used_amount = used
            rec.oc_balance = balance
            rec.oc_credit_used = credit_used
            rec.oc_available = max(balance, 0.0) + credit_left
            rec.oc_unfunded_amount = max(max(rec.total_product_amount, used) - funded, 0.0)

    def _search_oc_credit_used(self, operator, value):
        """Contracts by what their lines owe on credit (Credit Recovery filter)."""
        ops = {'>': '>', '>=': '>=', '<': '<', '<=': '<=', '=': '=', '!=': '<>'}
        if operator not in ops:
            raise UserError(_('Unsupported search on Credit Used: %s') % operator)
        self.env['advance.donation.lines'].flush_model(['advance_donation_id', 'remaining_amount'])
        self.flush_model(['contract_type'])
        self.env.cr.execute("""
            SELECT d.id FROM advance_donation d
              LEFT JOIN advance_donation_lines l ON l.advance_donation_id = d.id
             WHERE d.contract_type = 'open_contract'
             GROUP BY d.id
            HAVING COALESCE(SUM(l.remaining_amount), 0) """ + ops[operator] + """ %s""", [value or 0.0])
        return [('id', 'in', [row[0] for row in self.env.cr.fetchall()])]

    # ------------------------------------------------------------------
    # Create / write
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('contract_type') == 'open_contract' and not vals.get('is_legacy_open_contract'):
                vals.update(POS_OPEN_CONTRACT_EMPTY)
        return super().create(vals_list)

    def write(self, vals):
        if CREDIT_FIELDS & set(vals) and not self.env.su and not self.env.user.has_group(MANAGER_GROUP):
            if self.filtered(lambda r: r.state != 'draft'):
                raise AccessError(_('Only Advance Donation managers can change the credit limit once the '
                                    'contract is sent for approval.'))
        # a POS open contract keeps no product, whatever is sent
        becomes_open = vals.get('contract_type') == 'open_contract'
        stays_other = 'contract_type' in vals and not becomes_open
        pos = self.filtered(lambda r: not r.is_legacy_open_contract and (
            becomes_open or (r.is_pos_open_contract and not stays_other)))
        if pos and pos != self:
            return super(AdvanceDonationOpenContract, self - pos).write(vals) and pos.write(vals)
        if pos:
            empty = POS_OPEN_CONTRACT_EMPTY if becomes_open else {
                k: v for k, v in POS_OPEN_CONTRACT_EMPTY.items() if k in vals}
            vals = dict(vals, **empty)
        return super().write(vals)

    @api.onchange('contract_type')
    def _onchange_contract_type(self):
        res = super()._onchange_contract_type()
        if self.contract_type == 'open_contract' and not self.is_legacy_open_contract:
            self.update(POS_OPEN_CONTRACT_EMPTY)
        return res

    @api.constrains('credit_limit', 'credit_limit_active')
    def _check_credit_limit(self):
        for rec in self:
            if rec.credit_limit < 0:
                raise UserError(_('The credit limit of %s cannot be negative.') % rec.name)
            if rec.credit_limit_active and rec.credit_limit <= 0:
                raise UserError(_('Set a credit limit above zero on %s, or turn credit off.') % rec.name)

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def compute_donation(self):
        if self.filtered('is_pos_open_contract'):
            raise UserError(_('The lines of an open contract are not computed: they are made from the POS '
                              'orders settled against it.'))
        return super().compute_donation()

    def action_send_for_approval(self):
        pos_contracts = self.filtered('is_pos_open_contract')
        if pos_contracts:
            pos_contracts._check_donation_state(('draft',), _('Send for Approval'))
            for rec in pos_contracts:
                if rec.total_product_amount <= 0:
                    raise UserError(_('Enter the contract amount of %s before sending it for approval.') % rec.name)
            pos_contracts.write({'state': 'approval_1'})
        others = self - pos_contracts
        return super(AdvanceDonationOpenContract, others).action_send_for_approval() if others else True

    def allocate_payment(self, amount, receipt_ids):
        """A POS open contract is funded by the donor's receipts (no lines to pay):
        the receipts' amount is first used for the lines settled on credit, the
        rest stays as the contract's balance."""
        self.ensure_one()
        if not self.is_pos_open_contract:
            return super().allocate_payment(amount, receipt_ids)
        self._check_donation_state(('approved',), _('Add Payment'))
        currency = self.currency_id
        if amount <= 0:
            raise UserError(_('Payment amount must be positive.'))
        Receipt = self.env['advance.donation.receipt']
        receipts = Receipt.browse(receipt_ids)
        foreign = receipts.filtered(lambda r: r.donor_id != self.donor_id or r.state != 'paid')
        if foreign:
            raise UserError(_('Only paid receipts of the donor %(donor)s can be used (not %(receipts)s).') % {
                'donor': self.donor_id.display_name, 'receipts': ', '.join(foreign.mapped('name'))})
        if currency.compare_amounts(amount, self.oc_unfunded_amount) > 0:
            raise UserError(_('%(name)s can take %(left)s more (contract amount %(total)s, funded %(funded)s).') % {
                'name': self.name, 'left': self.oc_unfunded_amount, 'total': self.total_product_amount,
                'funded': self.oc_funded_amount})

        to_allocate = amount
        Usage = self.env['advance.donation.slip.usage']
        for receipt in receipts.sorted(lambda r: (r.date, r.id)):
            if currency.is_zero(to_allocate):
                break
            receipt._compute_amount()
            use = min(receipt.remaining_amount, to_allocate)
            if use <= 0:
                continue
            Usage.create({
                'advance_donation_id': self.id,
                'donation_slip_id': receipt.id,
                'usage_amount': use,
                'receipt_date': fields.Date.today(),
                'receipt_remaining_amount': receipt.remaining_amount - use,
            })
            to_allocate -= use
            if receipt not in self.donation_slip_ids:
                self.write({'donation_slip_ids': [(4, receipt.id)]})
            receipt.write({'update_used_amount': not receipt.update_used_amount})
        if currency.compare_amounts(to_allocate, 0.0) > 0:
            raise UserError(_('The selected receipts have %s less than the payment amount.') % to_allocate)
        self._oc_settle_credit()
        return True

    def _oc_pos_deposit(self, receipts, reference):
        """Money the donor gave at the POS for this contract (paid receipts of
        the deposit order): it is added to the contract, paying its credit
        first. A deposit beyond the contract amount raises the amount."""
        self.ensure_one()
        self.env.cr.execute('SELECT id FROM advance_donation WHERE id = %s FOR UPDATE', [self.id])
        self.invalidate_recordset()
        if not self.is_pos_open_contract or self.state != 'approved' or self.is_closed:
            raise UserError(_('%s is not an approved, open contract settled in the POS.') % self.name)
        for receipt in receipts:
            receipt._compute_amount()
        currency = self.currency_id
        amount = sum(receipts.mapped('remaining_amount'))
        if currency.compare_amounts(amount, 0.0) <= 0:
            return
        beyond = amount - self.oc_unfunded_amount
        if currency.compare_amounts(beyond, 0.0) > 0:
            old = self.total_product_amount
            self.sudo().write({'total_product_amount': old + beyond})
            self.message_post(body=_('Contract amount raised from %(old)s to %(new)s by the POS deposit %(ref)s.') % {
                'old': old, 'new': old + beyond, 'ref': reference})
        self.allocate_payment(amount, receipts.ids)
        self.message_post(body=_('POS deposit %(ref)s added %(amount)s (receipts %(receipts)s).') % {
            'ref': reference, 'amount': amount, 'receipts': ', '.join(receipts.mapped('name'))})

    def _oc_pos_deposit_release(self, receipts, reason):
        """The POS deposit is taken back: its receipts leave the contract,
        only while the contract has not used that money."""
        self.ensure_one()
        self.env.cr.execute('SELECT id FROM advance_donation WHERE id = %s FOR UPDATE', [self.id])
        self.invalidate_recordset()
        usages = self.donation_slip_usage_lines.filtered(lambda u: u.donation_slip_id in receipts)
        amount = sum(usages.mapped('usage_amount'))
        if not usages:
            return
        if self.currency_id.compare_amounts(amount, self.oc_balance) > 0:
            raise UserError(_(
                'The deposit (%(amount)s) cannot be taken back: %(name)s has already used it (balance %(balance)s).',
                amount=amount, name=self.name, balance=max(self.oc_balance, 0.0)))
        usages.unlink()
        gone = receipts & self.donation_slip_ids
        if gone:
            self.write({'donation_slip_ids': [(3, r.id) for r in gone]})
        for receipt in receipts:
            receipt._compute_amount()
        self.message_post(body=_('POS deposit taken back (%(reason)s): %(amount)s removed from the contract.') % {
            'reason': reason, 'amount': amount})

    def _oc_settle_credit(self):
        """Pay the lines settled on credit (oldest first) from the balance."""
        for rec in self:
            currency = rec.currency_id
            balance = rec.oc_balance
            lines = rec.advance_donation_lines.filtered(lambda l: currency.compare_amounts(l.remaining_amount, 0.0) > 0)
            for line in lines.sorted(lambda l: (l.date or fields.Date.today(), l.id)):
                if currency.compare_amounts(balance, 0.0) <= 0:
                    break
                pay = min(balance, line.remaining_amount)
                line.sudo().write({'paid_amount': line.paid_amount + pay,
                                   'remaining_amount': line.remaining_amount - pay})
                balance -= pay

    def action_cancel_payment(self):
        """A POS open contract gives back its unused balance to the donor: the
        last receipts used are released first."""
        self.ensure_one()
        if not self.is_pos_open_contract:
            return super().action_cancel_payment()
        self._check_donation_state(('draft', 'approval_1', 'approval_2', 'approved'), _('Cancel Payment'))
        currency = self.currency_id
        to_release = self.oc_balance
        if currency.compare_amounts(to_release, 0.0) <= 0:
            raise UserError(_('%s has no unused balance to give back.') % self.name)
        released = 0.0
        touched = self.env['advance.donation.receipt']
        for usage in self.donation_slip_usage_lines.sorted(lambda u: (u.id,), reverse=True):
            if currency.is_zero(to_release - released):
                break
            take = min(usage.usage_amount, to_release - released)
            touched |= usage.donation_slip_id
            if currency.compare_amounts(take, usage.usage_amount) >= 0:
                usage.unlink()
            else:
                usage.write({'usage_amount': usage.usage_amount - take})
            released += take
        still_used = self.donation_slip_usage_lines.donation_slip_id
        gone = self.donation_slip_ids - still_used
        if gone:
            self.write({'donation_slip_ids': [(3, r.id) for r in gone]})
        for receipt in touched:
            receipt._compute_amount()
        if released > 0 and self.donor_id:
            journal = self.env.company._get_advance_donation_journal()
            self.env['account.payment'].sudo().create({
                'payment_type': 'outbound',
                'partner_type': 'customer',
                'partner_id': self.donor_id.id,
                'amount': released,
                'currency_id': self.currency_id.id,
                'date': fields.Date.today(),
                'ref': f'Cancelled payment for {self.name}',
                'journal_id': journal.id,
            })
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'advance.donation',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
            'context': self.env.context,
        }

    # ------------------------------------------------------------------
    # Credit check (used by the POS)
    # ------------------------------------------------------------------
    def _oc_check_amount(self, amount):
        """What an order of ``amount`` may do on this contract:
        ``ok`` within the balance, ``warn`` beyond it on credit, ``block``
        beyond what is available (no credit, or above the credit limit)."""
        self.ensure_one()
        currency = self.currency_id
        balance = max(self.oc_balance, 0.0)
        values = {'balance': balance, 'available': self.oc_available, 'credit_limit': self.credit_limit,
                  'credit_used': self.oc_credit_used, 'credit_active': self.credit_limit_active}
        if currency.compare_amounts(amount, balance) <= 0:
            return dict(values, status='ok', message='')
        if currency.compare_amounts(amount, self.oc_available) <= 0:
            return dict(values, status='warn', message=_(
                '%(name)s has a balance of %(balance)s: %(credit)s will be on credit '
                '(credit limit %(limit)s, already used %(used)s).') % {
                'name': self.name, 'balance': balance, 'credit': amount - balance,
                'limit': self.credit_limit, 'used': self.oc_credit_used})
        if not self.credit_limit_active:
            message = _('%(name)s has a balance of %(balance)s and allows no credit.') % {
                'name': self.name, 'balance': balance}
        else:
            message = _('%(name)s can use %(available)s (balance %(balance)s plus the credit left).') % {
                'name': self.name, 'available': self.oc_available, 'balance': balance}
        return dict(values, status='block', message=message)

    # ------------------------------------------------------------------
    # POS: the donor's contracts and the amount check
    # ------------------------------------------------------------------
    def _compute_pos_order_count(self):
        counts = dict(self.env['pos.order'].sudo()._read_group(
            [('advance_donation_id', 'in', self.ids)], ['advance_donation_id'], ['__count']))
        for rec in self:
            rec.pos_order_count = counts.get(rec, 0)

    def action_view_pos_orders(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('POS Orders'),
            'res_model': 'pos.order',
            'view_mode': 'tree,form',
            'domain': [('advance_donation_id', '=', self.id)],
            'context': {'create': False},
        }

    @api.model
    def _check_pos_access(self):
        if not self.env.su and not self.env.user.has_group(POS_GROUP):
            raise AccessError(_('Only cashiers of the Advance Donation POS Action can use open contracts.'))

    @api.model
    def _pos_contract_domain(self, partner_id):
        return [('donor_id', '=', partner_id), ('is_pos_open_contract', '=', True),
                ('state', '=', 'approved'), ('is_closed', '=', False)]

    def _pos_contract_data(self):
        self.ensure_one()
        return {
            'id': self.id, 'name': self.name, 'donor_id': self.donor_id.id,
            'category': self.category_id.display_name or '',
            'contract_amount': self.total_product_amount,
            'balance': max(self.oc_balance, 0.0), 'available': self.oc_available,
            'credit_active': self.credit_limit_active, 'credit_limit': self.credit_limit,
            'credit_used': self.oc_credit_used,
            # what the POS form offers: the category's products, else (empty) any product it sells
            'product_ids': self.category_id.category_lines.product_id.ids,
        }

    @api.model
    def get_pos_open_contracts(self, partner_id, deposit=False):
        """The donor's approved, open contracts that can still pay something;
        for a deposit, all of them (an empty contract can take money)."""
        self._check_pos_access()
        contracts = self.sudo().search(self._pos_contract_domain(partner_id), order='approved_date, id')
        return [c._pos_contract_data() for c in contracts
                if deposit or c.currency_id.compare_amounts(c.oc_available, 0.0) > 0]

    @api.model
    def bn_pos_oc_contracts(self, session_id=False):
        """Every open contract the POS can use, with their donors: kept on the
        POS, so open contracts still work while the server cannot be reached."""
        if not self.env.su and not self.env.user.has_group(POS_GROUP):
            # a cashier without the right gets nothing, without an access error logged on every POS load
            return {'no_access': True, 'contracts': [], 'partners': []}
        # all of them, also the empty ones: a deposit can be taken offline too
        contracts = self.sudo().search([
            ('is_pos_open_contract', '=', True), ('state', '=', 'approved'), ('is_closed', '=', False),
        ], order='approved_date, id')
        donors = contracts.donor_id
        session = self.env['pos.session'].browse(session_id).exists()
        if session:
            partner_fields = session._loader_params_res_partner()['search_params']['fields']
        else:
            partner_fields = ['name', 'mobile', 'phone', 'email']
        return {'contracts': [c._pos_contract_data() for c in contracts],
                'partners': donors.read(partner_fields) if donors else []}

    @api.model
    def check_pos_amount(self, contract_id, partner_id, amount):
        """``ok`` / ``warn`` / ``block`` for paying ``amount`` of the donor's
        order from the contract."""
        self._check_pos_access()
        contract = self.sudo().search([('id', '=', contract_id)] + self._pos_contract_domain(partner_id))
        if not contract:
            return {'status': 'block', 'message': _('This open contract cannot be used for this donor any '
                                                    'more (closed, not approved or another donor).')}
        return dict(contract._oc_check_amount(amount), contract=contract._pos_contract_data())

    # ------------------------------------------------------------------
    # Close / reopen (managers, with remarks)
    # ------------------------------------------------------------------
    def _oc_check_manager(self, action):
        if not self.env.su and not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_('Only Advance Donation managers can %s an open contract.') % action)

    def action_open_oc_close_wizard(self):
        self.ensure_one()
        mode = 'reopen' if self.is_closed else 'close'
        self._oc_check_manager(_('close') if mode == 'close' else _('reopen'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Close %s') % self.name if mode == 'close' else _('Reopen %s') % self.name,
            'res_model': 'advance.donation.oc.close.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_advance_donation_id': self.id, 'default_mode': mode},
        }

    def action_oc_close(self, remarks):
        """Close POS open contracts: no longer offered in the POS. What is
        left (unused balance, credit still owed) stays on the contract: the
        balance can be given back with Cancel Payment, the credit recovered
        with Add Payment."""
        self._oc_check_manager(_('close'))
        remarks = (remarks or '').strip()
        if not remarks:
            raise UserError(_('Give the reason the contract is closed.'))
        for rec in self:
            if not rec.is_pos_open_contract or rec.state != 'approved' or rec.is_closed:
                raise UserError(_('Only an approved open contract that is not closed can be closed (%s).') % rec.name)
            rec.write({'is_closed': True, 'closed_date': fields.Datetime.now(), 'closed_by_id': self.env.uid,
                       'close_remarks': remarks})
            rec.message_post(body=_(
                'Contract closed: %(remarks)s. Balance left %(balance)s, credit still owed %(credit)s.',
                remarks=remarks, balance=rec.oc_balance, credit=rec.oc_credit_used))
        return True

    def action_oc_reopen(self, remarks):
        self._oc_check_manager(_('reopen'))
        remarks = (remarks or '').strip()
        if not remarks:
            raise UserError(_('Give the reason the contract is reopened.'))
        for rec in self:
            if not rec.is_closed:
                raise UserError(_('%s is not closed.') % rec.name)
            rec.write({'is_closed': False, 'closed_date': False, 'closed_by_id': False, 'close_remarks': False})
            rec.message_post(body=_('Contract reopened: %s') % remarks)
        return True


class AdvanceDonationOcCloseWizard(models.TransientModel):
    _name = 'advance.donation.oc.close.wizard'
    _description = 'Close / Reopen Open Contract'

    advance_donation_id = fields.Many2one('advance.donation', required=True, readonly=True, ondelete='cascade')
    mode = fields.Selection([('close', 'Close'), ('reopen', 'Reopen')], required=True, readonly=True)
    currency_id = fields.Many2one(related='advance_donation_id.currency_id')
    oc_balance = fields.Monetary(related='advance_donation_id.oc_balance', string='Balance Left')
    oc_credit_used = fields.Monetary(related='advance_donation_id.oc_credit_used', string='Credit Still Owed')
    remarks = fields.Text('Remarks', required=True)

    def action_confirm(self):
        self.ensure_one()
        if self.mode == 'close':
            self.advance_donation_id.action_oc_close(self.remarks)
        else:
            self.advance_donation_id.action_oc_reopen(self.remarks)
        return {'type': 'ir.actions.act_window_close'}
