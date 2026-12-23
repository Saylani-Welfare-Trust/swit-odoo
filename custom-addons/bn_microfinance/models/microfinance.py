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
# the loan's amounts follow its products, the scheme and the advance donations in
# these states; from Approved on they are kept as approved
AMOUNT_STATES = ('draft', 'hod_approve', 'mem_approve')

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
    # the application is filled in these states; its form is read-only after
    # them, except the fields each later step fills (bn_master_setup)
    _bn_edit_states = ('draft',)
    _description = "Microfinance"
    _inherit = ['step.activity.mixin', 'mail.thread', 'mail.activity.mixin']


    name = fields.Char('Name', default="NEW", copy=False)
    old_system_record = fields.Char('Old System Record')
    microfinance_pdc_line_ids = fields.One2many('microfinance.pdc.line', 'microfinance_id', string="PDC Lines")
    donee_id = fields.Many2one('res.partner', string="Donee", domain=tag_domain('donee', 'individual', 'microfinance', registered=True))
    # the products given (several, each with its quantity)
    product_line_ids = fields.One2many('microfinance.product.line', 'microfinance_id', string='Products', copy=True)
    # the first product: kept for the lists, filters and older reports
    product_id = fields.Many2one('product.product', string="Main Product", compute='_compute_product_id',
                                 inverse='_inverse_product_id', store=True, readonly=True,
                                 help="The first product line. Setting it (single-product callers) fills or "
                                      "replaces the only product line.")
    microfinance_scheme_id = fields.Many2one('microfinance.scheme', string="Microfinance Scheme")
    multi_product = fields.Boolean(related='microfinance_scheme_id.multi_product', string='Multiple Products & Quantity')
    mf_can_add_product = fields.Boolean(compute='_compute_mf_can_add_product',
                                        help="Another product line can be added (one only unless the scheme allows several).")
    microfinance_scheme_line_id = fields.Many2one('microfinance.scheme.line', string="Microfinance Scheme Line")
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id.id)
    picking_ids = fields.Many2many('stock.picking', string="Picking")
    sd_slip_id = fields.Many2one('microfinance.installment', 'SD Slip')
    recovered_location_id = fields.Many2one('stock.location', string="Recovery Location")
    warehouse_location_id = fields.Many2one(
        'stock.location', string="Warehouse Location", domain="[('id', 'in', allowed_warehouse_location_ids)]",
        help="Where the asset is delivered from: any stock location of your Branches / Sites' warehouses.")
    allowed_warehouse_location_ids = fields.Many2many(
        'stock.location', compute='_compute_allowed_warehouse_location_ids', string='Warehouse Location Choices')

    # a field dependency: a new form gets its choices (a compute without one is left out of the form)
    @api.depends('warehouse_location_id')
    @api.depends_context('uid')
    def _compute_allowed_warehouse_location_ids(self):
        # the stock locations of the user's Branches / Sites (sub-locations included)
        locations = self.env['stock.warehouse']._stock_locations()
        for rec in self:
            rec.allowed_warehouse_location_ids = locations | rec.warehouse_location_id
    
    product_domain = fields.Many2many('product.product', string="Product Domain", compute="_compute_product_domain", store=True)
    microfinance_scheme_line_ids = fields.Many2many(
        'microfinance.scheme.line',
        string="Microfinance Scheme Lines",
        compute="_compute_microfinance_scheme_line_ids",
        store=True
    )
    # loans delivered before 17.0.1.7.0 went through a sale order (kept as history)
    sale_order_id = fields.Many2one('sale.order', string="Sale Order", readonly=True, copy=False)
    installment_type = fields.Selection(related='microfinance_scheme_id.installment_type', string='Installment Type', store=True)
    asset_type = fields.Selection(related='microfinance_scheme_line_id.asset_type', string='Asset Type', store=True)
    asset_availability = fields.Selection(selection=assest_availability_selection, compute='_compute_asset_availablity', string='Asset Availability')
    state = fields.Selection(selection=state_selection, string='Status', default='draft')

    amount = fields.Monetary('Scheme Installment Amount', currency_field='currency_id', compute="_set_amount_and_sd", default=0, store=True)
    product_amount = fields.Monetary('Product Amount', currency_field='currency_id', compute="_set_amount_and_sd", default=0, store=True)
    security_deposit = fields.Monetary('Security Deposit', currency_field='currency_id', compute="_set_amount_and_sd", default=0, store=True)
    # donors' advance donations, one per product line (each line its own donor)
    advance_donation_id = fields.Many2one(
        'advance.donation', string='Advance Donation', compute='_compute_advance_donation', store=True,
        help="The first donation funding the products (see each product line).")
    advance_donation_ids = fields.Many2many(
        'advance.donation', string='Advance Donations', compute='_compute_advance_donation_ids')
    advance_donation_amount = fields.Monetary(
        'Contribution by Donors', currency_field='currency_id', compute='_compute_advance_donation', store=True)
    
    on_hand_qty = fields.Float(
        string='On Hand Quantity',
        compute='_compute_on_hand_qty', compute_sudo=True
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
        help="Whether an installment is still not paid more than the scheme's recovery days (Recovery Config) "
             "after its due date.")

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

  
    @api.depends('state', 'asset_type', 'product_line_ids', 'in_recovery', 'asset_availability')
    def _compute_show_warehouse_location(self):
        for rec in self:
            rec.show_warehouse_location = (
                rec.state in ['approve', 'done', 'in_recovery', 'recover']
                and rec.asset_type == 'movable_asset'
                and rec.product_line_ids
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

    @api.depends('product_line_ids.sequence', 'product_line_ids.product_id')
    def _compute_product_id(self):
        for rec in self:
            rec.product_id = rec.product_line_ids.sorted(lambda l: (l.sequence, l.id))[:1].product_id

    def _inverse_product_id(self):
        Line = self.env['microfinance.product.line']
        for rec in self:
            lines = rec.product_line_ids
            if not rec.product_id:
                continue
            if not lines:
                Line.create({'microfinance_id': rec.id, 'product_id': rec.product_id.id, 'quantity': 1})
            elif len(lines) == 1 and lines.product_id != rec.product_id:
                lines.write({'product_id': rec.product_id.id})
            elif rec.product_id not in lines.product_id:
                raise UserError(_('%s has several products: change them in its product lines.') % rec.display_name)

    @api.depends('product_line_ids.advance_donation_id', 'product_line_ids.advance_donation_amount')
    def _compute_advance_donation(self):
        for rec in self:
            lines = rec.product_line_ids.filtered('advance_donation_id')
            rec.advance_donation_id = lines[:1].advance_donation_id
            rec.advance_donation_amount = sum(lines.mapped('advance_donation_amount'))

    @api.depends('product_line_ids.advance_donation_id')
    def _compute_advance_donation_ids(self):
        for rec in self:
            rec.advance_donation_ids = rec.product_line_ids.advance_donation_id

    @api.depends('multi_product', 'product_line_ids')
    def _compute_mf_can_add_product(self):
        for rec in self:
            rec.mf_can_add_product = rec.multi_product or not rec.product_line_ids

    @api.constrains('microfinance_scheme_id')
    def _check_multi_product(self):
        """One product, quantity 1, unless the scheme allows several products and quantities."""
        for rec in self:
            if rec.multi_product or not rec.microfinance_scheme_id:
                continue
            lines = rec.product_line_ids
            if len(lines) > 1:
                raise ValidationError(_('%(loan)s: scheme %(scheme)s gives one product per application '
                                        '("Multiple Products & Quantity" is not ticked).') % {
                    'loan': rec.display_name, 'scheme': rec.microfinance_scheme_id.display_name})
            if lines and lines.quantity != 1:
                raise ValidationError(_('%(loan)s: scheme %(scheme)s gives a quantity of 1 '
                                        '("Multiple Products & Quantity" is not ticked).') % {
                    'loan': rec.display_name, 'scheme': rec.microfinance_scheme_id.display_name})

    @api.depends('product_line_ids.loan_product_line_id.installment_ids.no_of_installment')
    def _compute_installment_domain(self):
        """Every No. of Installments any product of the application offers on
        the scheme (once each, smallest first)."""
        for rec in self:
            seen, options = set(), self.env['loan.product.installment']
            lines = rec.product_line_ids.sorted(lambda l: (l.sequence, l.id or 0))
            for option in lines.loan_product_line_id.installment_ids.sorted('no_of_installment'):
                if option.no_of_installment not in seen:
                    seen.add(option.no_of_installment)
                    options |= option
            rec.installment_domain = [(6, 0, options.sorted('no_of_installment').ids)]

    @api.depends('product_line_ids.loan_product_line_id', 'product_line_ids.sequence')
    def _compute_no_of_installment_id(self):
        for rec in self:
            if rec._amounts_locked():
                rec.no_of_installment_id = rec.no_of_installment_id
                continue
            # the same number from the options still offered (the products changed),
            # else cleared: it is chosen again
            if rec.no_of_installment_id not in rec.installment_domain:
                number = rec.no_of_installment_id.no_of_installment
                rec.no_of_installment_id = rec.installment_domain.filtered(
                    lambda i: i.no_of_installment == number)[:1] if number else False

    @api.depends('product_line_ids.subtotal', 'product_line_ids.sd_amount', 'product_line_ids.inst_amount')
    def _set_amount_and_sd(self):
        """The sum of the products: their price, their Security Deposit and their
        installment, each from the scheme's product setup x the quantity."""
        for rec in self:
            lines = rec.product_line_ids
            rec.product_amount = sum(lines.mapped('subtotal'))
            rec.security_deposit = sum(lines.mapped('sd_amount'))
            rec.amount = sum(lines.mapped('inst_amount'))

    def action_fill_product_line_amounts(self):
        """Server action (Microfinance Administrator): fill the product lines that
        have no amounts from the product's price and the scheme's product setup."""
        if not self.env.user.has_group('bn_microfinance.microfinance_admin_group'):
            raise AccessError(_('Only a Microfinance Administrator can fill the product line amounts.'))
        filled, no_setup = self.product_line_ids._fill_empty_amounts()
        for application in filled.microfinance_id:
            lines = filled.filtered(lambda l: l.microfinance_id == application)
            body = _('Product line amounts filled: %s.') % '; '.join(
                _('%(product)s x %(qty)s: price %(price)s, Security Deposit %(sd)s, installment %(inst)s') % {
                    'product': l.product_id.display_name, 'qty': l.quantity, 'price': l.price_unit,
                    'sd': l.sd_amount, 'inst': l.inst_amount} for l in lines)
            missing = lines & no_setup
            if missing:
                body += ' ' + _('No setup on the scheme for %s: their Security Deposit and installment are 0.') \
                    % ', '.join(missing.mapped('product_id.display_name'))
            application.message_post(body=body)
        message = _('%(lines)s product line(s) filled on %(apps)s application(s).') % {
            'lines': len(filled), 'apps': len(filled.microfinance_id)}
        if no_setup:
            message += ' ' + _('%s line(s) have no setup on their scheme: only their price was set.') % len(no_setup)
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': _('Fill Product Line Amounts'), 'message': message,
                           'type': 'warning' if no_setup or not filled else 'success', 'sticky': bool(no_setup),
                           'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    @api.depends('product_amount', 'security_deposit', 'advance_donation_amount')
    def _set_total_amount(self):
        for rec in self:
            rec.total_amount = rec.product_amount - rec.security_deposit - rec.advance_donation_amount
    
    def _amounts_locked(self):
        """Approved by the Member: the loan's plan is kept as it was approved, whatever
        later changes to the scheme or to the products' prices (until then the
        products and their advance donations can still change)."""
        self.ensure_one()
        return bool(self._origin.id) and self.state not in (False,) + AMOUNT_STATES

    @api.depends('amount', 'no_of_installment_id', 'total_amount')
    def _set_installment_amount(self):
        for rec in self:
            if rec._amounts_locked():
                rec.installment_amount = rec.installment_amount
                continue
            # the sum of the products' installments; a selected No. of
            # Installments splits the total amount equally
            rec.installment_amount = rec.amount
            if rec.no_of_installment_id.no_of_installment > 0:
                rec.installment_amount = rec.total_amount / rec.no_of_installment_id.no_of_installment

    @api.depends('installment_amount', 'total_amount', 'no_of_installment_id')
    def _set_installment_period(self):
        for rec in self:
            if rec._amounts_locked():
                rec.installment_period = rec.installment_period
                continue
            rec.installment_period = 0

            if rec.no_of_installment_id.no_of_installment > 0:
                rec.installment_period = rec.no_of_installment_id.no_of_installment
            elif rec.installment_amount > 0:
                rec.installment_period = math.ceil(rec.total_amount / rec.installment_amount)
    
    @api.depends('product_line_ids.on_hand_qty', 'product_line_ids.quantity', 'warehouse_location_id')
    def _compute_asset_availablity(self):
        """Available when every product is on hand in its quantity at the
        application's warehouse location (company-wide before one is chosen)."""
        for rec in self:
            lines = rec.product_line_ids
            rec.asset_availability = 'available' if lines and all(
                line.on_hand_qty >= line.quantity for line in lines) else 'not_available'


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

    def write(self, vals):
        if 'state' in vals and not self.env.su and not self.env.context.get('mf_state_change'):
            raise UserError(_('The status of a loan can only be changed with its buttons.'))
        if 'state' in vals:
            # amounts still to be computed are computed in the state they were changed
            # in: past the HOD they are kept as approved (_amounts_locked)
            self.env.flush_all()
        if 'no_of_installment_id' in vals:
            # varied with the products: by the officer in Draft, the HOD in HOD Approval
            self.env['microfinance.product.line']._check_editable(self)
        return super().write(vals)

    def _mf_security_deposit_paid(self):
        """Raise unless the security deposit (if any) was received."""
        for rec in self:
            if rec.security_deposit > 0 and (not rec.sd_slip_id or rec.sd_slip_id.state != 'paid'):
                raise ValidationError(_('%s: the Security Deposit has not been received yet '
                                        '(select its paid SD slip).') % rec.name)

    def _bn_lines_editable_states(self, line_model):
        # the products are also varied by the HOD in HOD Approval (Delete in First State)
        states = super()._bn_lines_editable_states(line_model)
        if line_model == 'microfinance.product.line':
            states = tuple(states) + ('hod_approve',)
        return states

    def _message_product_change(self, what, lines):
        for rec in self:
            if rec.env.context.get('mf_migration') or (
                    rec.state == 'draft' and not rec.env.context.get('mf_log_draft_changes')):
                continue   # prepared by the officer: logged once approval has started
            rec.message_post(body=_('Products %(what)s by %(user)s: %(lines)s') % {
                'what': what, 'user': self.env.user.name,
                'lines': ', '.join('%s x %s' % (l.product_id.display_name, l.quantity) for l in lines)})

    def _check_product_lines(self):
        """Every product is set up on the scheme line (Security Deposit, installment)."""
        for rec in self:
            if not rec.product_line_ids:
                raise ValidationError(_('%s: please add the products given.') % rec.name)
            missing = rec.product_line_ids.filtered(lambda l: not l.loan_product_line_id)
            if missing:
                raise ValidationError(_('%(loan)s: %(products)s are not set up on %(line)s (Security Deposit, '
                                        'installment): add them to the scheme first.') % {
                    'loan': rec.name, 'products': ', '.join(missing.mapped('product_id.display_name')),
                    'line': rec.microfinance_scheme_line_id.display_name})

    def _check_installment_plan(self):
        """The application is on its scheme and has an installment plan."""
        for rec in self:
            if rec.microfinance_scheme_line_id.microfinance_scheme_id != rec.microfinance_scheme_id:
                raise ValidationError(_('%(loan)s: %(line)s is not an application of scheme %(scheme)s.') % {
                    'loan': rec.name, 'line': rec.microfinance_scheme_line_id.display_name,
                    'scheme': rec.microfinance_scheme_id.display_name})
            if rec.installment_domain and not rec.no_of_installment_id:
                raise ValidationError(_('%s: please select the No. of Installments.') % rec.name)
            if rec.total_amount > 0 and rec.installment_period <= 0:
                raise ValidationError(_(
                    '%s: it has no installment plan. Set the installment amount or the No. of Installments '
                    'of its products on the scheme.') % rec.name)

    def action_move_to_hod(self):
        self._mf_check(_('Move to HOD'), ('draft',), USER)
        for rec in self:
            missing = [rec._fields[f].string for f in ('donee_id', 'microfinance_scheme_id', 'microfinance_scheme_line_id') if not rec[f]]
            if missing:
                raise ValidationError(_('%(loan)s: please fill in %(fields)s.') % {'loan': rec.name, 'fields': ', '.join(missing)})
            rec._check_product_lines()
            if rec.total_amount <= 0:
                # the product's price is the loan: with no price (or one below the security
                # deposit and advance donation) the loan and its installments would be negative
                raise ValidationError(_(
                    '%(loan)s: the Total Amount is %(total)s. The price of its products (%(price)s) must be '
                    'more than the Security Deposit and Advance Donations: check the products\' sales prices.') % {
                        'loan': rec.name, 'total': rec.total_amount, 'price': rec.product_amount})
        self._check_installment_plan()
        self._mf_set_state('hod_approve')

    @api.depends_context('tz')
    @api.depends('microfinance_line_ids.due_date', 'microfinance_line_ids.state')
    def _compute_can_send_to_recovery(self):
        for rec in self:
            rec.can_send_to_recovery = rec._get_overdue_days() > rec._recovery_days()

    def _recovery_days(self):
        """The scheme's Recovery Config for the loan's installment type."""
        self.ensure_one()
        if not self.microfinance_scheme_id:
            return RECOVERY_OVERDUE_DAYS
        return self.microfinance_scheme_id._recovery_days(self.installment_type)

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
                'longer after its due date than its scheme allows (Recovery Config).\n\n%(loans)s') % {
                    'loans': '\n'.join(
                        _('%(loan)s - %(overdue)s day(s) overdue, %(days)s allowed') % {
                            'loan': rec.name, 'overdue': rec._get_overdue_days(), 'days': rec._recovery_days()}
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
        # the HOD may have varied the products: checked again
        self._check_product_lines()
        for rec in self:
            if rec.total_amount <= 0:
                raise ValidationError(_('%(loan)s: the Total Amount is %(total)s: it must be more than zero.') % {
                    'loan': rec.name, 'total': rec.total_amount})
        self._check_installment_plan()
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
        
        # movable assets: their delivery, straight from stock (no sale order: nothing is sold)
        if self.asset_type == 'movable_asset':
            self._create_microfinance_delivery()
        
        self._mf_set_state('wfd')

    def _create_microfinance_delivery(self):
        """Create and confirm the delivery of the products with the warehouse's
        Microfinance Delivery operation type, to its destination (Customers):
        Odoo's standard delivery and valuation. Each product is checked on
        hand in its quantity."""
        lines = self.product_line_ids
        if not lines:
            raise ValidationError(_('%s has no products to deliver.') % self.name)
        if not self.in_recovery:
            if not self.warehouse_location_id:
                raise ValidationError(_('Please select the Warehouse Location the asset is delivered from.'))
            if self.warehouse_location_id.usage != 'internal':
                raise ValidationError(_('%s is not a stock location.') % self.warehouse_location_id.display_name)
        # the stock check is Stop Negative Stock's: without it the delivery may go below zero
        if not self.in_recovery and (self.warehouse_location_id.company_id or self.env.company).stop_negative_stock:
            Quant = self.env['stock.quant'].sudo()
            short = [line for line in lines
                     if Quant._get_available_quantity(line.product_id, self.warehouse_location_id) < line.quantity]
            if short:
                self.asset_availability = 'not_available'
                raise ValidationError(_('Not enough stock at %(location)s for: %(products)s. Kindly initiate a '
                                        'purchase request to replenish it.') % {
                    'location': self.warehouse_location_id.display_name,
                    'products': ', '.join('%s (%s needed)' % (l.product_id.display_name, l.quantity) for l in short)})

        # Delivery created as superuser: the Microfinance group checked by the
        # calling action is the gate. It leaves from the warehouse location
        # (after a recovery: where the asset was taken back to), with the
        # Microfinance Delivery type of that warehouse.
        location = self.recovered_location_id if self.in_recovery else self.warehouse_location_id
        picking_type = self.env['stock.warehouse'].sudo()._get_program_type('microfinance_delivery', location or None)
        source = location or picking_type.default_location_src_id or picking_type.warehouse_id.lot_stock_id
        destination = picking_type.default_location_dest_id or self.env.ref('stock.stock_location_customers')
        scheduled = datetime.combine(self.delivery_date, time(0, 0, 0)) if self.delivery_date else fields.Datetime.now()
        picking = self.env['stock.picking'].sudo().create({
            'partner_id': self.donee_id.id,
            'picking_type_id': picking_type.id,
            'location_id': source.id,
            'location_dest_id': destination.id,
            'origin': self.name,
            'source_record_ref': '%s,%s' % (self._name, self.id),
            'scheduled_date': scheduled,
            'move_ids': [(0, 0, {
                'name': line.product_id.display_name,
                'product_id': line.product_id.id,
                'product_uom_qty': line.quantity,
                'product_uom': line.product_id.uom_id.id,
                'location_id': source.id,
                'location_dest_id': destination.id,
                'date': scheduled,
            }) for line in lines.sudo()],
        })
        picking.action_confirm()
        picking.action_assign()
        self.picking_ids = [(4, picking.id)]
        return picking

    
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
            # single-product callers: the product becomes the only product line
            if vals.get('product_id') and not vals.get('product_line_ids'):
                vals['product_line_ids'] = [(0, 0, {'product_id': vals['product_id'], 'quantity': 1})]
            vals.pop('product_id', None)
        return super().create(vals_list)
    
    # --- Recovery Process: New Methods and State Flow ---
    def action_temp_recovered(self):
        """A movable asset is taken back from the donee: the return wizard
        (every product delivered, at its quantity); other loans go on at once."""
        self._mf_check(_('Temporary Recovered'), ('in_recovery',), RECOVERY)
        if self.asset_type != 'movable_asset':
            self._mf_set_state('recover')
            return True
        action = self.env['ir.actions.actions']._for_xml_id('bn_microfinance.return_microfinance_product_action')
        action['views'] = [[self.env.ref('bn_microfinance.return_microfinance_product_view_form').id, 'form']]
        action['context'] = {
            'default_donee_id': self.donee_id.id,
            'default_product_domain': self.product_line_ids.product_id.ids,
            'default_product_id': self.product_id.id,
            'default_source_document': self.name,
            'default_microfinance_id': self.id,
        }
        return action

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