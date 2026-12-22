from odoo import models, fields, api, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.sql import column_exists, create_column, table_exists

import logging
from odoo.addons.bn_profile_management.models.partner_tag_domain import tag_domain

_logger = logging.getLogger(__name__)

TREASURY_GROUP = 'bn_pos_cheque.pos_cheque_menu_group'
POS_GROUP = 'bn_direct_deposit.direct_deposit_pos_action_group'

status_selection = [
    ('draft', 'Draft'),
    ('clear', 'Clear'),
    ('not_clear', 'Not Clear'),
]


class DirectDeposit(models.Model):
    _name = 'direct.deposit'
    _inherit = ['step.activity.mixin', 'mail.thread', 'mail.activity.mixin', 'pos.link.mixin']
    _description = "Direct Deposit"
    _order = "id desc"

    favor = fields.Char('favor')
    cnic_no = fields.Char('CNIC No.', size=15)
    bank_id = fields.Many2one('account.journal', string="Bank")
    donor_id = fields.Many2one('res.partner', string="Donor", domain=tag_domain('donor'))
    microfinance_id = fields.Many2one('microfinance', string="Microfinance")
    user_id = fields.Many2one('res.users', string="Created By", default=lambda self: self.env.user)
    # the Branch of the POS shop it was made at; made in the back office: the user's branch
    analytic_account_id = fields.Many2one('account.analytic.account', string="Branch Location",
                                          compute='_compute_branch', store=True, readonly=True, index='btree_not_null')

    @api.depends('pos_analytic_account_id', 'user_id')
    def _compute_branch(self):
        for rec in self:
            rec.analytic_account_id = rec.pos_analytic_account_id or rec.user_id.employee_id.analytic_account_id
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id)
    country_code_id = fields.Many2one(related='donor_id.country_code_id', string="Country Code", store=True)
    address = fields.Char('Address')
    name = fields.Char('Name', default="New")
    transaction_ref = fields.Char('Transaction Reference')
    pos_offline_ref = fields.Char('POS Offline Reference', index='btree_not_null', copy=False, readonly=True,
                                  help="Given by the POS to a deposit recorded while offline: "
                                       "sent again, the same deposit is returned.")
    payment_type = fields.Selection([
        ('cash', 'Cash'),
        ('cheque', 'Cheque'),
        ('directdeposit', 'Direct Deposit'),
    ], string="Payment Type", default='directdeposit')
    remarks = fields.Text('Remarks')
    customer_note = fields.Char('Customer Note', compute='_compute_customer_note', store=True)

    @api.depends('direct_deposit_line_ids.remarks')
    def _compute_customer_note(self):
        # the POS sends the customer note of each order line as the line's remarks;
        # the deposit shows them together, as the POS order does
        for rec in self:
            notes = (line.remarks.strip() for line in rec.direct_deposit_line_ids if line.remarks)
            rec.customer_note = ', '.join(note for note in notes if note) or False

    def _auto_init(self):
        # fill the new column from the line notes in SQL, so the upgrade
        # doesn't recompute it for every existing deposit through the ORM
        # (a new database has no table yet: nothing to fill)
        if table_exists(self.env.cr, 'direct_deposit') \
                and not column_exists(self.env.cr, 'direct_deposit', 'customer_note'):
            create_column(self.env.cr, 'direct_deposit', 'customer_note', 'varchar')
            self.env.cr.execute("""
                UPDATE direct_deposit d
                   SET customer_note = l.note
                  FROM (
                        SELECT direct_deposit_id, string_agg(btrim(remarks), ', ' ORDER BY id) AS note
                          FROM direct_deposit_line
                         WHERE btrim(remarks) != ''
                      GROUP BY direct_deposit_id
                       ) l
                 WHERE d.id = l.direct_deposit_id
            """)
        return super()._auto_init()

    transfer_to_dhs=fields.Boolean('Transfer to DHS', default=False)

    state = fields.Selection(selection=status_selection, string="Status", default="draft")

    amount = fields.Monetary('Amount', currency_field='currency_id')
    service_charges = fields.Monetary('Service Charges', currency_field='currency_id')

    move_id = fields.Many2one('account.move', string="Journal Entry")
    picking_id = fields.Many2one('stock.picking', string="Picking")

    mobile = fields.Char(related='donor_id.mobile', string="Mobile No.", size=10)

    dhs_ids = fields.One2many('donation.home.service', 'direct_deposit_id', string="Donation Home Service Records")
    # counted without Home Service rights, so Treasury can open the deposit
    dhs_count = fields.Integer(string="DHS Records", compute='_compute_dhs_count')

    direct_deposit_line_ids = fields.One2many('direct.deposit.line', 'direct_deposit_id', string="Direct Deposit Lines")
    # program modules (bn_welfare, bn_medical_equipment) add their own type
    source_model = fields.Selection([
        ('microfinance', 'Microfinance'),
        ('donation_home_service', 'Donation Home Service'),
    ], string="Source Type")
    source_record_id = fields.Integer(string="Source Record ID")

    # ---------- CLEAR NOTIFICATION ----------
    def _build_dd_receipt_message(self):
        self.ensure_one()
        Notifier = self.env['donor.notifier']
        currency = self.currency_id
        items = '\n'.join('%s x %s = %s' % (Notifier._fmt_qty(line.quantity), line.product_id.name or '-',
                                              Notifier._fmt_amount(line.amount * line.quantity, currency))
                          for line in self.direct_deposit_line_ids)
        amount = Notifier._fmt_amount(self.amount, currency)
        return Notifier._receipt_message(
            self, 'donation', donor=self.donor_id.name, reference=self.name, amount=amount, items=items,
            details='Amount: %s' % amount + ('\nItems:\n%s' % items if items else ''))

    def _send_clear_notification(self):
        """Donation receipt to the donor when the direct deposit is cleared:
        WhatsApp first, SMS fallback (donor.notifier)."""
        self.ensure_one()
        message = self._build_dd_receipt_message()
        return self.env['donor.notifier']._send(
            self, self.donor_id,
            lambda link: message + (f"\n\nReceipt: {link}" if link else ''),
            report_name='bn_direct_deposit.report_direct_deposit_dn',
            filename=f"Receipt_{self.name.replace('/', '_')}.pdf")

    def _get_donor_account_lines(self):
        """Lines paid into the donor's advance donation account."""
        self.ensure_one()
        return self.direct_deposit_line_ids.filtered(
            lambda l: l.product_id and (
                l.product_id.is_advance_donation
                or (l.product_id.name or '').strip() == 'Donor A/c'
            )
        )

    def _get_non_donor_lines(self):
        donor_lines = self._get_donor_account_lines()
        return self.direct_deposit_line_ids - donor_lines

    def _create_advance_donation_receipts(self):
        """For every advance donation line on this direct deposit, create a
        paid advance.donation.receipt. Only runs when the deposit is
        cleared - not at creation time."""
        self.ensure_one()
        donor_lines = self._get_donor_account_lines()
        Receipt = self.env['advance.donation.receipt'].sudo()
        created = Receipt

        for line in donor_lines:
            amount = line.amount * line.quantity
            if amount <= 0:
                continue

            receipt = Receipt.create({
                'donor_id': self.donor_id.id,
                'amount': amount,
                'product_id': line.product_id.id,
                'payment_type': self.payment_type or 'directdeposit',
                'date': fields.Date.today(),
                'direct_deposit_id': self.id,
                'remarks': _('Auto-created from Direct Deposit %s') % self.name,
                'state': 'paid',
                # made at the POS session / POS of the deposit
                **self._pos_link_vals(),
            })
            created |= receipt

        return created

    def _check_duplicate_transaction_ref(self, transaction_ref):
        """Return the existing direct.deposit record (if any) that already
        uses this transaction reference. Used to block a second Direct
        Deposit payment from being made with the same transaction_ref."""
        transaction_ref = (transaction_ref or '').strip()
        if not transaction_ref:
            return self.env['direct.deposit']

        return self.sudo().search([
            ('transaction_ref', '=', transaction_ref),
        ], limit=1)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code('direct_deposit') or 'New'

            # the donee of a microfinance request is the donor of its deposit
            if vals.get('microfinance_id') and not vals.get('donor_id'):
                mf = self.env['microfinance'].sudo().browse(vals['microfinance_id'])
                if mf.donee_id:
                    vals['donor_id'] = mf.donee_id.id

        return super().create(vals_list)

    def calculate_amount(self):
        for rec in self:
            rec.amount = sum(line.amount * line.quantity for line in rec.direct_deposit_line_ids)

    def set_remarks(self):
        for rec in self:
            rec.remarks = "-".join(line.remarks for line in rec.direct_deposit_line_ids if line.remarks)

    def _find_microfinance_from_source(self, source_request_type, source_request_no):
        """Resolve the exact microfinance record the POS popup auto-filled
        (via source_request_no / record_number), so the DD record can be
        linked directly instead of relying on a later text match."""
        if source_request_type != 'Microfinance' or not source_request_no:
            return self.env['microfinance']

        return self.env['microfinance'].sudo().search([
            '|', ('name', '=', source_request_no), ('old_system_record', '=', source_request_no)
        ], limit=1)

    def _prepare_dd_source_vals(self, data):
        """Link the deposit to the request the POS popup paid for. Returns
        the values to add to the deposit; raises UserError when the request
        cannot be found. Program modules (bn_welfare, bn_medical_equipment)
        extend it for their own request types."""
        source_request_type = data.get('source_request_type')
        source_request_no = data.get('source_request_no')

        if source_request_type == 'Donation Home Service' and source_request_no:
            dhs = self.env['donation.home.service'].sudo().search([
                ('name', '=', source_request_no),
                ('donor_id', '=', data.get('donor_id')),
            ], limit=1)
            if not dhs:
                raise UserError(_('Donation Home Service record %s was not found for this donor.') % source_request_no)
            if dhs.state in ('paid', 'cancel'):
                raise UserError(_('Donation Home Service %(name)s is already %(state)s: it cannot be paid again.') % {
                    'name': dhs.name, 'state': dict(dhs._fields['state']._description_selection(self.env))[dhs.state]})
            return {'source_model': 'donation_home_service', 'source_record_id': dhs.id}

        mf = self._find_microfinance_from_source(source_request_type, source_request_no)
        if source_request_type == 'Microfinance' and source_request_no and not mf:
            raise UserError(_('Microfinance request %s was not found.') % source_request_no)
        if mf:
            return {'source_model': 'microfinance', 'source_record_id': mf.id, 'microfinance_id': mf.id}
        return {}

    def _check_dd_pos_access(self):
        if not self.env.su and not (self.env.user.has_group(POS_GROUP) or self.env.user.has_group(TREASURY_GROUP)):
            raise AccessError(_('You are not allowed to record direct deposits.'))

    @api.model
    def create_dd_record(self, data):
        # records made here carry the POS session / POS they come from
        self = self.with_context(pos_link_create=True)
        self._check_dd_pos_access()
        # recorded while offline and sent when the connection is back: sent
        # again (sync retry), the deposit the first one made is returned
        offline_ref = data.get('offline_ref') or False
        if offline_ref:
            done = self.sudo().search([('pos_offline_ref', '=', offline_ref)], limit=1)
            if done:
                return {'status': 'success', 'id': done.id, 'name': done.name, 'already': True}
        if data.get('offline_partner'):
            # a donor created on the POS while offline: the contact its orders made, else created now
            data = dict(data, donor_id=self.env['pos.order']._bn_offline_partner(data['offline_partner']))
            if not data['donor_id']:
                return {'status': 'error', 'body': _("The donor %s could not be created: check the donor's details.")
                        % ((data['offline_partner'].get('vals') or {}).get('name') or '')}

        transaction_ref = (data.get('transaction_ref') or '').strip()
        if not transaction_ref:
            return {'status': 'error', 'body': _('Transaction Reference is mandatory for Direct Deposit.')}
        data = dict(data, transaction_ref=transaction_ref)
        duplicate = self._check_duplicate_transaction_ref(transaction_ref)
        if duplicate:
            return {
                'status': 'error',
                'body': _(
                    'This Transaction Reference (%s) has already been used '
                    'in Direct Deposit record %s. Please use a different '
                    'transaction reference.'
                ) % (transaction_ref, duplicate.name),
            }

        try:
            source_vals = self._prepare_dd_source_vals(data)
        except UserError as e:
            return {'status': 'error', 'body': e.args[0]}

        product_lines = []
        for line in data['order_lines']:
            product = self.env['product.product'].browse(line['product_id'])
            amount = line.get('price')
            if not amount:
                # unit price incl. taxes when the POS sent none
                amount = product.lst_price
                for tax in product.taxes_id:
                    if tax.amount_type == 'percent':
                        amount += product.lst_price * (tax.amount / 100)
                    else:
                        amount += tax.amount
            product_lines.append((0, 0, {
                'product_id': product.id,
                'quantity': line['quantity'],
                'amount': amount,
                'remarks': line.get('remarks') or '',
            }))

        dd_vals = {
            'donor_id': data['donor_id'],
            'bank_id': data.get('bank_id'),
            'user_id': data.get('user_id') or self.env.user.id,
            'address': data.get('address'),
            'service_charges': data.get('service_charges'),
            'transaction_ref': transaction_ref,
            'payment_type': data.get('payment_type') or 'directdeposit',
            'transfer_to_dhs': data.get('transfer_to_dhs', False),
            'direct_deposit_line_ids': product_lines,
        }
        dd_vals.update(source_vals)
        if offline_ref:
            dd_vals['pos_offline_ref'] = offline_ref
        if data.get('pos_session_id'):
            dd_vals['pos_session_id'] = data['pos_session_id']

        # created for the cashier: POS users only read deposits
        dd = self.sudo().create(dd_vals)
        if dd.source_model == 'donation_home_service':
            self.env['donation.home.service'].sudo().browse(dd.source_record_id).write({'direct_deposit_id': dd.id})

        dd.calculate_amount()
        dd.set_remarks()
        return {"status": "success", "id": dd.id, "name": dd.name}

    @api.onchange('microfinance_id')
    def _onchange_microfinance_id(self):
        for rec in self:
            if rec.microfinance_id:
                mf = rec.microfinance_id
                # transaction_ref is independent, free-text data - no longer
                # auto-filled from the microfinance record's name.
                if mf.donee_id:
                    rec.donor_id = mf.donee_id.id

    def _create_invoice(self):
        self.ensure_one()

        non_donor_lines = self._get_non_donor_lines()
        if not non_donor_lines:
            return False

        if not self.bank_id:
            raise ValidationError(_("Please select a bank for the direct deposit."))

        line_vals = []
        total_amount = 0.0
        # the donor and the branch on every journal item
        common = {
            "partner_id": self.donor_id.id or False,
            "analytic_distribution": {str(self.analytic_account_id.id): 100} if self.analytic_account_id else False,
        }

        for line in non_donor_lines:
            credit_account = (
                line.product_id.property_account_income_id
                or line.product_id.categ_id.property_account_income_categ_id
            )
            if not credit_account:
                raise ValidationError(_("Missing credit account for product %s") % line.product_id.name)

            # rounded per line, the debit being their sum: the entry always balances
            line_amount = self.env.company.currency_id.round(line.amount * line.quantity)
            line_vals.append((0, 0, {
                "name": credit_account.name,
                "account_id": credit_account.id,
                "credit": line_amount,
                "debit": 0,
                "company_id": self.env.company.id,
                "date_maturity": fields.Date.today(),
                **common,
            }))
            total_amount += line_amount

        prefix = self.env['direct.deposit.account.setup'].sudo().search([], limit=1)
        receivable_account = self.env['account.account'].search([
            ('code', '=', prefix.name),
            ('company_id', '=', self.env.company.id)
        ], limit=1) if prefix.name else self.env['account.account']
        if not receivable_account:
            raise ValidationError(_("Missing debit account for the direct deposit."))

        line_vals.append((0, 0, {
            "name": receivable_account.name,
            "account_id": receivable_account.id,
            "debit": total_amount,
            "credit": 0,
            "company_id": self.env.company.id,
            "date_maturity": fields.Date.today(),
            **common,
        }))

        self.move_id = self.env["account.move"].create({
            "move_type": "entry",
            "date": fields.Date.today(),
            "ref": self.name,
            "journal_id": self.bank_id.id,
            "line_ids": line_vals,
        })

    def _create_stock_picking(self):
        StockPicking = self.env['stock.picking']
        StockMove = self.env['stock.move']

        product_lines = self._get_non_donor_lines().filtered(
            lambda l: l.product_id and l.product_id.detailed_type == 'product'
        )
        # the products of the Donation Home Service the deposit pays went out through its
        # Gate Out / Gate In: they leave from the Gate In location (DHS POS), as when the
        # service is paid at the POS - not a second time from the branch stock
        service_products = self._paid_services().donation_home_service_line_ids.product_id
        service_lines = product_lines.filtered(lambda l: l.product_id in service_products)
        if service_lines:
            self._create_service_delivery(service_lines)
        product_lines -= service_lines

        if not product_lines:
            return False

        # the Direct Deposit Delivery type of the branch warehouse holding the goods
        # (else the creator's), from its default source: validated at once (POS counter)
        picking_type, source_location, destination_location = self._bn_route(
            [(line.product_id, line.quantity) for line in product_lines])
        picking = StockPicking.create({
            'picking_type_id': picking_type.id,
            'location_id': source_location.id,
            'location_dest_id': destination_location.id,
            'origin': self.name,
            'source_record_ref': '%s,%s' % (self._name, self.id),
        })

        for line in product_lines:
            StockMove.create({
                'name': line.product_id.display_name,
                'product_id': line.product_id.id,
                'product_uom_qty': line.quantity,
                'quantity': line.quantity,
                'product_uom': line.product_id.uom_id.id,
                'picking_id': picking.id,
                'location_id': picking.location_id.id,
                'location_dest_id': destination_location.id,
            })

        picking.action_confirm()
        picking.action_assign()
        picking.button_validate()

        self.picking_id = picking.id

    def _paid_services(self):
        """The Donation Home Services this deposit pays: the one the POS loaded
        (source), and those linked to the deposit."""
        self.ensure_one()
        services = self.sudo().dhs_ids
        if self.source_model == 'donation_home_service' and self.source_record_id:
            services |= services.browse(self.source_record_id).exists()
        return services

    def _create_service_delivery(self, lines):
        """Deliver the Donation Home Service products of the deposit with the DHS POS
        operation type (Gate In location to the customer)."""
        self.ensure_one()
        picking_type = self.env['stock.warehouse']._get_program_type(
            'dhs_pos', user=self.user_id, branch=self.analytic_account_id)
        picking = self.env['stock.picking'].create({
            'picking_type_id': picking_type.id,
            'location_id': picking_type.default_location_src_id.id,
            'location_dest_id': picking_type.default_location_dest_id.id,
            'origin': self.name,
            'source_record_ref': '%s,%s' % (self._name, self.id),
        })
        for line in lines:
            self.env['stock.move'].create({
                'name': line.product_id.display_name,
                'product_id': line.product_id.id,
                'product_uom_qty': line.quantity,
                'quantity': line.quantity,
                'product_uom': line.product_id.uom_id.id,
                'picking_id': picking.id,
                'location_id': picking.location_id.id,
                'location_dest_id': picking.location_dest_id.id,
            })
        picking.action_confirm()
        picking.action_assign()
        picking.button_validate()
        return picking

    def _apply_microfinance_payment(self):
        """Apply the deposit to the installments of the microfinance request
        it was made for, and create a microfinance.installment receipt for
        each portion paid, so the payment shows up under Security/Installment
        Receipts - the same way a payment made through the POS 'mf' popup
        does. Only the request linked to the deposit is used: never another
        loan of the same donor."""
        microfinance_record = self.microfinance_id.sudo()
        if not microfinance_record:
            return False

        payment_amount = sum(line.amount * line.quantity for line in self._get_non_donor_lines())
        if payment_amount <= 0:
            return False

        lines = microfinance_record.mapped('microfinance_line_ids').filtered(
            lambda line: line.state in ('unpaid', 'partial', 'overdue') and (line.amount - line.paid_amount) > 0
        )
        if not lines:
            return False

        MicrofinanceInstallment = self.env['microfinance.installment'].sudo()
        remaining_amount = payment_amount
        applied_any = False

        for line in lines.sorted('due_date'):
            if remaining_amount <= 0:
                break

            applied_amount = line._apply_direct_deposit_payment(remaining_amount)
            if applied_amount <= 0:
                continue

            MicrofinanceInstallment.create({
                'payment_type': line.payment_type,
                'payment_method': 'direct_deposit',
                'bank_name': self.bank_id.name if self.bank_id else False,
                'amount': applied_amount,
                'microfinance_id': microfinance_record.id,
                'donee_id': microfinance_record.donee_id.id,
                'date': fields.Date.today(),
                'state': 'paid',
                'microfinance_line_id': line.id,
                **self._pos_link_vals(),
            })

            applied_any = True
            remaining_amount -= applied_amount

        return applied_any

    def _clear_source(self):
        """Apply the cleared deposit to the request it paid. Returns True
        when the request took the money (then no donation entry is made).
        Program modules extend it for their own source_model."""
        self.ensure_one()
        return self._apply_microfinance_payment()

    # ---------- LIFECYCLE ----------
    def _check_dd_treasury(self):
        if not self.env.su and not self.env.user.has_group(TREASURY_GROUP):
            raise AccessError(_('Only Treasury users can clear direct deposits.'))

    def _check_dd_state(self, allowed, action):
        labels = dict(self._fields['state']._description_selection(self.env))
        for rec in self:
            if rec.state not in allowed:
                raise UserError(_('"%(action)s" is not possible for direct deposit %(name)s in status "%(state)s".') % {
                    'action': action, 'name': rec.name, 'state': labels.get(rec.state, rec.state)})

    def action_clear(self):
        self._check_dd_treasury()
        self._check_dd_state(('draft',), _('Clear'))

        for rec in self:
            rec._create_advance_donation_receipts()

            services = rec._paid_services()
            if not rec._clear_source():
                # a deposit paying a Donation Home Service makes no second one
                if rec.transfer_to_dhs and not services:
                    rec._transfer_to_dhs()
                else:
                    rec._create_invoice()
                    rec._create_stock_picking()

            # the services it pays (and those Transfer to DHS just made) are Paid
            services = rec._paid_services()
            services.filtered(lambda s: s.state != 'cancel').write({'state': 'paid'})
            rec.state = 'clear'

            try:
                rec._send_clear_notification()
            except Exception as e:
                _logger.error('DD %s: notification step failed: %s', rec.name, str(e))

        return self.action_print_receipt()

    def action_print_receipt(self):
        return self.env.ref('bn_direct_deposit.report_direct_deposit_dn').report_action(self)

    def action_not_clear(self):
        """The money never reached the bank. Nothing was applied to the
        request while the deposit was a draft, so there is nothing to undo."""
        self._check_dd_treasury()
        self._check_dd_state(('draft',), _('Not Clear'))
        self.state = 'not_clear'

    def _transfer_to_dhs(self):
        self.ensure_one()

        DHS = self.env['donation.home.service'].sudo()
        DHSLine = self.env['donation.home.service.line'].sudo()

        non_donor_lines = self._get_non_donor_lines()

        service_lines = non_donor_lines.filtered(
            lambda l: l.product_id.type == 'service'
        )
        consu_lines = non_donor_lines.filtered(
            lambda l: l.product_id.detailed_type == 'product'
        )

        for lines, vals in (
            (service_lines, {'address': self.address or self.donor_id.street or '', 'state': 'gate_in'}),
            (consu_lines, {'address': self.donor_id.street or '', 'service_charges': self.service_charges, 'state': 'draft'}),
        ):
            if not lines:
                continue
            dhs = DHS.create(dict(vals, **{
                'donor_id': self.donor_id.id,
                'amount': sum(line.amount * line.quantity for line in lines),
                'direct_deposit_id': self.id,
                **self._pos_link_vals(),
            }))
            for line in lines:
                DHSLine.create({
                    'donation_home_service_id': dhs.id,
                    'product_id': line.product_id.id,
                    'quantity': line.quantity,
                    'amount': line.amount,
                })

    def action_show_invoice(self):
        return {
            "name": _("Invoice"),
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "view_mode": "form",
            "res_id": self.move_id.id,
        }

    def action_show_picking(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": "stock.picking",
            "view_mode": "form",
            "res_id": self.picking_id.id,
        }

    def _compute_dhs_count(self):
        for rec in self:
            rec.dhs_count = len(rec.sudo().dhs_ids)

    def action_show_dhs_records(self):
        self.ensure_one()
        dhs_record_ids = self.dhs_ids.ids

        if not dhs_record_ids:
            return

        if len(dhs_record_ids) == 1:
            # Open single DHS record
            return {
                "type": "ir.actions.act_window",
                "res_model": "donation.home.service",
                "view_mode": "form",
                "res_id": dhs_record_ids[0],
                "target": "current",
            }
        else:
            # Show list of DHS records
            return {
                "type": "ir.actions.act_window",
                "res_model": "donation.home.service",
                "view_mode": "tree,form",
                "domain": [('id', 'in', dhs_record_ids)],
                "target": "current",
            }

    def get_bank_list(self):
        return [
            {'id': bank.id, 'name': bank.name}
            for bank in self.env['account.journal'].search([('show_in_pos', '=', True)])
        ]
