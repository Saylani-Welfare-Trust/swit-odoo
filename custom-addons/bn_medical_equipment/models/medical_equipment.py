from odoo import models, fields, api, _
from odoo.exceptions import AccessError, ValidationError, UserError

import re
import logging
import requests
import json
from dateutil.relativedelta import relativedelta
from odoo.addons.bn_master_setup import portal_http

_logger = logging.getLogger(__name__)

# CNIC regular expression
cnic_pattern = r'^\d{5}-\d{7}-\d{1}$'
portal_sync_selection = [
    ('not_synced', 'Not Synced'),
    ('syncing', 'Syncing'),
    ('synced', 'Synced'),
    ('error', 'Sync Error'),
]

status_selection = [       
    ('draft', 'Draft'),
    ('completed', 'Completed'),
    ('send_for_inquiry', 'Send for Inquiry'),
    ('inquiry', 'Inquiry Officer'),
    ('ceo_approval', 'Approval 1'),
    ('cfo_approval', 'Approval 2'),
    ('approved', 'Approved'),
    ('sd_received', 'Security Received'),
    ('payment_received', 'Payment Received'),
    ('validate', 'Validate'),
    ('return', 'Return'),
    ('refund_ceo_approval', 'Refund Approval'),
    ('refund', 'Refund'),
    ('payment_return','Payment Return'),
    ('donate', 'Donate'),
    ('waiting_for_inventory_approval', 'Waiting for Inventory Approval'),
    ('recovered', 'Recovered'),
    ('closed', 'Closed'),
]

case_type_selection = [
    ('referral', 'Referral Case'),
    ('100_percent', '100% Case'),
    ('50_percent', '50% Case'),
    ('below_50_percent', 'Below 50% Case'),
]




def _equipment_donee_domain(model):
    """Registered donees tagged Medical Equipment (tag 'medical'; the "Medical"
    tag of the Medical & Health POS patients is 'patient' and is not enough)."""
    return model.env['res.partner']._tag_domain('donee', 'medical', registered=True)

class MedicalEquipment(models.Model):
    _name = 'medical.equipment'
    # the application is filled in these states; its form is read-only after
    # them, except the fields each later step fills (bn_master_setup)
    _bn_edit_states = ('draft', 'completed')
    _description = "Medical Equipment"
    _inherit = ['step.activity.mixin', "mail.thread", "mail.activity.mixin", 'pos.link.mixin']



    donee_id = fields.Many2one('res.partner', string="Donee", domain=_equipment_donee_domain)
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id)
    picking_id = fields.Many2one('stock.picking', string="Picking")
    me_transfer_error = fields.Char(
        string='Transfer Problem', copy=False, readonly=True,
        help="Why the transfer could not be made when the security deposit was received.")
    return_picking_id = fields.Many2one('stock.picking', string="Return Picking")
    recovery_picking_id = fields.Many2one('stock.picking', string="Recovery Picking")
    sd_slip_id = fields.Many2one('medical.security.deposit', string="SD Slip", copy=False)
    last_sync_date = fields.Datetime('Last Sync Date')
    name = fields.Char('Name', default="New", copy=False)
    country_code_id = fields.Many2one(
        related='donee_id.country_code_id', string="Country Code", 
        store=True, readonly=False,
        inverse='_inverse_country_code_id'
    )
    area = fields.Many2one(
        related='donee_id.area', 
        string="Area", 
        store=True, 
        readonly=False,
        inverse='_inverse_area'
    )
    mobile = fields.Char(
        related='donee_id.mobile', string="Mobile No.", 
        store=True, size=10, readonly=False,
        inverse='_inverse_mobile'
    )    
    city = fields.Char(
        related='donee_id.city', string="City", 
        store=True, readonly=False,
        inverse='_inverse_city'
    )
    street = fields.Char(
        related='donee_id.street', string="Street", 
        store=True, readonly=False,
        inverse='_inverse_street'
    )
    cnic_no = fields.Char(
        related='donee_id.cnic_no', string="CNIC No.", 
        store=True, size=15, readonly=False,
        inverse='_inverse_cnic_no'
    )
    application_location_link = fields.Char(string="Applicant Location Link", store=True)
    portal_review_notes = fields.Text('Review Notes')
    is_actual_deposit_editable = fields.Boolean(
        compute='_compute_is_actual_deposit_editable',
        string='Is Editable',
        store=False
    )

    remaining_amount = fields.Monetary('Remaining Amount', currency_field='currency_id')
    inquiry_media = fields.Html(
            string="Inquiry Media",
            sanitize=False,   # IMPORTANT
        )
    
    general_remarks= fields.Text('General Remarks')
    remarks_approval1 = fields.Text('Approval(1) Remarks')
    remarks_approval2 = fields.Text('Approval(2) Remarks')
    employee_category_id = fields.Many2one('hr.employee.category', string="Employee Category", default=lambda self: self.env.ref('bn_welfare.inquiry_officer_hr_employee_category', raise_if_not_found=False).id)


    date_of_birth = fields.Date(
        related='donee_id.date_of_birth', string="Date of Birth", 
        store=True, readonly=False,
        inverse='_inverse_date_of_birth'
    )
    age = fields.Integer('Age',compute="_compute_age", store=True)

    gender = fields.Selection(
        related='donee_id.gender', string="Gender", 
        store=True, readonly=False,
        inverse='_inverse_gender'
    )  
    state = fields.Selection(selection=status_selection, string="Status", default="draft")
    
    # Actual deposit percentage - determines case type automatically
    actual_deposit_percentage = fields.Float('Actual Deposit Percentage (%)', compute="_compute_actual_deposit_percentage", store=True)
    actual_amount = fields.Float('Amount')
    case_type = fields.Char('Case Type', compute='_compute_case_type', store=True)
    employee_id = fields.Many2one('hr.employee', string="Employee")
    loan_request_amount = fields.Float('Loan Request Amount')


    
    # Welfare portal fields for Below 50% cases
    welfare_portal_id = fields.Char('Portal ID', readonly=True)
    Portal_acknowledgment = fields.Boolean('Portal Acknowledgment' )
    
    total_amount = fields.Monetary('Total Amount', currency_field='currency_id',compute='_compute_total_amount',store=True)
    service_charges = fields.Monetary('Service Charges', currency_field='currency_id')

    is_donee_register = fields.Boolean('Is Donee Register', compute="_set_is_donee_register", store=True)

    approval_button_check = fields.Boolean('Approval Button Check', compute='_compute_approval_button_check')

    move_id = fields.Many2one('account.move', string="Account Move")

    medical_equipment_line_ids = fields.One2many('medical.equipment.line', 'medical_equipment_id', string="Medical Equipments")

    portal_sync_status = fields.Selection(selection=portal_sync_selection, string='Portal Sync Status', default='not_synced')
    portal_last_sync_message = fields.Text('Portal Last Sync Message')
    portal_application_id = fields.Char('Portal Application ID')
    is_synced = fields.Boolean('Is Synced')
    portal_donee_id = fields.Char('Portal Donee ID')
    initial_deposit_percentage = fields.Float(
        string="Initial Deposit %",
        readonly=True
    )
    medical_equipment_reference_id = fields.Many2one(
        'medical.equipment.reference',
        string='Medical Equipment Reference',
        help='Reference selected from Master Setup medical equipment references.'
    )
    reference_line_ids = fields.One2many(
        'medical.equipment.line',
        compute='_compute_reference_lines',
        string='Reference Items',
        readonly=True
    )
    employee_domain = fields.Char('Employee Domain', compute='_compute_employee_domain')
    
    refund_remarks_approval1 = fields.Text('Refund Approval Remarks')
    refund_approved_by_1 = fields.Many2one('res.users', string='Refund Approved By', readonly=True, copy=False)
    refund_approved_date_1 = fields.Datetime('Refund Approved On', readonly=True, copy=False)

    def _inverse_mobile(self):
        for rec in self:
            if rec.donee_id:
                rec.donee_id.mobile = rec.mobile

    def _inverse_area(self):
        for rec in self:
            if rec.donee_id:
                rec.donee_id.area = rec.area

    def _inverse_city(self):
        for rec in self:
            if rec.donee_id:
                rec.donee_id.city = rec.city

    def _inverse_street(self):
        for rec in self:
            if rec.donee_id:
                rec.donee_id.street = rec.street

    def _inverse_cnic_no(self):
        for rec in self:
            if rec.donee_id:
                rec.donee_id.cnic_no = rec.cnic_no

    def _inverse_gender(self):
        for rec in self:
            if rec.donee_id:
                rec.donee_id.gender = rec.gender

    def _inverse_date_of_birth(self):
        for rec in self:
            if rec.donee_id:
                rec.donee_id.date_of_birth = rec.date_of_birth

    def _inverse_country_code_id(self):
        for rec in self:
            if rec.donee_id:
                rec.donee_id.country_code_id = rec.country_code_id.id

    @api.depends('employee_category_id', 'donee_id')
    def _compute_employee_domain(self):
        for record in self:
            if record.employee_category_id:
                record.employee_domain = f"[('category_ids', 'in', [{record.employee_category_id.id}]),('area.id', '=', [{record.donee_id.area.id}])]"
            else:
                record.employee_domain = "[]"
    

    @api.onchange('actual_deposit_percentage')
    def _onchange_actual_deposit_percentage(self):
        if self.actual_deposit_percentage:
            if self.medical_equipment_reference_id:
                # Force exactly 0% when medical equipment exists
                if self.actual_deposit_percentage != 0:
                    self.actual_deposit_percentage = 0.0
                    return {
                        'warning': {
                            'title': 'Value Changed',
                            'message': 'Actual Deposit Percentage must be 0% when Medical Equipment Reference is selected.'
                        }
                    }
            else:
                # Without medical equipment: force 1-100
                if self.actual_deposit_percentage < 1:
                    self.actual_deposit_percentage = 1.0
                elif self.actual_deposit_percentage > 100:
                    self.actual_deposit_percentage = 100.0

    @api.constrains('actual_deposit_percentage', 'medical_equipment_reference_id')
    def _check_deposit_percentage(self):
        for record in self:
            if record.medical_equipment_reference_id:
                # With medical equipment: exactly 0%
                if record.actual_deposit_percentage != 0:
                    raise ValidationError(
                        "Actual Deposit Percentage must be 0% when Medical Equipment Reference is selected!"
                    )
            else:
                # Without medical equipment: only 1-100
                if record.actual_deposit_percentage < 1 or record.actual_deposit_percentage > 100:
                    raise ValidationError(
                        "Actual Deposit Percentage must be between 1 and 100% when no Medical Equipment Reference is selected!"
                    )
    @api.depends('medical_equipment_reference_id')
    def _compute_reference_lines(self):
        for record in self:
            if record.medical_equipment_reference_id:
                # Find all medical.equipment records that use the same reference
                referring_records = self.env['medical.equipment'].search([
                    ('medical_equipment_reference_id', '=', record.medical_equipment_reference_id.id)
                ])
                # Collect all medical_equipment_line_ids from those records
                all_lines = referring_records.mapped('medical_equipment_line_ids')
                record.reference_line_ids = all_lines
            else:
                record.reference_line_ids = False
                
    @api.depends('state', 'case_type')
    def _compute_is_actual_deposit_editable(self):
        for record in self:
            if record.state in ['inquiry', 'draft', 'ceo_approval']:
                record.is_actual_deposit_editable = True
            elif record.state == 'completed' and record.case_type in  ['50_percent', '100_percent']:
                record.is_actual_deposit_editable = True
            else:
                record.is_actual_deposit_editable = False

    @api.constrains('actual_deposit_percentage')
    def _check_actual_deposit_percentage(self):
        for record in self:
            # Always check valid range
            if record.actual_deposit_percentage < 0 or record.actual_deposit_percentage > 100:
                raise ValidationError("Actual Deposit Percentage must be between 0 and 100.")

    def _check_me_state(self, allowed, action):
        labels = dict(status_selection)
        for rec in self:
            if rec.state not in allowed:
                raise UserError(_('"%(action)s" is not possible for %(name)s in status "%(state)s".') % {
                    'action': action, 'name': rec.name, 'state': labels.get(rec.state, rec.state)})

    def action_reject(self):
        # the button is the group's: also refused over RPC
        if not self.env.su and not any(self.env.user.has_group(group) for group in ('bn_medical_equipment.medical_equipment_manager_group', 'bn_medical_equipment.medical_equipment_ceo_approval_group', 'bn_medical_equipment.medical_equipment_cfo_approval_group')):
            raise AccessError(_('You are not allowed to do this action.'))
        self._check_me_state(('draft', 'completed', 'inquiry', 'send_for_inquiry', 'ceo_approval', 'cfo_approval'), _('Reject'))
        # a deposit cheque still pending would be cleared into a closed request
        pending = self.env['medical.security.deposit'].sudo().search(
            [('medical_equipment_id', 'in', self.ids), ('state', '=', 'pending')])
        if pending:
            raise UserError(_(
                'Cannot reject %(requests)s: its security deposit cheque %(deposits)s is still pending. Cancel the '
                'cheque (POS Cheques > Cancel) or wait until it clears or bounces.',
                requests=', '.join(pending.medical_equipment_id.mapped('name')),
                deposits=', '.join(pending.mapped(lambda d: d.cheque_no or d.name))))
        self.state = 'closed'

    @api.depends('date_of_birth')
    def _compute_age(self):
        for record in self:
            if record.date_of_birth:
                today = fields.Date.today()
                age = relativedelta(today, record.date_of_birth).years
                record.age = age
            else:
                record.age = 0

    @api.constrains('date_of_birth')
    def _check_age(self):
        for record in self:
            if record.date_of_birth:
                today = fields.Date.today()
                age = relativedelta(today, record.date_of_birth).years
                
                if age < 18:
                    raise ValidationError(
                        _("Age must be at least 18 years old. Current age: %s years") % age
                    )

    @api.depends('actual_deposit_percentage', 'state', 'initial_deposit_percentage')
    def _compute_case_type(self):
        for record in self:
            if record.medical_equipment_reference_id:
                record.case_type = '50_percent'
                continue

            percentage = record.actual_deposit_percentage

            # ✅ Draft: fully dynamic
            if record.state == 'draft':
                if percentage == 100.0:
                    record.case_type = '100_percent'
                elif percentage == 50.0:
                    record.case_type = '50_percent'
                elif percentage < 50.0:
                    record.case_type = 'below_50_percent'
                else:
                    record.case_type = '50_percent'
                continue

            # ✅ Non-draft states: restrict downgrade
            if record.initial_deposit_percentage >= 50:
                # ❌ Prevent going below 50
                if percentage < 50.0:
                    record.case_type = '50_percent'
                    continue

            # ✅ Normal logic for allowed cases
            if percentage == 100.0:
                record.case_type = '100_percent'
            elif percentage == 50.0:
                record.case_type = '50_percent'
            elif percentage < 50.0:
                record.case_type = 'below_50_percent'
            else:
                record.case_type = '50_percent'

    @api.onchange('medical_equipment_reference_id')
    def _onchange_medical_equipment_reference_id(self):
        if self.medical_equipment_reference_id:
            self.actual_deposit_percentage = 0.0
        else:
            # Reset to default when medical equipment is removed
            self.actual_deposit_percentage = 100.0            

    @api.onchange('date_of_birth')
    def _onchange_date_of_birth(self):
        if self.date_of_birth:
            today = fields.Date.today()
            
            # Check for future dates
            if self.date_of_birth.year == today.year or self.date_of_birth.year > today.year:
                raise ValidationError('Invalid Date of Birth. Please enter a valid past date.')
            
            # Check age - must be 18 or older
            age = relativedelta(today, self.date_of_birth).years
            if age < 18:
                raise ValidationError(f'Age must be at least 18 years old. Current age: {age} years.')

    @api.constrains('cnic_no')
    def _check_cnic_no_format(self):
        for record in self:
            if record.cnic_no:
                if not re.match(cnic_pattern, record.cnic_no):
                    raise ValidationError("Invalid CNIC format. Please use XXXXX-XXXXXXX-X")
                parts = record.cnic_no.split('-')
                if len(parts[0]) != 5 or len(parts[1]) != 7 or len(parts[2]) != 1:
                    raise ValidationError("Invalid CNIC format. Ensure the parts have the correct number of digits.")


    def write(self, vals):

        # Handle medical equipment reference logic
        if vals.get('medical_equipment_reference_id'):
            vals['actual_deposit_percentage'] = 0.0
            vals.setdefault('initial_deposit_percentage', 0.0)

        # Handle actual_deposit_percentage validation
        if 'actual_deposit_percentage' in vals:
            for record in self:
                new_value = vals.get('actual_deposit_percentage')
                initial_value = record.initial_deposit_percentage

                if new_value < 0 or new_value > 100:
                    raise ValidationError("Value must be between 0 and 100.")

                if record.state != 'draft' and initial_value >= 50:
                    if new_value < 50:
                        raise ValidationError(
                            "You cannot change value below 50 because initial value was 50 or above."
                        )

        result = super(MedicalEquipment, self).write(vals)
        if vals.get('state') == 'sd_received':
            # the security deposit is received: the transfer is made at once
            self._me_auto_transfer()
        if vals.get('donee_id'):
            self._add_donee_medical_tag()
        return result

    def _add_donee_medical_tag(self):
        """Tag an existing donee for Medical Equipment without replacing tags."""
        medical_tag = self.env.ref(
            'bn_profile_management.medical_partner_category',
            raise_if_not_found=False,
        )
        if medical_tag:
            # sudo, as Profile Management adds tags: a Medical Equipment user may have
            # no right to edit contacts, and adding a tag is allowed on a Registered profile
            for partner in self.mapped('donee_id').sudo():
                if partner.exists() and medical_tag not in partner.category_id:
                    partner._profile_write({'category_id': [(4, medical_tag.id)]})


            
    def is_valid_cnic_format(self, cnic):
        return bool(re.fullmatch(r'\d{5}-\d{7}-\d', cnic))

    @api.onchange('cnic_no')
    def _onchange_cnic_no(self):
        if self.cnic_no:
            cleaned_cnic = re.sub(r'[^0-9]', '', self.cnic_no)
            if len(cleaned_cnic) >= 13:
                self.cnic_no = f"{cleaned_cnic[:5]}-{cleaned_cnic[5:12]}-{cleaned_cnic[12:]}"
            elif len(cleaned_cnic) > 5:
                self.cnic_no = f"{cleaned_cnic[:5]}-{cleaned_cnic[5:]}"

            if not self.is_valid_cnic_format(self.cnic_no):
                raise ValidationError('Invalid CNIC No. format ( acceptable format XXXXX-XXXXXXX-X )')
    
    @api.depends('medical_equipment_line_ids.security_deposit', 'medical_equipment_line_ids.quantity')
    def _compute_total_amount(self):
        for record in self:
            total = 0.0
            for line in record.medical_equipment_line_ids:
                # The security_deposit is now calculated based on actual_deposit_percentage
                total += line.security_deposit * line.quantity
            record.total_amount = total

    def action_register_donee(self):
        """
        Register the donee with area validation
        """
        self.ensure_one()
        
        # Validate area is selected
        if not self.donee_id.area:
            raise ValidationError(
                _('Please select an Area before registering the Donee.')
            )
        
        # Optional: Verify the area is active in master setup
        area_obj = self.env['area']
        area_exists = area_obj.search([
            ('id', '=', int(self.donee_id.area)),  # Convert selection value to int
            ('active_status', '=', True)
        ])
        
        if not area_exists:
            raise ValidationError(
                _('Selected Area is not valid or inactive. Please select a valid area.')
            )
        
        # Call partner's register method
        try:
            self.donee_id.action_register()
            self.is_donee_register = True
        except ValidationError as e:
            # Re-raise with more context if needed
            raise ValidationError(
                _('Failed to register Donee: %s') % str(e)
            )

    @api.depends('actual_amount', 'medical_equipment_line_ids.base_security_deposit', 'medical_equipment_line_ids.quantity')
    def _compute_actual_deposit_percentage(self):
        """
        Percentage = (actual_amount / full security deposit of all lines) * 100
        Full deposit uses base_security_deposit (not security_deposit) to avoid a
        circular dependency, since security_deposit itself depends on this percentage.
        """
        for record in self:
            actual_deposit_amount = sum(
                line.base_security_deposit * line.quantity
                for line in record.medical_equipment_line_ids
            )
            if actual_deposit_amount:
                record.actual_deposit_percentage = (record.actual_amount / actual_deposit_amount) * 100
            else:
                record.actual_deposit_percentage = 0.0
    
    @api.depends('donee_id')
    def _set_is_donee_register(self):
        for rec in self:
            rec.is_donee_register = False
            if rec.donee_id and rec.donee_id.state == 'register':
                rec.is_donee_register = True
    
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('medical_equipment') or ('New')

            if vals.get('medical_equipment_reference_id'):
                vals['actual_deposit_percentage'] = 0.0
                vals.setdefault('initial_deposit_percentage', 0.0)
            elif 'actual_deposit_percentage' in vals:
                vals['initial_deposit_percentage'] = vals['actual_deposit_percentage']
        records = super().create(vals_list)
        for record, vals in zip(records, vals_list):
            if vals.get('donee_id'):
                record._add_donee_medical_tag()
            # If donee is selected and registered, check portal status
            if vals.get('donee_id'):
                donee = self.env['res.partner'].browse(vals.get('donee_id'))
                if donee and donee.state == 'register':
                    # Try to check if donee exists in portal and update portal_donee_id
                    try:
                        existing_donee = record._check_donee_exists_in_portal()
                        if existing_donee and existing_donee.get('id'):
                            record.write({
                                'portal_donee_id': existing_donee.get('id'),
                                'portal_sync_status': 'synced'
                            })
                            _logger.info(f"Linked existing portal donee {existing_donee.get('id')} to new record {record.id}")
                    except Exception as e:
                        _logger.warning(f"Could not check portal donee during create: {str(e)}")
        return records
    
    @api.depends('state', 'case_type', 'Portal_acknowledgment')
    def _compute_approval_button_check(self):
        for rec in self:
            # Condition 1: Completed and not below_50_percent
            condition_completed = (
                rec.state == 'completed' and 
                rec.case_type != 'below_50_percent'
            )
            # Condition 2: Inquiry and portal_acknowledgment is True
            condition_inquiry = (
                rec.state == 'inquiry' and 
                rec.Portal_acknowledgment is True  # or rec.portal_acknowledgment == True
            )
            # Button visible if either condition is True
            rec.approval_button_check = condition_completed or condition_inquiry
    
    def action_return(self):  
        """
        Automatically create return picking and update state
        """
        self.ensure_one()
        self._check_me_state(('validate',), _('Return'))

        if not self.picking_id:
            raise ValidationError('No stock picking found to return. Please validate the equipment first.')

        if self.picking_id.state != 'done':
            raise ValidationError('Stock picking must be validated before returning.')

        # Create return wizard and generate return picking
        return_wizard = self.env['stock.return.picking'].with_context(
            active_id=self.picking_id.id,
            active_ids=[self.picking_id.id],
            active_model='stock.picking'
        ).create({})
        # back into the request's Source Location (where it left from)
        if self.source_location_id:
            return_wizard.location_id = self.source_location_id
        
        # Create the return picking
        result = return_wizard.create_returns()
        
        if result and result.get('res_id'):
            return_picking = self.env['stock.picking'].browse(result['res_id'])
            
            # Update medical equipment record
            self.write({
                'return_picking_id': return_picking.id,
                'state': 'return'
            })
            
            # Optional: Validate the return picking automatically
            return_picking.action_confirm()
            return_picking.action_assign()
            return_picking.button_validate()
            for product_line in self.medical_equipment_line_ids:
                for lot in product_line.lot_ids:
                    if lot.lot_consume:
                        lot.lot_consume = False
            # Show success message and open the return picking
            return True
        
        raise ValidationError('Failed to create return picking.')
    
    def _me_create_transfer(self):
        """The request's delivery: the Medical Equipment operation type of its
        Warehouse, from its Source Location, reserved with its serials and left
        to the storekeeper (the request is Validated when it is done). Made as
        superuser: the security deposit (or Create Transfer) is the gate."""
        self.ensure_one()
        if self.picking_id and self.picking_id.state != 'cancel':
            return self.picking_id
        operation_type = self._me_picking_type()
        source = self.source_location_id or operation_type.default_location_src_id \
            or operation_type.warehouse_id.lot_stock_id
        destination = operation_type.default_location_dest_id or self.env.ref('stock.stock_location_customers')
        # the serials (reserved for this application when it was completed) must be there
        for line in self.medical_equipment_line_ids.filtered('lot_ids'):
            missing = line.lot_ids.filtered(lambda lot: not self.env['stock.quant'].sudo().search_count([
                ('lot_id', '=', lot.id), ('location_id', 'child_of', source.id), ('quantity', '>', 0)]))
            if missing:
                raise UserError(_('%(lots)s of %(product)s are not in %(location)s, where the equipment is shipped from.') % {
                    'lots': ', '.join(missing.mapped('name')), 'product': line.product_id.display_name,
                    'location': source.display_name})
        stock_picking = self.env['stock.picking'].sudo().create({
            'picking_type_id': operation_type.id,
            'partner_id': self.donee_id.id,
            'location_id': source.id,
            'location_dest_id': destination.id,
            'origin': self.name,
            'source_record_ref': '%s,%s' % (self._name, self.id),
            'scheduled_date': fields.Datetime.now(),
            'move_ids': [(0, 0, {
                'product_id': product_line.product_id.id,
                'product_uom_qty': product_line.quantity,
                'product_uom': product_line.product_id.uom_id.id,
                'location_id': source.id,
                'location_dest_id': destination.id,
                'name': product_line.product_id.name,
                # the request's own serials, not any of the location's
                'lot_ids': [(6, 0, product_line.lot_ids.ids)],
            }) for product_line in self.medical_equipment_line_ids],
        })
        stock_picking.action_confirm()
        stock_picking.action_assign()
        request = self.sudo()
        request.picking_id = stock_picking
        request.me_transfer_error = False
        # the request shows where the equipment leaves from
        request._bn_follow_picking(stock_picking)
        return stock_picking

    def _me_auto_transfer(self):
        """Security Received: the transfer is made automatically. If it cannot be
        (a serial not in the Source Location...), the deposit stays received and
        the request shows why, with Create Transfer to try again."""
        for request in self:
            if request.state not in ('sd_received', 'payment_received') or (
                    request.picking_id and request.picking_id.state != 'cancel'):
                continue
            try:
                with self.env.cr.savepoint():
                    request._me_create_transfer()
            except (UserError, ValidationError) as error:
                message = error.args[0] if error.args else str(error)
                request.sudo().me_transfer_error = message
                request.sudo().message_post(body=_('The transfer could not be made: %s') % message)

    def action_create_transfer(self):
        """Create Transfer: the automatic transfer failed or was cancelled."""
        if not self.env.su and not self.env.user.has_group('bn_medical_equipment.medical_equipment_user_group'):
            raise AccessError(_('You are not allowed to do this action.'))
        self._check_me_state(('sd_received', 'payment_received'), _('Create Transfer'))
        for request in self:
            if request.picking_id and request.picking_id.state != 'cancel':
                raise UserError(_('The transfer of %s exists already.') % request.name)
            request._me_create_transfer()
        return True

    def action_validate(self):
        """Former Validate button (still called by older clients): Create Transfer."""
        return self.action_create_transfer()

    def _me_picking_done(self, picking):
        """The storekeeper validated the request's transfer."""
        for request in self.filtered(lambda r: r.picking_id == picking and r.state in ('sd_received', 'payment_received')):
            request.state = 'validate'

    def _me_picking_cancelled(self, picking):
        """The request's transfer was cancelled: Create Transfer makes a new one."""
        cancelled = self.filtered(lambda r: r.picking_id == picking and r.state in ('sd_received', 'payment_received'))
        cancelled.picking_id = False
        for request in cancelled:
            request.me_transfer_error = _('The transfer %s was cancelled.') % picking.name

    def action_approval(self):
        """
        Handle approval based on case type.
        - 0%: Approval 1 → Approval 2 with remarks required, then → Security Received
        - 100%: Approval 1 → Approval 2, then → Approved
        - 50%: Approval 1 → Approval 2 with remarks required for both
        - Below 50%: Same as 50% but also requires welfare portal & acknowledgment
        - Reference: Approval 1 → Approval 2 with no remarks
        - All case types require two approvals.
        """
        self.ensure_one()

        # The step is the approval role: Approval 1 from Completed / Inquiry,
        # Approval 2 after that - also refused over RPC.
        if self.state in ('completed', 'inquiry'):
            group, role = 'bn_medical_equipment.medical_equipment_ceo_approval_group', _('Approval 1')
            if not self.approval_button_check:
                raise ValidationError(_('%s is not ready for approval yet.') % self.name)
        elif self.state in ('ceo_approval', 'cfo_approval'):
            group, role = 'bn_medical_equipment.medical_equipment_cfo_approval_group', _('Approval 2')
        else:
            raise ValidationError(_('This record has already been approved or is in an invalid state.'))
        if not self.env.su and not self.env.user.has_group(group):
            raise AccessError(_('Only the %(role)s approvers can approve %(name)s at this step.') % {
                'role': role, 'name': self.name})

        case_type = self.case_type
        current_state = self.state
        
        # Check if this is a 0% deposit case (medical equipment reference)
        is_zero_percent = self.medical_equipment_reference_id and self.actual_deposit_percentage == 0.0
        
        # Every medical equipment case requires Approval 1 and Approval 2.
        requires_two_approvals = True
        requires_remarks_ceo = case_type in ['50_percent', 'below_50_percent']
        requires_remarks_cfo = case_type in ['50_percent', 'below_50_percent']
        
        # Special validations for below_50_percent
        if case_type == 'below_50_percent':
            if not self.welfare_portal_id:
                raise ValidationError('Welfare Portal ID must be synced before approval for Below 50% cases.')
            if not self.Portal_acknowledgment:
                raise ValidationError('Welfare acknowledgment must be received before approval.')
        
        # State transitions
        if current_state in ['completed', 'inquiry']:
            # First approval: from completed/inquiry to ceo_approval
            # For 0% cases, also require remarks_approval1
            if requires_remarks_ceo and not self.remarks_approval1:
                raise ValidationError('Approval(1) remarks are required for this case type.')
            if is_zero_percent and not self.remarks_approval1:
                raise ValidationError('Approval(1) remarks are required for 0% deposit cases.')
            self.write({'state': 'ceo_approval'})
            
        elif current_state == 'ceo_approval':
            # Second approval: from ceo_approval to cfo_approval or approved or sd_received
            if requires_two_approvals:
                # Need Approval 2
                if requires_remarks_cfo and not self.remarks_approval2:
                    raise ValidationError('Approval(2) remarks are required for this case type.')
                if is_zero_percent and not self.remarks_approval2:
                    raise ValidationError('Approval(2) remarks are required for 0% deposit cases.')
                
                # For 0% cases, after Approval 2 go to security received
                if is_zero_percent:
                    self.write({'state': 'sd_received'})
                else:
                    self.write({'state': 'cfo_approval'})
                
        elif current_state == 'cfo_approval':
            # Final approval to approved (for non-zero cases)
            self.write({'state': 'approved'})
            
        else:
            raise ValidationError('This record has already been approved or is in an invalid state.')

    
    def _create_donee_in_portal(self):
        """Create donee in welfare portal"""
        try:
            endpoint = self.env.company.create_donee_endpoint
            data = {
                "json": {
                    "name": self.donee_id.name or '',
                    "whatsapp": self.donee_id.mobile or '',
                    "cnic": (
                        self.donee_id.cnic_no.replace("-", "")
                        if self.donee_id.cnic_no else ""
                    ),
                    "odooId": self.donee_id.id
                }
            }
            result = self._make_welfare_api_call(endpoint, 'POST', data)
            return result
        except Exception as e:
            raise ValidationError(f"Failed to create donee in welfare portal: {str(e)}")

    
    def clean_url(self, url) :
        return (
            url.strip()
            .replace('\u200b', '')   # zero-width space
            .replace('\ufeff', '')   # BOM
            .replace('\u00a0', '')   # non-breaking space
        )
        
    def _make_welfare_api_call(self, endpoint, method='POST', data=None):
        """Make API call to welfare/Sadqa portal - similar to welfare.py pattern"""
        url = self.clean_url(f"{self.env.company.welfare_url}{endpoint}")
        headers = {
            'x-odoo-auth-key': f'{self.env.company.odoo_auth_key}',
            'Content-Type': 'application/json'
        }
        
        if data is not None:
            try:
                # Convert non-serializable types (dates, datetimes, Decimals, etc.) to JSON-safe values
                data = json.loads(json.dumps(data, default=str))
            except Exception as e:
                _logger.error("Failed to prepare JSON payload: %s", e)
                raise UserError(_("Failed to prepare request payload: %s") % e)
        
        _logger.info("Welfare API call %s %s", method, url)
        _logger.debug("Welfare API call data: %s", data)
        try:
            if method == 'POST':
                response = portal_http.session().post(url, headers=headers, json=data, timeout=30)
            else:
                response = portal_http.session().get(url, headers=headers, timeout=30)
            
            response.raise_for_status()
            result = response.json()
            _logger.debug("Welfare API %s answer: %s", url, result)
            
            if not result.get('json', {}):
                error_msg = result.get('error', 'Unknown error occurred')
                raise Exception(f"Portal API Error: {error_msg}")
            
            return result.get('json', {})
            
        except requests.exceptions.RequestException as e:
            # Keep the portal's response body: on a 4xx it says which field was rejected
            body = e.response.text[:1000] if e.response is not None else ''
            _logger.error("Welfare API Request failed: %s | response: %s", e, body)
            raise Exception(f"Network error: {str(e)}" + (f" | Portal response: {body}" if body else ''))
        except Exception as e:
            _logger.error(f"Welfare API Processing failed: {str(e)}")
            raise e
    
    def _show_notification(self, title, message, notification_type='info'):
        """Show notification dialog to user"""
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': message,
                'type': notification_type,
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},

            }
        }
    
    def action_show_picking(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Opertaion',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': self.picking_id.id,
            'target': 'current',
        }
    
    def action_show_return_picking(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Return',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': self.return_picking_id.id,
            'target': 'current',
        }
    
    def action_show_recovery_picking(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Recovery',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': self.recovery_picking_id.id,
            'target': 'current',
        }
    
    def action_show_sd_slip(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Recovery',
            'res_model': 'medical.security.deposit',
            'view_mode': 'form',
            'res_id': self.sd_slip_id.id,
            'context': {
                'edit': 0
            },
            'target': 'current',
        }
    
    # ---------- SECURITY DEPOSIT (POS, cheque, direct deposit) ----------
    def _get_security_deposit(self):
        self.ensure_one()
        return self.sd_slip_id or self.env['medical.security.deposit'].search(
            [('medical_equipment_id', '=', self.id)], order='id desc', limit=1)

    def _receive_security_deposit(self, state, vals=None):
        """Record the security deposit of an approved request. 'paid' moves
        the request to Security Received; 'pending' waits for its cheque."""
        self.ensure_one()
        if self.state in ('draft', 'completed', 'send_for_inquiry', 'inquiry', 'ceo_approval', 'closed'):
            raise UserError(_('The security deposit of %s cannot be received in status "%s".') % (
                self.name, dict(status_selection).get(self.state, self.state)))
        deposit = self._get_security_deposit()
        vals = dict(vals or {}, state=state)
        if deposit:
            deposit.write(vals)
        else:
            deposit = self.env['medical.security.deposit'].create(dict({
                'medical_equipment_id': self.id,
                'donee_id': self.donee_id.id,
                'cnic_no': self.donee_id.cnic_no or '',
                'amount': self.total_amount,
                'date': fields.Date.today(),
            }, **vals))
        if self.sd_slip_id != deposit:
            self.sd_slip_id = deposit
        if state == 'paid' and self.state in ('cfo_approval', 'approved'):
            self.state = 'sd_received'
        return deposit

    def _bounce_security_deposit(self, deposit=None):
        """The cheque of the security deposit bounced: the request waits for
        a new deposit again."""
        self.ensure_one()
        deposit = deposit or self._get_security_deposit()
        if deposit:
            deposit.state = 'bounced'
        if self.state == 'sd_received':
            # the equipment is not handed over: its open transfer is cancelled
            picking = self.sudo().picking_id
            if picking and picking.state not in ('done', 'cancel'):
                picking.action_cancel()
            self.sudo().write({'picking_id': False, 'me_transfer_error': False})
            self.state = 'cfo_approval'

    def action_show_move(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Journal Entry',
            'res_model': 'account.move',
            'view_mode': 'form',
            'res_id': self.move_id.id,
            'target': 'current',
        }

    def action_recovery(self):
        """
        Automatically create recovery picking and update state
        """
        self.ensure_one()
        self._check_me_state(('validate',), _('Recovery'))

        if not self.picking_id:
            raise ValidationError('No stock picking found to return. Please validate the equipment first.')
        if self.return_picking_id:
            raise ValidationError('This record picking has already been recovered.')
        
        if self.picking_id.state != 'done':
            raise ValidationError('Stock picking must be validated before returning.')
        
        # Create return wizard and generate recovery picking
        return_wizard = self.env['stock.return.picking'].with_context(
            active_id=self.picking_id.id,
            active_ids=[self.picking_id.id],
            active_model='stock.picking'
        ).create({})
        # back into the request's Source Location (where it left from)
        if self.source_location_id:
            return_wizard.location_id = self.source_location_id
        
        # Create the recovery picking
        result = return_wizard.create_returns()
        
        if result and result.get('res_id'):
            recovery_picking = self.env['stock.picking'].browse(result['res_id'])
            recovery_picking.origin = self.name
            recovery_picking.is_medical_recovery = True
            
            for product_line in self.medical_equipment_line_ids:
                for lot in product_line.lot_ids:
                    if lot.lot_consume:
                        lot.lot_consume = False
            # Show success message and open the return picking
            # Update medical equipment record
            self.write({
                'recovery_picking_id': recovery_picking.id,
                'state': 'waiting_for_inventory_approval'
            })
            
            # Show success message and open the recovery picking
            return True
        
        raise ValidationError('Failed to create recovery picking.')
    
    def action_request_refund(self):
        """Initiate the refund approval flow from the Return state."""
        self._check_me_state(('return',), _('Request Refund'))
        self.write({'state': 'refund_ceo_approval'})

    def action_refund_approve(self):
        """Handle refund approval. Only one approval is required now."""
        self.ensure_one()
        self._check_me_state(('refund_ceo_approval',), _('Refund Approval'))
        if not self.env.user.has_group('bn_medical_equipment.medical_equipment_ceo_approval_group'):
            raise UserError(_('You are not allowed to approve a refund.'))

        case_type = self.case_type
        is_zero_percent = self.medical_equipment_reference_id and self.actual_deposit_percentage == 0.0
        
        # Determine if remarks are required (keeping the same logic as before for the first approval)
        requires_remarks = case_type in ['50_percent', 'below_50_percent'] or is_zero_percent

        if requires_remarks and not self.refund_remarks_approval1:
            raise ValidationError('Refund Approval remarks are required for this case type.')

        # Single approval: Move directly to 'refund' state
        self.write({
            'state': 'refund',
            'refund_approved_by_1': self.env.user.id,
            'refund_approved_date_1': fields.Datetime.now(),
        })

        return True
    
    def action_donate(self):
        self._check_me_state(('return',), _('Donate'))
        return {
            'type': 'ir.actions.act_window',
            'name': 'Product Wizard',
            'res_model': 'medical.equipment.donation',
            'view_mode': 'form',
            'context': {
                'default_medical_equipment_id': self.id,
                'default_amount': self.total_amount
            },
            'target': 'new',
        }


    def _find_matching_application(self, applications):
        """Find matching application from portal data"""
        for app in applications:
            # Match by CNIC (most reliable)
            # _logger.info(f"Checking application: {app} and id is system {self.id} portal {app.get('id')}" )
            if app.get('department') != "medical":
                continue
            # Results are already filtered by the inquiry officer's employee ID; pick this record by
            # the portal application ID saved at sync time, else by the donee's CNIC
            portal_ids = {str(i) for i in (self.portal_application_id, self.welfare_portal_id) if i}
            if portal_ids and str(app.get('id')) in portal_ids:
                return app
        cnic = (self.cnic_no or '').replace('-', '')
        for app in applications:
            if (cnic and app.get('department') == "medical"
                    and str(app.get('cnicNo') or '').replace('-', '') == cnic):
                return app
        return None            
    
    def action_complete(self):
        self.ensure_one()
        self._check_me_state(('draft',), _('Complete'))
        if not self.medical_equipment_line_ids:
            raise ValidationError(_('You must add Medical Equipment Line before completing.'))
        
        if self.donee_id and self.donee_id.state != 'register':
            raise ValidationError(_('Donee must be in register state before completing the application.'))
        
        # Check if donee is already in portal to avoid duplicate registration
        if self.donee_id.state == 'register':
            try:
                # Check if donee already exists in portal
                existing_donee = self._check_donee_exists_in_portal()
                
                # If donee exists in portal, we don't need to register again
                if existing_donee and existing_donee.get('id'):
                    _logger.info(f"Donee {self.donee_id.name} already exists in portal with ID: {existing_donee.get('id')}")
                    # Just update the portal_donee_id if not set
                    if not self.portal_donee_id:
                        self.write({
                            'portal_donee_id': existing_donee.get('id'),
                            'portal_sync_status': 'synced'
                        })
                else:
                    # Donee doesn't exist in portal, will be created during sync
                    _logger.info(f"Donee {self.donee_id.name} not found in portal, will create during sync")
            except Exception as e:
                _logger.warning(f"Error checking donee in portal: {str(e)}")
                # Continue anyway, the sync process will handle it
        
        # Process lot consumption
        for product_line in self.medical_equipment_line_ids:
            for lot in product_line.lot_ids:
                if lot.lot_consume:
                    raise ValidationError(f"Lot {lot.name} has already been consumed. Please select a different lot.")
                lot.lot_consume = True
        
        self.state = 'completed'

    def _mark_application_synced(self):
        """Mark application as synced in portal"""
        data = {
                "json":{

                "odooId": self.id,
                "department": "medical",
            }
        }
        result = self._make_sadqa_api_call(self.env.company.mark_application_endpoint, 'POST', data)
        return result


    def _handle_existing_application(self, portal_application):
            """Handle existing application found in portal"""
            # Mark application as synced in portal
            self._mark_application_synced()
            
            return {
            'action': 'linked_existing',
            'application_id': portal_application.get('id'),
            'message': f"✅ Existing application linked successfully. Application ID: {portal_application.get('id')}",
            'details': f"Donee: {portal_application.get('name')}"
        }



    def action_send_for_inquiry(self):
        if not self:
            raise UserError("Please select at least one record.")

        invalid = self.filtered(lambda r: r.state != 'completed')
        if invalid:
            raise UserError("Some selected records are not completed and cannot be processed.")

        success_msgs = []
        error_msgs = []

        for rec in self:
            if not rec.name:
                error_msgs.append(f"[{rec.display_name}] Donee name is required.")
                continue
            if not rec.cnic_no and not rec.donee_id.mobile:
                error_msgs.append(f"[{rec.display_name}] CNIC or WhatsApp/Mobile is required.")
                continue
            try:
                rec.write({
                    'portal_sync_status': 'syncing',
                    'portal_last_sync_message': f"Sync started at {fields.Datetime.now()}"
                })
                existing_donee = rec._check_donee_exists_in_portal()
                result = rec._handle_new_application(existing_donee)
                rec._update_sync_status_success(result)
                rec._create_sync_chatter_message(result)
                rec.state = 'send_for_inquiry'
                success_msgs.append(f"[{rec.display_name}] {result['message']}")
            except Exception as e:
                error_message = f"[{rec.display_name}] Portal sync failed: {str(e)}"
                rec.write({
                    'portal_sync_status': 'error',
                    'portal_last_sync_message': error_message,
                    'is_synced': False,
                })
                rec.message_post(body=f"❌ {error_message}")
                error_msgs.append(error_message)

        summary = ""
        if success_msgs:
            summary += "Success:\n" + "\n".join(success_msgs) + "\n"
        if error_msgs:
            summary += "Errors:\n" + "\n".join(error_msgs)
        if not summary:
            summary = "No records processed."

        return self._show_notification('Send for Inquiry Results', summary, 'info')

    def _create_sync_chatter_message(self, result):
        """Create chatter message for sync activity"""
        message_body = f"""
        <b>🔄 Sadqa Jaria Portal Sync Completed</b>
        <br/>
        <b>Action:</b> {result['action'].replace('_', ' ').title()}
        <br/>
        <b>Status:</b> ✅ Success
        <br/>
        <b>Message:</b> {result['message']}
        <br/>
        <b>Details:</b> {result.get('details', 'N/A')}
        <br/>
        <b>Sync Date:</b> {fields.Datetime.now()}
        """
        
        self.message_post(body=message_body)



    def _handle_new_application(self, existing_donee):
        """Handle creation of new application/donee in portal"""
        donee_data = None
        
        if not existing_donee:
            # Create new donee in portal
            donee_data = self._create_donee_in_portal()
        already_on_portal = False
        try:
            portal_application = self.create_portal_application()
        except Exception as e:
            # An earlier attempt already created this application on the portal (odooId = self.id):
            # link to it instead of failing
            if 'already exists' not in str(e):
                raise
            already_on_portal = True
            existing_app, _note = self._search_portal_applications()
            portal_application = existing_app or {}
            _logger.info("Application for %s already exists on portal; linking it (%s)", self.display_name, portal_application.get('id'))
        portal_application_id = portal_application.get('id') or self.welfare_portal_id or self.portal_application_id

        
        # Update disbursement record with portal information
        update_vals = {
            'portal_donee_id': donee_data.get('id') if donee_data else existing_donee.get('id'),
            'is_synced': True,
            'last_sync_date': fields.Datetime.now(),
            'portal_application_id': portal_application_id,
            'welfare_portal_id': portal_application_id,
        }
        
        self.write(update_vals)
        
        action = 'created_donee' if not existing_donee else 'linked_existing_donee'
        message = "✅ New donee created in portal" if not existing_donee else "✅ Existing donee linked in portal "
        if already_on_portal:
            message += f" | 📋 Application already on portal, linked{f' (ID: {portal_application_id})' if portal_application_id else ''} "
        else:
            message += f" | 📋 Application created with ID: {portal_application_id} " if portal_application_id else f" Portal application not created Error {portal_application.get('code', 'Unknown error')}"
        
        return {
            'action': action,
            'donee_id': donee_data.get('id') if donee_data else existing_donee.get('id'),
            'message': message,
            'details': f"Donee ID: {donee_data.get('id') if donee_data else existing_donee.get('id')}"
        }        
    
    def _check_donee_exists_in_portal(self):
        """Check if donee already exists in portal using multiple criteria"""
        if not self.donee_id:
            return None
        
        try:
            # Method 1: Check by odooId (most reliable)
            data = {
                "json": {
                    "odooId": self.donee_id.id
                }
            }
            _logger.info(f"Checking donee by odooId: {self.donee_id.id}")
            result = self._make_sadqa_api_call(f'{self.env.company.check_donee_endpoint}', 'POST', data)
            
            if result and result.get('id'):
                _logger.info(f"Donee found by odooId: {result.get('id')}")
                return result
            
            # Method 2: Check by CNIC
            if self.donee_id.cnic_no:
                cnic_clean = self.donee_id.cnic_no.replace("-", "")
                data = {
                    "json": {
                        "cnic": cnic_clean
                    }
                }
                _logger.info(f"Checking donee by CNIC: {cnic_clean}")
                result = self._make_sadqa_api_call(f'{self.env.company.check_donee_endpoint}', 'POST', data)
                
                if result and result.get('id'):
                    _logger.info(f"Donee found by CNIC: {result.get('id')}")
                    # Update odooId mapping if found by CNIC
                    self._update_donee_odoo_mapping(result.get('id'))
                    return result
            
            # Method 3: Check by mobile/whatsapp
            if self.donee_id.mobile:
                data = {
                    "json": {
                        "whatsapp": self.donee_id.mobile
                    }
                }
                _logger.info(f"Checking donee by mobile: {self.donee_id.mobile}")
                result = self._make_sadqa_api_call(f'{self.env.company.check_donee_endpoint}', 'POST', data)
                
                if result and result.get('id'):
                    _logger.info(f"Donee found by mobile: {result.get('id')}")
                    # Update odooId mapping if found by mobile
                    self._update_donee_odoo_mapping(result.get('id'))
                    return result
            
            _logger.info("Donee not found in portal by any criteria")
            return None
            
        except Exception as e:
            _logger.error(f"Error checking donee in portal: {str(e)}")
            return None

    def _update_donee_odoo_mapping(self, portal_donee_id):
        """Update portal mapping for donee if found by alternate criteria"""
        if not self.env.company.update_donee_mapping_endpoint:
            _logger.info("Donee mapping not updated: no Update Donee Mapping Endpoint in the company settings")
            return
        try:
            data = {
                "json": {
                    "odooId": self.donee_id.id,
                    "portalId": portal_donee_id
                }
            }
            self._make_sadqa_api_call(f'{self.env.company.update_donee_mapping_endpoint}', 'POST', data)
            _logger.info(f"Updated donee mapping: Odoo ID {self.donee_id.id} -> Portal ID {portal_donee_id}")
        except Exception as e:
            _logger.warning(f"Failed to update donee mapping: {str(e)}")

    def _update_sync_status_success(self, result):
        """Update successful sync status"""
        self.write({
            'portal_sync_status': 'synced',
            'portal_last_sync_message': f"Success: {result['message']} at {fields.Datetime.now()}"
        })
   
    def _make_sadqa_api_call(self, endpoint, method='POST', data=None):
        """Make API call to Sadqa Jaria portal"""
        url = f"{self.env.company.welfare_url}{endpoint}"
        headers = self._get_sadqa_api_headers()

        url = self.clean_url(url)

        if data is not None:
            try:
                # Convert non-serializable types (dates, datetimes, Decimals, etc.) to JSON-safe values
                data = json.loads(json.dumps(data, default=str))
            except Exception as e:
                _logger.error("Failed to prepare JSON payload: %s", e)
                raise UserError(_("Failed to prepare request payload: %s") % e)

        _logger.info("Sadqa Jaria API call %s %s", method, url)
        _logger.debug("Sadqa Jaria API call data: %s", data)
        try:
            if data is None :
                response = portal_http.session().post(url, headers=headers, timeout=30)
            else :
                response = portal_http.session().post(url, headers=headers, json=data, timeout=30)

            
            response.raise_for_status()
            result = response.json()
            _logger.debug("Sadqa Jaria API %s answer: %s", url, result)

            
            if not result.get('json', {}):
                error_msg = result.get('error', 'Unknown error occurred')
                raise Exception(f"Portal API Error: {error_msg}")
                
            return result.get('json', {})
            
        except requests.exceptions.RequestException as e:
            # Keep the portal's response body: on a 4xx it says which field was rejected
            body = e.response.text[:1000] if e.response is not None else ''
            _logger.error("Sadqa Jaria API Request failed: %s | response: %s", e, body)
            raise Exception(f"Network error: {str(e)}" + (f" | Portal response: {body}" if body else ''))
        except Exception as e:
            _logger.error(f"Sadqa Jaria API Processing failed: {str(e)}")
            raise e
    
    def _get_sadqa_api_headers(self):
        """Get API authentication headers"""
        return {
            'x-odoo-auth-key': f'{self.env.company.odoo_auth_key}',
            'Content-Type': 'application/json'
        }



    def action_check_portal_status(self):
        """Check current status in portal"""
        self.ensure_one()
        
     
        donee_data = self._check_donee_exists_in_portal()
        if donee_data:
            message = f"✅ Donee exists in portal. Name: {donee_data.get('name')}"
        else:
            self._create_donee_in_portal()
            message = "✅ Donee created in portal"
        # Check for applications
        application, search_note = self._search_portal_applications()
        # _logger.info(f"Applications found: {application}")
        app_state = application.get('status') if application else None
        inquiry_reports = application.get('inquiryReports') if application else None
        all_media = []
        all_remarks = []
        if isinstance(inquiry_reports, list):
            for report in inquiry_reports:
                media = report.get('media') if isinstance(report, dict) else None
                remarks = report.get('remarks') if isinstance(report, dict) else None
                if media:
                    for url in media:
                        all_media.append(f'<a href="{url}" target="_blank">View Image</a>')
                if remarks:
                    all_remarks.append(remarks)
        if not application:
            message += f" | ⚠️ Application not found in portal search (officer {self.employee_id.barcode}, CNIC {self.cnic_no}, department medical): {search_note}"
        elif app_state != 'inquiry_complete':
            message += f" | 📋 Portal status: {app_state} (data is imported only when status is inquiry_complete)"
        if app_state == 'inquiry_complete': # type: ignore
            self.write({"inquiry_media": '<br/>'.join(all_media) if all_media else ''})
            self.write({"portal_review_notes": '\n'.join(all_remarks) if all_remarks else '' })
            self.write({"welfare_portal_id": application.get('id')})
            self.write({"Portal_acknowledgment": application.get('welfareAcknowledgment', True)})
            self.write({"state":"inquiry"})
            result = self._handle_existing_application(application)
            message += f" | 📋 application status: {app_state} "
            if result and isinstance(result, dict) and 'message' in result:
                message += f" | 📋 {result['message']} "
            else:
                message += " | 📋 No applications found"     # type: ignore
        return self._show_notification('Portal Status Check', message, 'info')
    
    def _search_portal_applications(self):
        """Search for matching applications in portal"""
        """Returns (application or None, note explaining why nothing matched)"""
        endpoint = self.env.company.search_endpoint
        officer_code = (self.employee_id.barcode or '').strip()
        if not officer_code:
            return None, f"Inquiry Officer {self.employee_id.name or ''} has no Badge ID (barcode)"
        portal_id = self.welfare_portal_id or self.portal_application_id
        # Search by department first, then by the portal application id saved at sync time;
        # the officer-only search is kept as a last resort (it returns at most 50 unsynced rows)
        attempts = [('department', {"department": "medical"})]
        if portal_id:
            attempts.append(('department+applicationId', {"department": "medical", "applicationId": portal_id}))
            attempts.append(('department+id', {"department": "medical", "id": portal_id}))
        attempts.append(('officer', {"employeeId": officer_code}))
        notes = []
        last_list = []
        for label, payload in attempts:
            try:
                applications = self._make_sadqa_api_call(endpoint, 'POST', {"json": payload})
            except Exception as e:
                _logger.info("Portal search [%s] %s failed: %s", label, payload, e)
                notes.append(f"{label}: error {str(e)[:120]}")
                continue
            if isinstance(applications, dict):
                applications = [applications]
            if not isinstance(applications, list):
                notes.append(f"{label}: unexpected data {str(applications)[:120]}")
                continue
            departments = {}
            for a in applications:
                if isinstance(a, dict):
                    dept = repr(a.get('department'))
                    departments[dept] = departments.get(dept, 0) + 1
            notes.append(f"{label}: {len(applications)} result(s) {departments}")
            matching_app = self._find_matching_application(applications)
            if matching_app:
                _logger.info("Portal search [%s] matched application %s", label, matching_app.get('id'))
                return matching_app, ''
            last_list = applications
        medical_ids = [(a.get('id'), a.get('cnicNo'), a.get('odooId')) for a in last_list
                       if isinstance(a, dict) and a.get('department') == 'medical']
        return None, ("searches tried -> " + "; ".join(notes) + ". "
                      f"Medical (portal id, CNIC, odooId) in last result: {medical_ids or 'none'}; "
                      f"this record odooId={self.id}, portal id={portal_id or '-'}")


    def create_portal_application(self):
        """Create application in Sadqa Jaria portal"""
        officer_code = (self.employee_id.barcode or '').strip()
        if not officer_code:
            raise UserError(_("Inquiry Officer %s has no Badge ID (barcode); the portal needs it.")
                            % (self.employee_id.name or ''))
        data_list = []
        for line in self.medical_equipment_line_ids:
            data_list.append({
                "medicalEquipmentCategoryId": line.medical_equipment_category_id.id or None,
                "productId": line.product_id.display_name,
                "quantity": line.quantity,
                "baseSecurityDeposit": line.base_security_deposit,
                "actualDepositPercentage": line.actual_deposit_percentage,
                "securityDeposit": line.security_deposit,
        })
        data = {
            "json": {
                "applicationData": {
                    "odooId": self.id,
                    "doneeOdooId": self.donee_id.id,
                    "inquiryOfficerEmployeeId": officer_code,
                    "department": "medical",
                    "form": {
                        "category": "medical",
                        "subcategory": "medical",
                        # same format and key as bn_welfare, which the portal accepts
                        "date": str(fields.Date.today()),
                        "loanRequestAmount": self.loan_request_amount,
                        "applicantInformation": {
                            "name": self.donee_id.name,
                            "fatherName": self.donee_id.father_name,
                            "cnic": self.cnic_no,
                            "phoneNumber": self.donee_id.mobile,
                            "whatsappNumber": self.donee_id.mobile,
                            "applicantLocationLink": self.application_location_link,
                        },
                        "medicalInfo": {
                            "state": self.state ,
                            "actualDepositPercentage": self.actual_deposit_percentage,
                            "caseType": self.case_type,
                            "totalAmount": self.total_amount,
                            "serviceCharges": self.service_charges,
                            "remarks": self.general_remarks,
                            "welfarePortalId": self.welfare_portal_id,
                            "welfareAcknowledgment": self.Portal_acknowledgment,
                            "medicalEquipmentLines": data_list,
                        },
                    }
                }
            }
        }
        result = self._make_sadqa_api_call(
            self.env.company.create_application_endpoint,  # endpoint from res.company
            'POST',
            data
        )
        return result