from odoo import models, fields, api, _
from odoo.exceptions import AccessError, UserError, ValidationError

import math
import re

from dateutil.relativedelta import relativedelta
from datetime import datetime, time, timedelta

import base64
from io import BytesIO
import openpyxl
from odoo.addons.bn_profile_management.models.partner_tag_domain import tag_domain


assest_availability_selection = [
    ('not_available', 'Not Available'),
    ('available', 'Available')
]

residence_selection = [
    ('owned', 'Owned'),
    ('shared', 'Shared'),
    ('rented', 'Rented'),
]

general_selection = [
    ('no', 'No'),
    ('yes', 'Yes'),
]

loan_tenure_selection = [
    ('12M', '12 Months'),
    ('24M', '24 Months'),
    ('36M', '36 Months'),
    ('other', 'Other'),
]

state_selection = [
    ('draft', 'Draft'),
    ('hod_approve', 'HOD Approval'),
    ('mem_approve', 'Member Approval'),
    ('approve', 'Approved'),
    ('wfd', 'Waiting For Delivery'),
    ('treasury', 'Treasury'),
    ('in_recovery', 'In Recovery'),
    ('recover', 'Temp Recovered'),
    ('fully_recover', 'Fully Recovered'),
    ('right_of_approval_1', 'Write Off Approval 1'),
    ('right_of_approval_2', 'Write Off Approval 2'),
    ('done', 'Done'),
    ('right_granted', 'Right Granted'),
    ('close', 'Closed'),
    ('reject', 'Rejected'),
]
# a loan can be sent for recovery once an installment is unpaid this many days past its due date
RECOVERY_OVERDUE_DAYS = 60

USER = 'bn_microfinance.microfinance_user_group'
HOD = 'bn_microfinance.microfinance_hod_group'
MEMBER = 'bn_microfinance.microfinance_member_group'
RECOVERY = 'bn_microfinance.microfinance_recovery_group'
WRITE_OFF_1 = 'bn_microfinance.microfinance_write_off_approval_1_group'
WRITE_OFF_2 = 'bn_microfinance.microfinance_write_off_approval_2_group'

secuirty_offered_selection = [
    ('guarantor', 'Guarantor'),
    ('collateral', 'Collateral'),
    ('none', 'None'),
    ]


class Microfinance(models.Model):

    _name = 'microfinance'
    _description = "Microfinance"
    _inherit = ['step.activity.mixin', 'mail.thread', 'mail.activity.mixin']


    name = fields.Char('Name', default="NEW")
    old_system_record = fields.Char('Old System Record')
    microfinance_pdc_line_ids = fields.One2many('microfinance.pdc.line', 'microfinance_id', string="PDC Lines")
    donee_id = fields.Many2one('res.partner', string="Donee", domain=tag_domain('donee', 'individual', 'microfinance', registered=True))
    product_id = fields.Many2one('product.product', string="Product")
    microfinance_scheme_id = fields.Many2one('microfinance.scheme', string="Microfinance Scheme")
    microfinance_scheme_line_id = fields.Many2one('microfinance.scheme.line', string="Microfinance Scheme Line")
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id.id)
    picking_ids = fields.Many2many('stock.picking', string="Picking")
    sd_slip_id = fields.Many2one('microfinance.installment', 'SD Slip')
    recovered_location_id = fields.Many2one('stock.location', string="Recovery Location")
    warehouse_location_id = fields.Many2one('stock.location', string="Warehouse Location")
    
    product_domain = fields.Many2many('product.product', string="Product Domain", compute="_compute_product_domain", store=True)
    microfinance_scheme_line_ids = fields.Many2many(
        'microfinance.scheme.line',
        string="Microfinance Scheme Lines",
        compute="_compute_microfinance_scheme_line_ids",
        store=True
    )
    sale_order_id = fields.Many2one('sale.order', string="Sale Order")  
    installment_type = fields.Selection(related='microfinance_scheme_id.installment_type', string='Installment Type', store=True)
    asset_type = fields.Selection(related='microfinance_scheme_line_id.asset_type', string='Asset Type', store=True)
    asset_availability = fields.Selection(selection=assest_availability_selection, compute='_compute_asset_availablity', string='Asset Availability')
    state = fields.Selection(selection=state_selection, string='Status', default='draft')

    amount = fields.Monetary('Scheme Installment Amount', currency_field='currency_id', compute="_set_amount_and_sd", default=0, store=True)
    product_amount = fields.Monetary('Product Amount', currency_field='currency_id', compute="_set_amount_and_sd", default=0, store=True)
    security_deposit = fields.Monetary('Security Deposit', currency_field='currency_id', compute="_set_amount_and_sd", default=0, store=True)
    advance_donation_id = fields.Many2one(
        'advance.donation',
        string='Advance Donation',
        domain="[('state','=','approved'), ('product_id','=',product_id)]"
    )
    advance_donation_amount = fields.Monetary(
        'Contribution by Donor',
        currency_field='currency_id',
        store=True
    )
    
    on_hand_qty = fields.Float(
        string='On Hand Quantity',
        compute='_compute_on_hand_qty'
    )
    
    @api.depends('product_id', 'warehouse_location_id')
    def _compute_on_hand_qty(self):
        for rec in self:
            if rec.product_id and rec.warehouse_location_id:
                # Stock figures are read as superuser: Microfinance users need
                # no Inventory rights to see them.
                rec.on_hand_qty = rec.product_id.sudo().with_context(
                    location=rec.warehouse_location_id.id
                ).qty_available
            elif rec.product_id:
                rec.on_hand_qty = rec.product_id.sudo().qty_available
            else:
                rec.on_hand_qty = 0.0
       
    total_amount = fields.Monetary('Total Amount', compute="_set_total_amount", store=True, currency_field='currency_id')
    installment_amount = fields.Monetary('Installment Amount', compute="_set_installment_amount", store=True, currency_field='currency_id')

    installment_period = fields.Integer('Installment Period',  compute="_set_installment_period", default=1, store=True)

    installment_domain = fields.Many2many('loan.product.installment', string="Installment Domain", compute="_compute_installment_domain")
    no_of_installment_id = fields.Many2one('loan.product.installment', string="No. of Installments", compute="_compute_no_of_installment_id", store=True, readonly=False)

    delivery_date = fields.Date('Delivery Date')

    application_form = fields.Binary('Application Form')
    application_form_name = fields.Char('Application Form Name')

    frc = fields.Binary('FRC')
    frc_name = fields.Char('FRC Name')

    electricity_bill_file = fields.Binary('Electricity Bill')
    electricity_bill_name = fields.Char('Electricity Bill Name')
    
    gas_bill_file = fields.Binary('Gas Bill')
    gas_bill_name = fields.Char('Gas Bill Name')
    
    guarantor_1 = fields.Binary('Guarantor 1')
    guarantor_1_name = fields.Char('Guarantor 1 Name')
    guarantor_2 = fields.Binary('Guarantor 2')
    guarantor_2_name = fields.Char('Guarantor 2 Name')
    
    pdc_attachment = fields.Binary('PDC')
    pdc_attachment_name = fields.Char('PDC File Name')

    remarks = fields.Text('Remarks')
    hod_remarks = fields.Text('HOD Remarks')
    mem_remarks = fields.Text('Member Remarks')
    cfo_right_of_remarks = fields.Text('CFO Remarks')
    recovery_remarks = fields.Text('Recovery Remarks')
    member_right_of_remarks = fields.Text('Member Right-of Remarks')

    in_recovery = fields.Boolean('In Recovery')
    # not stored: it changes with today's date
    can_send_to_recovery = fields.Boolean(
        'Can Send for Recovery', compute='_compute_can_send_to_recovery',
        help='Whether an installment is still not paid more than %s days after its due date.'
             % RECOVERY_OVERDUE_DAYS)

    microfinance_line_ids = fields.One2many('microfinance.line', 'microfinance_id', string="Microfinance Lines")
    microfinance_recovery_line_ids = fields.One2many('microfinance.recovery.line', 'microfinance_id', string="Microfinance Recovery Lines")

    # Employee Informaiton Fields
    designation = fields.Char('Designation') 
    company_name = fields.Char('Company Name') 
    company_phone = fields.Char('Company Phone No.') 
    company_address = fields.Char('Company Address')

    service_duration = fields.Integer('Service Duration ( In Years )')

    monthly_salary = fields.Monetary('Monthly Salary', currency_field='currency_id', default=0)

    # Education Information
    educaiton_line_ids = fields.One2many('microfinance.education', 'microfinance_id', string="Educaiton Lines")

    # House Ownership / Residency Details
    residence_type = fields.Selection(selection=residence_selection, string="Residence Type")

    home_phone_no = fields.Char('Home Phone No.')
    landlord_cnic_no = fields.Char('CNIC No. of Landlord', size=15)
    landlord_mobile = fields.Char('Mobile No. of Landlord')
    landlord_name = fields.Char('Name of Landlord / Owner')
    
    rental_shared_duration = fields.Integer('Rental / Shared Duration')
    
    per_month_rent = fields.Float('Per month Rent')
    gas_bill = fields.Float('Cumulative Gas Bill of 6 Months (Total)')
    electricity_bill = fields.Float('Cumulative Electricity Bill of 6 Months (total)')
    
    home_other_info = fields.Text('Other info / Addres of Landlord')

    # Other Finance
    monthly_income = fields.Float('Monthly Income')
    outstanding_amount = fields.Float('Outstanding Amount')
    monthly_household_expense = fields.Float('Monthly Household Expenses')
    
    bank_account = fields.Selection(selection=general_selection, string="Bank Account")
    
    bank_name = fields.Char('Bank Name')
    account_no = fields.Char('Account No')
    institute_name = fields.Char('Institution Name')

    other_loan = fields.Selection(selection=general_selection, string="Any Other Loan?")

    # Other Information
    aid_from_other_organization = fields.Selection(selection=general_selection, string="Aid from Other Organisation")
    have_applied_swit = fields.Selection(selection=general_selection, string="Have you ever applied with SWIT?")

    details_1 = fields.Text('Details 1')
    details_2 = fields.Text('Details 2')
    
    driving_license = fields.Selection(selection=general_selection, string="Driving License")

    # Request Details
    loan_request_amount = fields.Float('Loan Request Amount')
    
    loan_tenure_expected = fields.Selection(selection=loan_tenure_selection, string='Loan Tenure Expected')

    security_offered_id = fields.Many2one(
        'security.offered', 
        string='Security Offered',
        tracking=True
    )    
    board_approval_document=fields.Binary('Board Approval Document')
    details = fields.Text('Details')
    # Guarator Information
    guarantor_line_ids = fields.One2many('microfinance.guarantor', 'microfinance_id', string='Guarator Lines')

    # Family Detail
    dependent_person = fields.Integer('No. of Dependents')
    household_member = fields.Integer('Household members')

    family_line_ids = fields.One2many('microfinance.family', 'microfinance_id', string='Family Lines')
    
    show_warehouse_location = fields.Boolean(
        compute="_compute_show_warehouse_location",
        store=False
    )

    require_warehouse_location = fields.Boolean(
        compute="_compute_require_warehouse_location",
        store=False
    )

    bill_ids = fields.Many2many(
        'account.move',
        string='Vendor Bill',
        readonly=True
    )

    def action_view_bill(self):
        """Open the picking form view"""
        if not self.bill_ids:
            raise ValidationError("No Bills found")
        
        return {
            'type': 'ir.actions.act_window',
            'name': 'Deliveries',
            'res_model': 'account.move',
            'view_mode': 'tree,form',
            'domain': [('id', 'in', self.bill_ids.ids)],
            'target': 'current',
        }

  
    @api.depends('state', 'asset_type', 'product_id', 'in_recovery', 'asset_availability')
    def _compute_show_warehouse_location(self):
        for rec in self:
            rec.show_warehouse_location = (
                rec.state in ['approve', 'done', 'in_recovery', 'recover']
                and rec.asset_type == 'movable_asset'
                and rec.product_id
                and not rec.in_recovery
            )

    @api.depends('asset_type', 'asset_availability')
    def _compute_require_warehouse_location(self):
        for rec in self:
            rec.require_warehouse_location = (
                rec.asset_type == 'movable_asset'
                and rec.asset_availability == 'available'
            )


    @api.depends('microfinance_scheme_id')
    def _compute_microfinance_scheme_line_ids(self):
        for rec in self:
            if rec.microfinance_scheme_id:
                rec.microfinance_scheme_line_ids = [(6, 0, rec.microfinance_scheme_id.microfinance_scheme_line_ids.ids)]
            else:
                rec.microfinance_scheme_line_ids = [(5, 0, 0)]  # Clear the field if no scheme selected
    
    @api.depends('microfinance_scheme_line_id')
    def _compute_product_domain(self):
        for rec in self:
            if not rec.microfinance_scheme_line_id:
                rec.product_domain = [(5, 0, 0)]  # clear all
                continue

            # Fetch lines related to selected scheme line
            lines = self.env['loan.product.line'].search([
                ('microfinance_scheme_line_id', '=', rec.microfinance_scheme_line_id.id)
            ])

            # Get product IDs
            product_ids = lines.mapped('product_id').ids

            # Set Many2many properly
            rec.product_domain = [(6, 0, product_ids)]

    @api.depends('microfinance_scheme_line_id', 'product_id')
    def _compute_installment_domain(self):
        for rec in self:
            if not rec.microfinance_scheme_line_id or not rec.product_id:
                rec.installment_domain = [(5, 0, 0)]
                continue

            # Fetch the No. of Installments configured for the selected product
            line = self.env['loan.product.line'].search([
                ('microfinance_scheme_line_id', '=', rec.microfinance_scheme_line_id.id),
                ('product_id', '=', rec.product_id.id)
            ], limit=1)

            rec.installment_domain = [(6, 0, line.installment_ids.ids)]

    @api.depends('microfinance_scheme_line_id', 'product_id')
    def _compute_no_of_installment_id(self):
        for rec in self:
            # Clear the selection when it does not belong to the selected product
            if rec.no_of_installment_id not in rec.installment_domain:
                rec.no_of_installment_id = False

    @api.depends('product_id')
    def _set_amount_and_sd(self):
        for rec in self:
            if not rec.product_id:
                continue


            # Fetch lines related to selected scheme line
            line = self.env['loan.product.line'].search([
                ('microfinance_scheme_line_id', '=', rec.microfinance_scheme_line_id.id),
                ('product_id', '=', rec.product_id.id)
            ], limit=1)

            rec.amount = line.inst_amount
            rec.security_deposit = line.sd_amount
            rec.product_amount = rec.product_id.lst_price

    @api.depends('product_amount', 'security_deposit', 'advance_donation_amount')
    def _set_total_amount(self):
        for rec in self:
            rec.total_amount = rec.product_amount - rec.security_deposit - rec.advance_donation_amount
    
    @api.depends('product_id', 'no_of_installment_id', 'total_amount')
    def _set_installment_amount(self):
        for rec in self:
            rec.installment_amount = 0

            if rec.product_id:
                record = self.env['loan.product.line'].search([
                    ('microfinance_scheme_line_id', '=', rec.microfinance_scheme_line_id.id),
                    ('product_id', '=', rec.product_id.id)
                ], limit=1)

                if record:
                    rec.installment_amount = record.inst_amount
                    rec.security_deposit = record.sd_amount
                else:
                    rec.installment_amount = 0
                    rec.security_deposit = 0

            # Selected No. of Installments splits the total amount equally
            if rec.no_of_installment_id.no_of_installment > 0:
                rec.installment_amount = rec.total_amount / rec.no_of_installment_id.no_of_installment

    @api.depends('installment_amount', 'total_amount', 'no_of_installment_id')
    def _set_installment_period(self):
        for rec in self:
            rec.installment_period = 0

            if rec.no_of_installment_id.no_of_installment > 0:
                rec.installment_period = rec.no_of_installment_id.no_of_installment
            elif rec.installment_amount > 0:
                rec.installment_period = math.ceil(rec.total_amount / rec.installment_amount)
    
    @api.depends('product_id')
    def _compute_asset_availablity(self):
        for rec in self:
            rec.asset_availability = 'not_available'

            if rec.product_id:
                if rec.product_id.sudo().qty_available > 0:
                    rec.asset_availability = 'available'


    @api.constrains('landlord_cnic_no')
    def _check_landlord_cnic_format(self):
        for record in self:
            if record.landlord_cnic_no:
                if not re.match(r'^\d{5}-\d{7}-\d{1}$', record.landlord_cnic_no):
                    raise ValidationError("Invalid CNIC format. Please use XXXXX-XXXXXXX-X")
                parts = record.landlord_cnic_no.split('-')
                if len(parts[0]) != 5 or len(parts[1]) != 7 or len(parts[2]) != 1:
                    raise ValidationError("Invalid CNIC format. Ensure the parts have the correct number of digits.")

    def is_valid_cnic_format(self, cnic):
        return bool(re.fullmatch(r'\d{5}-\d{7}-\d', cnic))

    @api.onchange('landlord_cnic_no')
    def _onchange_landlord_cnic_no(self):
        if self.landlord_cnic_no:
            cleaned_cnic = re.sub(r'[^0-9]', '', self.landlord_cnic_no)
            if len(cleaned_cnic) >= 13:
                self.landlord_cnic_no = f"{cleaned_cnic[:5]}-{cleaned_cnic[5:12]}-{cleaned_cnic[12:]}"
            elif len(cleaned_cnic) > 5:
                self.landlord_cnic_no = f"{cleaned_cnic[:5]}-{cleaned_cnic[5:]}"

            
            if not self.is_valid_cnic_format(self.landlord_cnic_no):
                raise ValidationError('Invalid CNIC No. format ( acceptable format XXXXX-XXXXXXX-X )')            

    # ------------------------------------------------------------------
    # Workflow guards
    # ------------------------------------------------------------------
    def _mf_check(self, action, states, *groups):
        """Refuse ``action`` unless every loan is in one of ``states`` and the
        user is in one of ``groups`` (the buttons' own conditions, enforced on
        the server as well)."""
        if groups and not self.env.su and not any(self.env.user.has_group(g) for g in groups):
            names = ', '.join(self.env.ref(g).full_name for g in groups)
            raise AccessError(_('You are not allowed to "%(action)s" (group required: %(groups)s).')
                              % {'action': action, 'groups': names})
        labels = dict(self._fields['state'].selection)
        for rec in self:
            if rec.state not in states:
                raise UserError(_('"%(action)s" is not possible for %(loan)s in status "%(state)s".') % {
                    'action': action, 'loan': rec.name, 'state': labels.get(rec.state, rec.state)})

    def _mf_set_state(self, state):
        self.with_context(mf_state_change=True).write({'state': state})

    # def write(self, vals):
    #     if 'state' in vals and not self.env.su and not self.env.context.get('mf_state_change'):
    #         raise UserError(_('The status of a loan can only be changed with its buttons.'))
    #     return super().write(vals)

    def _mf_security_deposit_paid(self):
        """Raise unless the security deposit (if any) was received."""
        for rec in self:
            if rec.security_deposit > 0 and (not rec.sd_slip_id or rec.sd_slip_id.state != 'paid'):
                raise ValidationError(_('%s: the Security Deposit has not been received yet '
                                        '(select its paid SD slip).') % rec.name)

    def action_move_to_hod(self):
        self._mf_check(_('Move to HOD'), ('draft',), USER)
        for rec in self:
            missing = [rec._fields[f].string for f in ('donee_id', 'microfinance_scheme_id', 'microfinance_scheme_line_id', 'product_id') if not rec[f]]
            if missing:
                raise ValidationError(_('%(loan)s: please fill in %(fields)s.') % {'loan': rec.name, 'fields': ', '.join(missing)})
            if rec.installment_domain and not rec.no_of_installment_id:
                raise ValidationError(_('%s: please select the No. of Installments.') % rec.name)
            if rec.total_amount <= 0:
                # the product's price is the loan: with no price (or one below the security
                # deposit and advance donation) the loan and its installments would be negative
                raise ValidationError(_(
                    '%(loan)s: the Total Amount is %(total)s. The price of %(product)s (%(price)s) must be '
                    'more than the Security Deposit and Advance Donation: set the product\'s sales price.') % {
                        'loan': rec.name, 'total': rec.total_amount, 'product': rec.product_id.display_name,
                        'price': rec.product_amount})
        self._mf_set_state('hod_approve')

    @api.depends_context('tz')
    @api.depends('microfinance_line_ids.due_date', 'microfinance_line_ids.state')
    def _compute_can_send_to_recovery(self):
        for rec in self:
            rec.can_send_to_recovery = rec._get_overdue_days() > RECOVERY_OVERDUE_DAYS

    def _get_overdue_days(self):
        """Days the oldest installment not paid yet is past its due date (0 when none is)."""
        self.ensure_one()
        today = fields.Date.context_today(self)
        return max([0] + [
            (today - line.due_date).days for line in self.microfinance_line_ids
            if line.state != 'paid' and line.due_date])

    def action_send_to_recovery(self):
        """Send the loans for recovery - from the form, or several at once from
        the list. Either all of them are sent, or none: each must have an
        installment unpaid more than RECOVERY_OVERDUE_DAYS past its due date."""
        self._mf_check(_('Send for Recovery'), ('done',), USER)
        already = self.filtered('in_recovery')
        if already:
            raise UserError(_('Already in recovery: %s') % ', '.join(already.mapped('name')))
        not_overdue = self.filtered(lambda rec: not rec.can_send_to_recovery)
        if not_overdue:
            raise ValidationError(_(
                'These loans cannot be sent for recovery: none of their installments is unpaid '
                'more than %(days)s days after its due date.\n\n%(loans)s') % {
                    'days': RECOVERY_OVERDUE_DAYS,
                    'loans': '\n'.join(
                        _('%(loan)s - %(overdue)s day(s) overdue') % {
                            'loan': rec.name, 'overdue': rec._get_overdue_days()}
                        for rec in not_overdue)})

        for rec in self:
            rec.microfinance_recovery_line_ids = [(0, 0, {
                'installment_no': line.installment_no,
                'due_date': line.due_date,
                'amount': line.amount,
                'paid_amount': line.paid_amount,
                'state': line.state,
            }) for line in rec.microfinance_line_ids]
        self.write({'in_recovery': True})
        self._mf_set_state('in_recovery')

    def action_move_to_member(self):
        self._mf_check(_('Move to Member'), ('hod_approve',), HOD)
        self._mf_set_state('mem_approve')

    def _mf_check_approver(self, action):
        """HOD decides in HOD Approval, Member in Member Approval."""
        self._mf_check(action, ('hod_approve', 'mem_approve'))
        for rec in self:
            self._mf_check(action, (rec.state,), HOD if rec.state == 'hod_approve' else MEMBER)

    def action_reject(self):
        self._mf_check_approver(_('Reject'))
        if self.state == 'hod_approve' and not self.hod_remarks:
            raise ValidationError('Please provide HOD Remarks.')
        elif self.state == 'mem_approve' and not self.mem_remarks:
            raise ValidationError('Please provide Member Remarks.')
        
        self._mf_set_state('reject')

    def action_revert(self):
        self._mf_check_approver(_('Revert'))
        if self.state == 'hod_approve':
            if not self.hod_remarks:
                raise ValidationError('Please provide HOD Remarks.')
            self._mf_set_state('draft')
        elif self.state == 'mem_approve':
            if not self.mem_remarks:
                raise ValidationError('Please provide Member Remarks.')
            self._mf_set_state('hod_approve')

    def action_approve(self):
        self._mf_check(_('Approve'), ('mem_approve',), MEMBER)
        self._mf_set_state('approve')
        # Auto-trigger the approval certificate report
        return self.env.ref('bn_microfinance.microfinance_approval_certificate_report_action').report_action(self)

    def action_move_to_treasury(self):
        """Move to treasury state for cash asset type and create a bill for the donee."""
        self._mf_check(_('Move to Treasury'), ('approve',), USER)
        if self.asset_type != 'cash':
            raise ValidationError("This action is only for Cash asset type.")
        if not self.delivery_date:
            raise ValidationError("Please select a Delivery Date.")
        self._mf_security_deposit_paid()
        # Create a vendor bill (account.move) for the donee
        expense_account = self.product_id.property_account_expense_id if self.product_id.property_account_expense_id else self.product_id.categ_id.property_account_expense_categ_id

        if not expense_account:
            raise ValidationError("Microfinance Expense account not found.")
        move_vals = {
            'move_type': 'in_invoice',  # Vendor Bill
            'partner_id': self.donee_id.id,
            'invoice_date': self.delivery_date,
            'ref': self.name,
            'invoice_line_ids': [
                (0, 0, {
                    'name': f'Cash Disbursement for {self.name}',
                    'product_id': self.product_id.id,
                    'quantity': 1,
                    'price_unit': self.total_amount,
                    # The loan amount is paid out as is: no purchase tax on it.
                    'tax_ids': [(5, 0, 0)],
                })
            ]
        }
        # Accounting document created as superuser: the Microfinance group
        # checked above is the gate.
        bill = self.env['account.move'].with_context(default_source_record_ref='%s,%s' % (self._name, self.id)).sudo().create(move_vals)
        # Optionally, you can post the bill automatically:
        # bill.action_post()

        self._mf_set_state('treasury')
        self.bill_ids = [(4, bill.id)]


    def action_proceed(self):
        self._mf_check(_('Proceed'), ('approve',), USER)
        if self.asset_type == 'cash':
            raise UserError(_('Cash loans go through "Move to Treasury".'))
        if not self.sd_slip_id and self.security_deposit > 0:
            raise ValidationError("Please select a Security Deposit Receipt.")
        elif not self.delivery_date:
            raise ValidationError("Please select a Delivery Date.")
        self._mf_security_deposit_paid()
        
        # Create Sale Order for movable assets (delivery auto-generates from confirmed SO)
        if self.asset_type == 'movable_asset':
            self._create_microfinance_sale_order()
        
        self._mf_set_state('wfd')

    def _create_microfinance_sale_order(self):
        """Create and confirm a Sale Order; delivery picking auto-generates from it."""
        if not self.in_recovery:
            product_quantity = self.product_id.sudo().qty_available
            
            if product_quantity <= 0:
                self.asset_availability = 'not_available'
                raise ValidationError('Not enough stock available.')
            
            if not self.warehouse_location_id:
                raise ValidationError(_('Please select the Warehouse Location the asset is delivered from.'))
            available = self.env['stock.quant'].sudo()._get_available_quantity(
                self.product_id, self.warehouse_location_id)

            if available < 1:
                raise ValidationError('The requested stock is unavailable at the moment. Kindly initiate a purchase request to replenish it.')

        # Sale order and delivery created as superuser: the Microfinance group
        # checked by the calling action is the gate.
        # the warehouse the asset leaves from (else the company's default one)
        location = self.recovered_location_id if self.in_recovery else self.warehouse_location_id
        warehouse = self.env['stock.warehouse']._warehouse_for(location or None)
        sale_order = self.env['sale.order'].sudo().create({
            'partner_id': self.donee_id.id,
            'warehouse_id': warehouse.id,
            'origin': self.name,
            'date_order': fields.Datetime.now(),
            'commitment_date': datetime.combine(self.delivery_date, time(0, 0, 0)),
            'order_line': [(0, 0, {
                'product_id': self.product_id.id,
                'name': self.product_id.name,
                'product_uom_qty': 1,
                'product_uom': self.product_id.uom_id.id,
                'price_unit': self.product_id.lst_price or 0.0,
            })],
        })

        # Confirm SO — this auto-generates the delivery picking
        # the delivery gets the warehouse's Microfinance Delivery operation type (stock.rule)
        sale_order.with_context(program_picking_type='microfinance_delivery').action_confirm()

        # ← Write origin back AFTER confirm as action_confirm() overwrites it
        sale_order.write({'origin': self.name})

        # Get the auto-generated picking and update its source location
        picking = sale_order.picking_ids and sale_order.picking_ids[0]
        if picking:
            location_id = (
                self.recovered_location_id.id if self.in_recovery
                else self.warehouse_location_id.id
            )
            picking.write({
                'location_id': location_id,
                'origin': self.name,
                'source_record_ref': '%s,%s' % (self._name, self.id),
                'scheduled_date': datetime.combine(self.delivery_date, time(0, 0, 0)),
            })
            picking.move_ids.write({'location_id': location_id})
            self.picking_ids = [(4, picking.id)]

        # Store SO reference
        self.sale_order_id = sale_order.id

        return sale_order


    
    def _complete_application(self):
        """Called when the picking is validated to complete the microfinance record"""
        # Compute installments
        if not self.in_recovery:
            if self.state not in ('wfd', 'treasury'):
                return
            self.compute_installment()
            self._mf_set_state('done')
        else:
            if self.state != 'in_recovery':
                return
            self._mf_set_state('recover')

    def action_view_picking(self):
        """Open the picking form view"""
        if not self.picking_ids:
            raise ValidationError("No delivery picking found for this record.")
        
        return {
            'type': 'ir.actions.act_window',
            'name': 'Deliveries',
            'res_model': 'stock.picking',
            'view_mode': 'tree,form',
            'domain': [('id', 'in', self.picking_ids.ids)],
            'target': 'current',
        }


    def action_sd_slip(self):
        self._mf_check(_('SD Slip'), ('approve',), USER)
        if self.security_deposit <= 0:
            raise UserError(_('%s has no security deposit.') % self.name)
        # Check if security deposit installment already exists for this microfinance
        existing_installment = self.env['microfinance.installment'].search([
            ('microfinance_id', '=', self.id),
            ('payment_type', '=', 'security')
        ], limit=1)
        
        if existing_installment:
            # Use existing installment
            installment = existing_installment
        else:
            # Create new installment
            installment = self.env['microfinance.installment'].create({
                'payment_type': 'security',
                'amount': self.security_deposit,
                'microfinance_id': self.id,
                'donee_id': self.donee_id.id,
                'date': fields.Date.today()
            })
        
        return self.env.ref('bn_microfinance.microfinance_receipt_report_action').report_action(installment)

    def action_print_installment_plan(self):
        """Print the installment plan report"""
        return self.env.ref('bn_microfinance.microfinance_installment_plan_report_action').report_action(self)

    def action_receipt(self):
        return self.env.ref('bn_microfinance.microfinance_receipt_report_action').report_action(self.sd_slip_id)


    def compute_installment(self):
        """Create installment lines but NOT PDC lines"""
        if self.installment_amount <= 0 or self.installment_period <= 0 or self.total_amount <= 0:
            return


        total_covered = self.installment_amount * (self.installment_period - 1)
        remaining_amount = max(self.total_amount - total_covered, 0)
        
        # Only create installments if no lines exist
        if not self.microfinance_line_ids:
            installment_vals = []

            # Regular installments
            for i in range(self.installment_period):
                if self.installment_type == 'monthly':
                    due_date = self.delivery_date + relativedelta(months=i + 1)
                elif self.installment_type == 'daily':
                    due_date = self.delivery_date + timedelta(days=i + 1)

                if i < self.installment_period - 1:
                    amount = self.installment_amount
                else:
                    amount = remaining_amount

                installment_vals.append({
                    'microfinance_id': self.id,
                    'installment_no': f"{self.name}/{i + 1:04d}",
                    'due_date': due_date,
                    'paid_amount': 0,
                    'amount': amount,
                    'payment_type': 'installment'
                })

            if installment_vals:
                self.env['microfinance.line'].create(installment_vals)
    
    def compute_recovery_installment(self):
        if self.installment_amount <= 0 or self.installment_period <= 0 or self.total_amount <= 0:
            return

        self.microfinance_recovery_line_ids.unlink()

        total_covered = self.installment_amount * (self.installment_period - 1)
        remaining_amount = max(self.total_amount - total_covered, 0)

        for i in range(self.installment_period):
            if self.installment_type == 'monthly':
                due_date = self.delivery_date + relativedelta(months=i + 1)
            elif self.installment_type == 'daily':
                due_date = self.delivery_date + timedelta(days=i + 1)

            if i < self.installment_period - 1:
                amount = self.installment_amount
            else:
                amount = remaining_amount

            self.env['microfinance.recovery.line'].create({
                'microfinance_id': self.id,
                'installment_no': f"{self.name}/{i + 1:04d}",
                'due_date': due_date,
                'paid_amount': 0,
                'amount': amount
            })

    def action_upload_cheques(self):
        if not self.pdc_attachment:
            raise ValidationError("Please Upload PDC file.")
        
        # Ensure the file is uploaded and has the correct extension
        if not self.pdc_attachment_name.lower().endswith('.xlsx'):
            raise ValidationError("Please upload a valid .xlsx file.")

        file_content = base64.b64decode(self.pdc_attachment)
        xlsx_file = BytesIO(file_content)

        try:
            workbook = openpyxl.load_workbook(xlsx_file, data_only=True)
        except Exception as e:
            raise ValidationError(f"Error opening the Excel file: {e}")

        sheet = workbook.active

        # Read the XLSX data
        for row in sheet.iter_rows(min_row=2, values_only=True):  # Start reading from the second row
            if not row:
                continue

            # Columns of the PDC template: Installment ID, Cheque Number, Bank Name,
            # Amount, Cheque Date.
            if len(row) < 5 or not row[0]:
                continue
            microfinance_line_id = row[0]
            cheque_number = row[1]
            bank_name = row[2]
            cheque_date = row[4]

            # Only the installments of this loan.
            line = self.microfinance_line_ids.filtered(lambda l: l.id == int(microfinance_line_id))
            if not line:
                raise ValidationError(_('Installment ID %(id)s does not belong to %(loan)s.') % {
                    'id': microfinance_line_id, 'loan': self.name})

            line.write({
                'cheque_no': cheque_number,
                'bank_name': bank_name,
                'cheque_date': cheque_date,
            })

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('NEW')) == _('NEW'):
                sequence_code = f"microfinance.{vals.get('microfinance_scheme_id')}"

                vals['name'] = "MF/"
                vals['name'] += self.env['ir.sequence'].next_by_code(sequence_code) or _('New')
        return super().create(vals_list)
    
    # --- Recovery Process: New Methods and State Flow ---
    def action_temp_recovered(self):
        self._mf_check(_('Temporary Recovered'), ('in_recovery',), RECOVERY)
        product_line = self.env['loan.product.line']
        if self.asset_type == 'movable_asset':
            if self.microfinance_scheme_line_id:
                microfinance_scheme_line = self.env['microfinance.scheme.line'].browse(self.microfinance_scheme_line_id.id)
                product_line = self.env['loan.product.line'].search([
                    ('microfinance_scheme_line_id', '=', microfinance_scheme_line.id),
                    ('product_id', '=', self.product_id.id)
                ], limit=1)

            action = self.env['ir.actions.actions']._for_xml_id('bn_microfinance.return_microfinance_product_action')
            form_view_id = self.env.ref('bn_microfinance.return_microfinance_product_view_form').id
            action['views'] = [
                [form_view_id, 'form']
            ]
            if product_line and product_line.product_id:
                action['context'] = {
                    'default_donee_id': self.donee_id.id,
                    'default_product_domain': self.product_domain.ids,
                    'default_source_document': self.name,
                    'default_microfinance_id': self.id
                }
            return action
        else:
            self._mf_set_state('recover')

    def action_fully_recovered(self):
        self._mf_check(_('Fully Recovered'), ('recover',), RECOVERY)
        self._mf_set_state('fully_recover')

    def action_move_to_done(self):
        # Immovable assets are delivered off-system (Waiting For Delivery); cash
        # loans are completed by paying their bill (Treasury); recovered loans
        # by the Recovery team.
        for rec in self:
            if rec.state == 'recover':
                rec._mf_check(_('Move to Done'), ('recover',), RECOVERY)
            else:
                rec._mf_check(_('Move to Done'), ('wfd', 'treasury'), USER)
                if rec.state == 'wfd' and rec.asset_type == 'movable_asset':
                    raise UserError(_('%s is completed by validating its delivery.') % rec.name)
                if rec.state == 'treasury':
                    # a cash loan is disbursed by paying its bill: no installments before that
                    posted = rec.sudo().bill_ids.filtered(lambda bill: bill.state == 'posted')
                    if not posted or any(bill.payment_state not in ('paid', 'in_payment') for bill in posted):
                        raise UserError(_('%s: its vendor bill is not paid yet. The loan is completed '
                                          'when Accounts pays the bill.') % rec.name)

        if self.asset_type != 'cash' and not self.delivery_date:
            raise ValidationError('Please select a Delivery Date.')
        if not self.in_recovery:
            self.compute_installment()
        else:
            self.compute_recovery_installment()
        self._mf_set_state('done')

    def request_write_off(self):
        self._mf_check(_('Write Off Request'), ('fully_recover',), RECOVERY)
        if not self.remarks:
            raise ValidationError('Please provide remarks')
        self.member_right_of_remarks = False
        self.cfo_right_of_remarks = False
        self._mf_set_state('right_of_approval_1')

    def _mf_check_write_off(self, action):
        self._mf_check(action, ('right_of_approval_1', 'right_of_approval_2'))
        for rec in self:
            rec._mf_check(action, (rec.state,),
                          WRITE_OFF_1 if rec.state == 'right_of_approval_1' else WRITE_OFF_2)

    def action_right_of_granted(self):
        self._mf_check_write_off(_('Approve Write Off'))
        if self.state == 'right_of_approval_1':
            self._mf_set_state('right_of_approval_2')
        elif self.state == 'right_of_approval_2':
            self._mf_set_state('right_granted')

    def action_right_of_rejected(self):
        self._mf_check_write_off(_('Reject Write Off'))
        if self.state == 'right_of_approval_1':
            if not self.member_right_of_remarks:
                raise ValidationError('Please provide remarks')
            self.remarks = False
            self._mf_set_state('fully_recover')
        elif self.state == 'right_of_approval_2':
            if not self.member_right_of_remarks:
                raise ValidationError('Please provide remarks')
            if not self.cfo_right_of_remarks:
                raise ValidationError('Please provide remarks')
            self.remarks = False
            self._mf_set_state('fully_recover')

    def action_view_sale_order(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Sale Order',
            'res_model': 'sale.order',
            'view_mode': 'form',
            'res_id': self.sale_order_id.id,
            'target': 'current',
        }