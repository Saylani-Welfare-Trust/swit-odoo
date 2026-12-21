from markupsafe import Markup
from odoo import models, fields, _, api, Command
from odoo.exceptions import AccessError, ValidationError, UserError

import requests

import base64
import logging
import time
from dateutil.relativedelta import relativedelta
import json
from odoo.addons.bn_profile_management.models.partner_tag_domain import tag_domain
from urllib.parse import urlparse
from odoo.addons.bn_master_setup import portal_http

_logger = logging.getLogger(__name__)

# Portal search paging: send {limit, cursor}; the next cursor is the page's nextCursor when the portal
# sends one, else the portal id of the last record of the previous page.
PORTAL_SEARCH_PAGE_LIMIT = 100   # portal accepts 1-100 per page
PORTAL_SEARCH_MAX_PAGES = 200    # safety stop (up to 20,000 applications) so paging can never loop forever
# A button click searches the portal list for this long at most, so the request ends before the
# server's time limit; the scheduled action pages through the whole list.
PORTAL_SEARCH_BUTTON_SECONDS = 45
PORTAL_API_TIMEOUT = 30          # seconds per portal request
PORTAL_MIN_REQUEST_SECONDS = 3   # with less time left before the deadline, no further page is requested


class PortalSearchTimeout(Exception):
    """The portal search reached its deadline before the end of the portal's list"""


WF = 'bn_welfare.%s'
# Change Inquiry Officer / Reopen Inquiry: full path on the portal server, see _welfare_inquiry_endpoint
WELFARE_OFFICER_ROUTES = {
    # Welfare (individual) route: the portal looks the application up in Welfare
    'changeInquiryOfficer': '/rpc/odoo/changeInquiryOfficer',
    # no Welfare route shared yet: the institutional one only finds Sadqa e Jariya applications (NOT_FOUND)
    'reopenInquiry': '/rpc/odoo/institutional/reopenInquiry',
}
# the Approval Certificate can be printed again from these statuses (HOD lines only in mem_approve)
APPROVAL_CERTIFICATE_STATES = ('mem_approve', 'approve', 'recurring', 'disbursed')
# a completed inquiry is reopened before the Final Approval
WELFARE_REOPEN_STATES = ('inquiry', 'committee_approval', 'hod_approve')
# the portal's changeInquiryOfficer moves an open inquiry only: once completed, Reopen Inquiry
WELFARE_CHANGE_OFFICER_STATES = ('send_for_inquiry',)
# Revert goes one status back along this flow
WELFARE_FLOW = ('draft', 'completed', 'send_for_inquiry', 'inquiry', 'committee_approval', 'hod_approve',
                'mem_approve', 'approve', 'recurring', 'disbursed')
WELFARE_NO_REVERT_STATES = ('draft', 'disbursed', 'reject', 'recurring', 'approve')
# Who acts on a welfare in each status (send on, revert, reject).
STEP_GROUPS = {
    'completed': WF % 'group_bn_welfare_user',
    'send_for_inquiry': WF % 'group_bn_welfare_user',
    'inquiry': WF % 'group_bn_welfare_user',
    'committee_approval': WF % 'group_bn_welfare_committee',
    'hod_approve': WF % 'group_welfare_hod',
    'mem_approve': WF % 'group_welfare_member',
    'approve': WF % 'group_welfare_member',
    'recurring': WF % 'group_welfare_member',
    'return': WF % 'group_welfare_member',
}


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
    ('completed', 'Completed'),
    ('send_for_inquiry', 'Send for Inquiry'),
    ('inquiry', 'Inquiry Officer'),
    ('committee_approval', 'Committee Approval'),
    ('hod_approve', 'HOD Approval'),
    ('mem_approve', 'Final Approval'),
    ('approve', 'Approved'),
    ('recurring', 'Recurring'),
    ('disbursed', 'Disbursed'),
    ('reject', 'Rejected'),
    ('return', 'Returned'),
]

portal_sync_selection = [
    ('not_synced', 'Not Synced'),
    ('syncing', 'Syncing'),
    ('synced', 'Synced'),
    ('error', 'Sync Error'),
]

order_type_selection = [
    ('one_time', 'One Time'),
    ('recurring', 'Recurring'),
]



def _portal_odoo_id(application):
    """The Odoo id a portal application points to (the portal may send it as text), or None"""
    if not isinstance(application, dict):
        return None
    try:
        return int(application.get('odooId'))
    except (TypeError, ValueError):
        return None

class Welfare(models.Model):
    _name = 'welfare'
    # the application is filled in these states; its form is read-only after
    # them, except the fields each later step fills (bn_master_setup)
    _bn_edit_states = ('draft', 'completed', 'send_for_inquiry', 'inquiry')
    _description = "Welfare"
    _inherit = ['step.activity.mixin', "mail.thread", "mail.activity.mixin"]

    def init(self):
        super().init()
        # the former "consolidated lines" model (never used, removed): its table stays
        # behind when Odoo removes the model on upgrade
        self.env.cr.execute('DROP TABLE IF EXISTS welfare_consolidated_line CASCADE')

    order_type = fields.Selection(order_type_selection, string="Order Type")

    donee_id = fields.Many2one('res.partner', string="Donee", domain=tag_domain('donee', 'welfare', registered=True))
    employee_id = fields.Many2one('hr.employee', string="Employee")
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id)
    is_individual = fields.Boolean('Is Individual', default=False) 
    employee_category_id = fields.Many2one('hr.employee.category', string="Employee Category", default=lambda self: self.env.ref('bn_welfare.inquiry_officer_hr_employee_category', raise_if_not_found=False).id)
    employee_category_id_officer = fields.Many2one(
        'hr.employee.category', 
        string='Officer Employee Category', 
        default=lambda self: self.env.ref('bn_welfare.assigned_officer_hr_employee_category', raise_if_not_found=False).id if self.env.ref('bn_welfare.assigned_officer_hr_employee_category', raise_if_not_found=False) else False
    )
    document_image_ids = fields.One2many(
    'welfare.document.image',
    'welfare_id',
    string='Document Images'
)
    name = fields.Char('Name', default="NEW", copy=False)
    cnic_no = fields.Char(related='donee_id.cnic_no', string="CNIC No.", store=True, size=15)
    father_name = fields.Char(related='donee_id.father_name', string="Father Name", store=True)
    father_cnic_no = fields.Char(related='donee_id.father_cnic_no', string="Father CNIC No.", store=True, size=15)
    old_system_id = fields.Char('Old System ID', copy=False)
    
    applicantLocationLink = fields.Char('Applicant Location Link') 
    date = fields.Date('Date', default=fields.Date.context_today)
    cnic_expiration_date = fields.Date(related='donee_id.cnic_expiration', string="CNIC Expiration Date", store=True)

    hod_remarks = fields.Text('HOD Remarks')
    member_remarks = fields.Text('Member Remarks')
    committee_remarks = fields.Text('Committee Remarks')
    rejection_remarks = fields.Text('Rejection Remarks')
    
    portal_last_sync_message = fields.Text('Portal Last Sync Message')

    application_form = fields.Binary('Application Form')
    application_form_name = fields.Char('Application Form Name')

    frc = fields.Binary('FRC')
    frc_name = fields.Char('FRC Name')
    

    electricity_bill_file = fields.Binary('Electricity Bill')
    electricity_bill_name = fields.Char('Electricity Bill Name')
    
    gas_bill_file = fields.Binary('Gas Bill')
    gas_bill_name = fields.Char('Gas Bill Name')
    family_cnic = fields.Binary('Family CNIC')
    family_cnic_name = fields.Char('Family CNIC Name')
    # Store raw URLs (never touched by sanitizer)
    application_form_urls  = fields.Text('Application Form URLs')
    frc_urls               = fields.Text('FRC URLs')
    electricity_bill_urls  = fields.Text('Electricity Bill URLs')
    gas_bill_urls          = fields.Text('Gas Bill URLs')
    family_cnic_urls       = fields.Text('Family CNIC URLs')
    # Computed fields for filtered document images
    # NOTE: One2many fields cannot be computed in Odoo (a comodel inverse name
    # is required and the ORM never calls a compute on x2many), so these were
    # broken no-op declarations. Replaced with the equivalent Many2many fields
    # computed from document_image_ids in _compute_filtered_images below.

    # Computed Html fields for display only — never written by the form

    state = fields.Selection(selection=state_selection, string="State", default='draft')
    # {status: user id} of who moved the application into each status (a revert is not counted):
    # that user is told when the application is reverted out of the status
    state_approvers = fields.Json('Status Approvers', copy=False, readonly=True)

    welfare_line_ids = fields.One2many('welfare.line', 'welfare_id', string="Welfare Lines")
    welfare_recurring_line_ids = fields.One2many('welfare.recurring.line', 'welfare_id', string='Welfare Recurring Lines')

    # Portal Details
    portal_application_id = fields.Char('Portal Application ID')
    portal_donee_id = fields.Char('Portal Donee ID')
    
    last_sync_date = fields.Datetime(string='Last Sync Date')

    is_synced = fields.Boolean('Is Synced')

    portal_sync_status = fields.Selection(selection=portal_sync_selection, string='Portal Sync Status', default='not_synced')

    portal_review_notes = fields.Text('Review Notes')
    inquiry_media = fields.Html(
        string="Inquiry Media",
        sanitize=False,   # IMPORTANT
    )
    previous_welfare_source_id = fields.Many2one(
        'welfare', 
        string="Previous Welfare Source",
        help="Used internally to copy document images on save",
        store=True  # Must be stored so it survives the create()
    )

    # Employee Informaiton Fields
    designation = fields.Char('Designation') 
    company_name = fields.Char('Company Name') 
    company_phone = fields.Char('Company Phone No.') 
    company_address = fields.Char('Company Address')

    service_duration = fields.Integer('Service Duration ( In Years )')

    monthly_salary = fields.Monetary('Monthly Salary', currency_field='currency_id', default=0)

    # Education Information
    educaiton_line_ids = fields.One2many('microfinance.education', 'welfare_id', string="Educaiton Lines")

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

    employee_domain = fields.Char('Employee Domain', compute='_compute_employee_domain')
    def _save_portal_images_to_document_model(self):
        field_config = {
            'application_form_urls': 'application_form',
            'frc_urls': 'frc',
            'electricity_bill_urls': 'electricity_bill',
            'gas_bill_urls': 'gas_bill',
            'family_cnic_urls': 'family_cnic',
        }

        urls_by_type = {}
        for url_field, doc_type in field_config.items():
            raw_urls = getattr(self, url_field, '') or ''
            urls_by_type[doc_type] = [u.strip() for u in raw_urls.splitlines() if u.strip()]

        # every picture downloaded at once, in parallel
        downloads = portal_http.download_all(url for urls in urls_by_type.values() for url in urls)

        Image = self.env['welfare.document.image']
        for doc_type, urls in urls_by_type.items():
            failed = [url for url in urls if isinstance(downloads.get(url), Exception)]
            if failed:
                # keep the pictures already saved for this document rather than lose them
                for url in failed:
                    _logger.error("Failed saving image from %s: %s", url, downloads[url])
                continue
            # the portal sync replaces them (only Welfare Admins delete documents by hand)
            self.document_image_ids.filtered(lambda img: img.document_type == doc_type).sudo().unlink()
            if urls:
                Image.create([{
                    'welfare_id': self.id,
                    'document_type': doc_type,
                    'image_data': base64.b64encode(downloads[url]).decode('utf-8'),
                    'image_filename': urlparse(url).path.rsplit('/', 1)[-1] or f"{doc_type}.jpg",
                    'source_url': url,
                } for url in urls])
                _logger.info("Saved %s %s image(s) for welfare %s", len(urls), doc_type, self.id)
    
    loan_request_amount = fields.Float(
        string='Loan Request Amount',
        default=0.0
    )

    
    loan_tenure_expected = fields.Selection(selection=loan_tenure_selection, string='Loan Tenure Expected')

    security_offered = fields.Char('Security Offered')

    # Guarator Information
    guarantor_line_ids = fields.One2many('microfinance.guarantor', 'welfare_id', string='Guarator Lines')

    # Family Detail
    dependent_person = fields.Integer('No. of Dependents')
    household_member = fields.Integer('Household members')

    family_line_ids = fields.One2many('microfinance.family', 'welfare_id', string='Family Lines')

    # Inquiry Committee Questions Tab
    applicant_occupation = fields.Char('Applicant Occupation / Source of Income', tracking=True)
    residence_ownership = fields.Selection([
        ('owned', 'Owned'),
        ('rented', 'Rented'),
        ('shared', 'Shared'),
    ], string='Residence Ownership', tracking=True)
    total_children = fields.Integer('Total Number of Children', tracking=True)
    boys_count = fields.Integer('Number of Boys', tracking=True)
    
    # Previous Disbursements for same Donee
    
    previous_disbursement_id = fields.Many2one(
        compute='_compute_previous_disbursement_id',
        comodel_name='welfare',
        string='Most Recent Previous Disbursement',
        store=False,
        help='Link to the most recent previous disbursement for this donee'
    )
    
    show_disburse_button = fields.Boolean(
        compute="_compute_show_disburse_button",
        store=False
    )
        # Inquiry Committee Questions Fields
    donee_house_status = fields.Char(
        string="Residential Status", 
        help="Does he own the house or live in a rented house?"
    )

    num_of_children = fields.Integer(
        string="Number of Children"
    )

    num_of_sons = fields.Integer(
        string="Number of Sons"
    )

    num_of_daughters = fields.Integer(
        string="Number of Daughters"
    )

    children_education = fields.Char(
        string="Children's Education", 
        help="Where do the children study? (School, College, or University)"
    )

    donee_issues = fields.Text(
        string="Donee Issues", 
        help="What are the issues/concerns related to the donee?"
    )
    @api.depends('donee_id.area', 'employee_category_id')
    def _compute_employee_domain(self):
        for record in self:
            domain = []

            if record.employee_category_id:
                domain.append(('category_ids', 'in', [record.employee_category_id.id]))

            if record.donee_id and record.donee_id.area:
                domain.append(('area', '=', record.donee_id.area.id))

            record.employee_domain = json.dumps(domain)

    def _get_previous_welfare(self):
        """Most recent other application of the same donee that is past draft"""
        self.ensure_one()
        if not self.donee_id:
            return self.browse()
        domain = [('donee_id', '=', self.donee_id.id), ('state', '!=', 'draft')]
        # _origin also excludes the saved record while the form is being edited
        if self._origin.id:
            domain.append(('id', '!=', self._origin.id))
        return self.search(domain, order='date desc, id desc', limit=1)

    @api.depends('donee_id')
    def _compute_previous_disbursement_id(self):
        """Compute the most recent previous disbursement for the same donee"""
        for rec in self:
            rec.previous_disbursement_id = rec._get_previous_welfare()

    @api.onchange('donee_id')
    def _onchange_donee_id_populate_data(self):
        """Auto-populate form data from most recent previous welfare record for existing donee"""
        previous_welfare = self._get_previous_welfare()
        # Reset on every donee change so another donee's documents are never copied
        self.previous_welfare_source_id = previous_welfare

        if previous_welfare:
            self.applicant_occupation = previous_welfare.applicant_occupation
            self.residence_ownership = previous_welfare.residence_ownership
            self.total_children = previous_welfare.total_children
            self.boys_count = previous_welfare.boys_count
            self.residence_type = previous_welfare.residence_type
            self.home_phone_no = previous_welfare.home_phone_no
            self.landlord_name = previous_welfare.landlord_name
            self.landlord_cnic_no = previous_welfare.landlord_cnic_no
            self.landlord_mobile = previous_welfare.landlord_mobile
            self.rental_shared_duration = previous_welfare.rental_shared_duration
            self.per_month_rent = previous_welfare.per_month_rent
            self.gas_bill = previous_welfare.gas_bill
            self.electricity_bill = previous_welfare.electricity_bill
            self.home_other_info = previous_welfare.home_other_info
            self.monthly_income = previous_welfare.monthly_income
            self.outstanding_amount = previous_welfare.outstanding_amount
            self.monthly_household_expense = previous_welfare.monthly_household_expense
            self.bank_account = previous_welfare.bank_account
            self.bank_name = previous_welfare.bank_name
            self.account_no = previous_welfare.account_no
            self.other_loan = previous_welfare.other_loan
            self.institute_name = previous_welfare.institute_name
            self.designation = previous_welfare.designation
            self.company_name = previous_welfare.company_name
            self.company_phone = previous_welfare.company_phone
            self.company_address = previous_welfare.company_address
            self.service_duration = previous_welfare.service_duration
            self.monthly_salary = previous_welfare.monthly_salary
            self.dependent_person = previous_welfare.dependent_person
            self.household_member = previous_welfare.household_member

            if previous_welfare.application_form_urls:
                self.application_form_urls = previous_welfare.application_form_urls
            if previous_welfare.frc_urls:
                self.frc_urls = previous_welfare.frc_urls
            if previous_welfare.electricity_bill_urls:
                self.electricity_bill_urls = previous_welfare.electricity_bill_urls
            if previous_welfare.gas_bill_urls:
                self.gas_bill_urls = previous_welfare.gas_bill_urls
            if previous_welfare.family_cnic_urls:
                self.family_cnic_urls = previous_welfare.family_cnic_urls

            return {
                'warning': {
                    'title': 'Data Auto-Populated',
                    'message': (
                        f'Form has been automatically populated with data from previous application '
                        f'{previous_welfare.name} dated {previous_welfare.date}.\n\n'
                        f'Document images will be copied when you save the record.\n\n'
                        f'Use "View Most Recent Disbursement" to open the previous application.'
                    )
                }
            }
    def _auto_disburse_if_all_lines_delivered(self):
        """Disburse the welfares whose lines are all disbursed. Called on
        records (a line was paid) or on the empty model (all of them)."""
        records = (self or self.search([])).filtered(lambda r: r.state in ('recurring', 'approve'))
        for rec in records:
            if rec.order_type == 'one_time':
                lines = rec.welfare_line_ids.filtered(lambda l: l.state != 'cancel')
                if lines and all(l.state == 'disbursed' for l in lines):
                    rec.state = 'disbursed'
            elif rec.order_type == 'recurring':
                lines = rec.welfare_recurring_line_ids
                if lines and all(l.state == 'disbursed' for l in lines):
                    rec.state = 'disbursed'
    
    def _compute_show_disburse_button(self):
        for rec in self:
            
            has_recurring = rec.order_type == 'recurring'

            # Visibility logic
            if has_recurring:
                # Show ONLY in recurring state
                rec.show_disburse_button = rec.state == 'recurring'
            else:
                # Show ONLY in approve state
                rec.show_disburse_button = rec.state == 'approve'


    def _check_count_values(self, vals):
        """Readable error instead of a crash when text reaches the numeric count fields
        (e.g. from a browser tab opened while they were still text fields)"""
        for fname in ('num_of_children', 'num_of_sons', 'num_of_daughters'):
            value = vals.get(fname)
            if isinstance(value, str) and value.strip() and not value.strip().isdigit():
                raise ValidationError(_(
                    "%s: only numbers are allowed, you can't use alphabets.",
                    self._fields[fname].string,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._check_count_values(vals)
            if not vals.get('name') or vals.get('name') in ('New', 'NEW'):
                seq = self.env['ir.sequence'].sudo().next_by_code('welfare_sequence')
                vals['name'] = seq if seq else _('New')
        records = super().create(vals_list)
        for record in records:
            record._copy_previous_documents()
        return records

    def write(self, vals):
        self._check_count_values(vals)
        res = super().write(vals)
        if vals.get('state') and not self.env.context.get('welfare_revert'):
            for rec in self:
                super(Welfare, rec).write({'state_approvers': {**(rec.state_approvers or {}), vals['state']: self.env.uid}})
        # Donee changed on an already saved application
        if vals.get('previous_welfare_source_id'):
            self._copy_previous_documents()
        return res

    def _copy_previous_documents(self):
        """Copy the document images of previous_welfare_source_id (set by the donee onchange)"""
        for record in self.filtered('previous_welfare_source_id'):
            # Keep documents already uploaded on this application, only fill the missing types
            existing_types = set(record.document_image_ids.mapped('document_type'))
            for img in record.previous_welfare_source_id.document_image_ids:
                if img.document_type in existing_types:
                    continue
                self.env['welfare.document.image'].sudo().create({
                    'welfare_id':     record.id,
                    'document_type':  img.document_type,
                    'image_data':     img.image_data,
                    'image_filename': img.image_filename,
                    'source_url':     img.source_url,
                })

            # Clear the helper field after copying so it doesn't linger
            record.previous_welfare_source_id = False
    
    def clean_url(self, url) :
        return (
            url.strip()
            .replace('\u200b', '')   # zero-width space
            .replace('\ufeff', '')   # BOM
            .replace('\u00a0', '')   # non-breaking space
        )

    
    def _make_sadqa_api_call(self, endpoint, method='POST', data=None, timeout=PORTAL_API_TIMEOUT):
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
        # the payload and answer are logged only at debug level: a search page holds 100
        # applications (slow to format, and donee details do not belong in the log)
        _logger.info("Sadqa Jaria API call %s", endpoint)
        _logger.debug("Sadqa Jaria API call %s data: %s", url, data)
        try:
            http = portal_http.session()
            if data is None :
                response = http.post(url, headers=headers, timeout=timeout)
            else :
                response = http.post(url, headers=headers, json=data, timeout=timeout)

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
    
    def _check_donee_exists_in_portal(self):
        """Check if donee already exists in portal"""
        try:
            data={
                    "json":{
                    "odooId": self.donee_id.id
                    }
                }    
            _logger.info(f"Donee checking query peremeters: {data}")
            result = self._make_sadqa_api_call(f'{self.env.company.check_donee_endpoint}','POST', data) # type: ignore
            return result
        except Exception as e:
            _logger.info(f"Donee not found in portal: {str(e)}")
            return None


    def action_check_portal_status(self):
        self.ensure_one()
        # only an inquiry on its way: applied later it would move the welfare back to Inquiry
        self._check_welfare_state(('send_for_inquiry',), _('Check Portal Status'))
        deadline = time.monotonic() + PORTAL_SEARCH_BUTTON_SECONDS

        if not self.is_synced:
            donee_data = self._check_donee_exists_in_portal()
            if not donee_data:
                self._create_donee_in_portal()

        application, timed_out = self._search_portal_applications(deadline)
        if not application and timed_out:
            return self._show_notification('Portal Status Check', _(
                "The portal's application list is too long to search within %(seconds)s seconds, and this "
                "application was not in the part searched. The scheduled action \"Welfare: Auto Check "
                "Portal Status\" searches the whole list in the background and moves the welfare to "
                "Inquiry once the inquiry is complete: make sure it is active in Settings > Technical > "
                "Scheduled Actions.", seconds=PORTAL_SEARCH_BUTTON_SECONDS), 'warning', sticky=True)
        message, pulled = self._apply_portal_application(application)
        if pulled:
            # Last step: all the portal data is saved in Odoo, now mark the application synced on the portal
            self.env.flush_all()
            result = self._handle_existing_application(application)
            message += f" | 📋 {result['message']}"
        return self._show_notification('Portal Status Check', message, 'info')

    def _apply_portal_application(self, application):
        """Pull a completed inquiry from the portal application into this record.

        Shared by the Check Portal Status button and the scheduled action.
        Returns (status message, pulled): the caller marks the application synced
        on the portal once pulled is True, as its last step.
        """
        self.ensure_one()
        app_state       = application.get('status') if application else None
        inquiry_reports = application.get('inquiryReports') if application else None

        all_media   = []
        all_remarks = []

        portal_to_html_field = {
            'applicationFormImages': 'application_form_urls',
            'frcImages':             'frc_urls',
            'electricityBillImages': 'electricity_bill_urls',
            'gasBillImages':         'gas_bill_urls',
            'familyCnicImages':      'family_cnic_urls',
        }

        document_aliases = {
            'applicationFormImages': (
                'applicationFormImages', 'applicationFormImage',
                'applicationForm', 'application_form_image',
            ),
            'frcImages': (
                'frcImages', 'frcImage', 'frc', 'frc_image',
            ),
            'electricityBillImages': (
                'electricityBillImages', 'electricityBillImage',
                'electricityBill', 'electricity_bill_image',
            ),
            'gasBillImages': (
                'gasBillImages', 'gasBillImage',
                'gasBill', 'gas_bill_image',
            ),
            'familyCnicImages': (
                'familyCnicImages', 'familyCnicImage',
                'familyCnic', 'family_cnic_image',
            ),
        }

        document_sources = [application]

        if isinstance(inquiry_reports, list):
            for report in inquiry_reports:
                if not isinstance(report, dict):
                    continue
                media   = report.get('media')
                remarks = report.get('remarks')
                if media:
                    for url in media:
                        all_media.append(f'<a href="{url}" target="_blank">View Image</a>')
                if remarks:
                    all_remarks.append(remarks)
                document_sources.append(report)

        # the completed inquiry moves the welfare on only from Send for Inquiry
        if app_state == 'inquiry_complete' and self.state == 'send_for_inquiry':
            write_vals = {
                'inquiry_media':       '<br/>'.join(all_media) if all_media else '',
                'portal_review_notes': '\n'.join(all_remarks) if all_remarks else '',
                'state':               'inquiry',
            }

            for portal_field, html_field in portal_to_html_field.items():
                raw_values = []

                for source in document_sources:
                    if not isinstance(source, dict):
                        continue
                    for alias in document_aliases.get(portal_field, (portal_field,)):
                        candidate = source.get(alias)
                        if candidate is None:
                            continue
                        if isinstance(candidate, list):
                            raw_values.extend(candidate)
                        else:
                            raw_values.append(candidate)

                valid_urls = [
                    r for r in raw_values
                    if r and isinstance(r, str) and (
                        r.startswith('http') or r.startswith('/web/content')
                    )
                ]

                if valid_urls:
                    write_vals[html_field] = '\n'.join(valid_urls)
                else:
                    write_vals[html_field] = ''

            # ── 1. Write URLs first ────────────────────────────────
            self.sudo().write(write_vals)

            # ── 2. Then download and save images ──────────────────
            self.sudo()._save_portal_images_to_document_model()

            return f" | 📋 application status: {app_state}", True

        return " | 📋 No applications found", False

    @api.model
    def _auto_check_portal_status(self):
        """Scheduled action: pull completed inquiries for applications already sent to the portal.

        Pages through the portal search once per run and matches every pending record
        from that single pass, instead of paging through the portal again per record.
        """
        company = self.env.company
        if not company.welfare_url or not company.odoo_auth_key or not company.search_endpoint:
            _logger.warning("Welfare portal status check skipped: portal URL, auth key, or search endpoint is missing.")
            return

        pending = self.search([
            ('state', '=', 'send_for_inquiry'),
            ('is_synced', '=', True),
            ('portal_application_id', '!=', False),
        ])
        if not pending:
            return

        result = pending._pull_portal_applications()
        _logger.info(
            "Welfare portal status check: %s of %s pending applications found in portal",
            len(result['pulled'] | result['waiting'] | result['failed']), len(pending),
        )

    def _pull_portal_applications(self, deadline=None):
        """Look all these records up in one pass through the portal's list, and pull the completed inquiries.

        Shared by the list's Check Portal Status and the scheduled action. With a ``deadline`` (a
        time.monotonic() value) no request and no record is started past it.
        Returns a dict: the records 'pulled' (inquiry completed, moved to Inquiry), 'waiting' (inquiry not
        completed yet) and 'failed'; 'answered' (the portal sent its list) and 'timed_out' (stopped at the
        deadline). A record in none of the three was not found, or not reached when timed out.
        """
        records_by_id = {record.id: record for record in self}
        found = set()
        result = {'pulled': self.browse(), 'waiting': self.browse(), 'failed': self.browse(),
                  'answered': False, 'timed_out': False}
        try:
            # Apply each application as its page arrives: if the run hits the server's time limit
            # on a long portal list, the records found before that are kept.
            for _page, applications in self._iter_portal_application_pages(deadline):
                result['answered'] = True
                for application in applications:
                    if not isinstance(application, dict) or application.get('department') != "welfare":
                        continue
                    odoo_id = _portal_odoo_id(application)
                    if odoo_id not in records_by_id or odoo_id in found:
                        continue
                    record = records_by_id[odoo_id]
                    if deadline is not None and time.monotonic() >= deadline:
                        # the pictures of the records before it took the time
                        raise PortalSearchTimeout(f"stopped before {record.name}")
                    found.add(odoo_id)
                    try:
                        with self.env.cr.savepoint():
                            message, pulled = record._apply_portal_application(application)
                            if pulled:
                                # as on the form's button: mark it synced on the portal last, once everything is saved
                                self.env.flush_all()
                                message += f" | 📋 {record._handle_existing_application(application)['message']}"
                        if pulled:
                            # The portal has been told this application is synced, so commit now:
                            # a later failure or timeout must not roll this record back.
                            self.env.cr.commit()
                        result['pulled' if pulled else 'waiting'] |= record
                        _logger.info("Welfare portal status for %s:%s", record.display_name, message)
                    except Exception:
                        _logger.exception("Could not check Welfare portal status for %s", record.display_name)
                        result['failed'] |= record
                if len(found) == len(records_by_id):
                    break
        except PortalSearchTimeout as e:
            _logger.warning("Welfare portal status check stopped at the time limit: %s", e)
            result['timed_out'] = True
        return result

    def action_bulk_check_portal_status(self):
        """Check Portal Status for the applications selected in the list: the portal's list is searched once
        for all of them (the form's button searches it for each record). Those not in Send for Inquiry are skipped."""
        action = _('Check Portal Status')
        if not self:
            raise UserError(_("Please select at least one record."))
        self._check_welfare_group(WF % 'group_bn_welfare_user', action)
        pending = self.filtered(lambda r: r.state == 'send_for_inquiry')
        if not pending:
            raise UserError(_('None of the selected applications is in "Send for Inquiry": there is no inquiry to check.'))
        company = self.env.company
        if not company.welfare_url or not company.odoo_auth_key or not company.search_endpoint:
            raise UserError(_("Set the portal URL, auth key and search endpoint in the Company settings first."))

        result = pending._pull_portal_applications(time.monotonic() + PORTAL_SEARCH_BUTTON_SECONDS)
        if not result['answered'] and not result['timed_out']:
            raise UserError(_("The portal did not answer, no application was checked. Please try again."))

        def names(records, limit=10):
            text = ', '.join(name or '-' for name in records[:limit].mapped('name'))
            return text + (_(" and %s more", len(records) - limit) if len(records) > limit else '')

        pulled, waiting, failed = result['pulled'], result['waiting'], result['failed']
        missing = pending - pulled - waiting - failed
        parts = []
        if pulled:
            parts.append(_("%(count)s moved to Inquiry: %(names)s.", count=len(pulled), names=names(pulled)))
        if waiting:
            parts.append(_("%(count)s inquiry not completed yet: %(names)s.", count=len(waiting), names=names(waiting)))
        if failed:
            parts.append(_("%(count)s failed (see the server log): %(names)s.", count=len(failed), names=names(failed)))
        if missing and result['timed_out']:
            parts.append(_("%(count)s not checked within %(seconds)s seconds, select them and click again: %(names)s.",
                           count=len(missing), seconds=PORTAL_SEARCH_BUTTON_SECONDS, names=names(missing)))
        elif missing:
            parts.append(_("%(count)s not found on the portal: %(names)s.", count=len(missing), names=names(missing)))
        if len(self) > len(pending):
            parts.append(_("%s skipped, not in Send for Inquiry.", len(self) - len(pending)))
        notification = self._show_notification(
            action, ' '.join(parts), 'warning' if failed or missing else 'success' if pulled else 'info', sticky=True)
        # refresh the list only: a full page reload would take the result off the screen
        notification['params']['next'] = {'type': 'ir.actions.client', 'tag': 'soft_reload'}
        return notification

    def _find_matching_application(self, applications):
        """Find matching application from portal data"""
        for app in applications:
            if not isinstance(app, dict):
                continue
            # Match by CNIC (most reliable)
            # _logger.info(f"Checking application: {app} and id is system {self.id} portal {app.get('id')}" )
            if _portal_odoo_id(app) == self.id and app.get('department') == "welfare":
                return app
        return None
    
    def _search_portal_applications(self, deadline=None):
        """Page through the portal search results until this record's application is found.

        Returns (application or None, timed_out): timed_out is True when the search stopped at
        ``deadline`` (a time.monotonic() value) before reaching the end of the portal's list.
        """
        try:
            for page, applications in self._iter_portal_application_pages(deadline):
                matching_app = self._find_matching_application(applications)
                if matching_app:
                    _logger.info(
                        f"Portal application for odooId {self.id} found on page {page}: "
                        f"id={matching_app.get('id')} status={matching_app.get('status')!r}"
                    )
                    return matching_app, False
        except PortalSearchTimeout as e:
            _logger.warning(f"Portal search for odooId {self.id} stopped at the time limit: {e}")
            return None, True
        _logger.info(f"No portal application found for odooId {self.id}")
        return None, False

    def _iter_portal_application_pages(self, deadline=None):
        """Yield (page number, applications) for the portal search endpoint.

        First one call without a body (yielded as page 0): the portal answers it with its
        whole list in one reply, in about 2 seconds, where paging takes one request per
        100 applications. A reply longer than a page is that whole list, and nothing more
        is requested.
        Otherwise each page is requested with {"limit", "cursor"}. The next cursor is the page's
        "nextCursor" when the portal answers {"data": [...], "nextCursor": ...}, otherwise the
        portal id ("id", or Mongo "_id") of the last record on the previous page (no cursor for
        the first page). The portal may also answer with a plain list.
        Paging stops at the last page, or when the cursor stops advancing; callers stop early
        by breaking out of the loop. With a ``deadline`` (a time.monotonic() value) no request
        runs past it, and PortalSearchTimeout is raised once it is reached.
        """
        endpoint = self.env.company.search_endpoint
        cursor = None
        seen_cursors = set()

        def request_timeout(page):
            """Seconds the next request may take, within the deadline"""
            if deadline is None:
                return PORTAL_API_TIMEOUT
            remaining = deadline - time.monotonic()
            if remaining < PORTAL_MIN_REQUEST_SECONDS:
                raise PortalSearchTimeout(f"stopped before page {page}")
            return min(PORTAL_API_TIMEOUT, remaining)

        try:
            result = self._make_sadqa_api_call(endpoint, timeout=request_timeout(0))
        except PortalSearchTimeout:
            raise
        except Exception as e:
            _logger.info(f"Portal search without paging failed ({e}); paging instead")
        else:
            applications = (result.get('data') or []) if isinstance(result, dict) else (result or [])
            _logger.info(f"Portal search without paging: {len(applications)} applications")
            yield 0, applications
            # a page holds at most PORTAL_SEARCH_PAGE_LIMIT applications: this was the whole list
            if len(applications) > PORTAL_SEARCH_PAGE_LIMIT:
                return

        for page in range(1, PORTAL_SEARCH_MAX_PAGES + 1):
            payload = {"json": {"limit": PORTAL_SEARCH_PAGE_LIMIT}}
            if cursor is not None:
                payload["json"]["cursor"] = cursor

            try:
                result = self._make_sadqa_api_call(endpoint, 'POST', payload, timeout=request_timeout(page))
            except PortalSearchTimeout:
                raise
            except Exception as e:
                # a request cut short by the deadline is a timeout, not the end of the list
                request_timeout(page)
                # (the call without paging was already tried, before page 1)
                _logger.warning(f"Portal search failed on page {page}: {e}")
                return

            if isinstance(result, dict):
                applications = result.get('data') or []
            else:
                applications = result or []

            if isinstance(result, dict) and 'nextCursor' in result:
                # The portal's own cursor: no next page when it is empty
                next_cursor = result.get('nextCursor') or None
                last_page = next_cursor is None
            else:
                # Cursor for the next page = portal id of the last record that has one.
                next_cursor = next(
                    (app.get('id') or app.get('_id') for app in reversed(applications)
                     if isinstance(app, dict) and (app.get('id') or app.get('_id'))),
                    None,
                )
                last_page = len(applications) < PORTAL_SEARCH_PAGE_LIMIT  # short page

            _logger.info(
                f"Portal search page {page} (cursor={cursor!r}): {len(applications)} applications, "
                f"next cursor={next_cursor!r}"
            )

            yield page, applications

            if last_page:
                return
            if next_cursor is None or next_cursor in seen_cursors:
                _logger.warning(
                    f"Portal search cannot advance past page {page} "
                    f"(cursor {next_cursor!r} missing or repeated); stopping"
                )
                return
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        _logger.warning(f"Portal search stopped after {PORTAL_SEARCH_MAX_PAGES} pages")

    def _mark_application_synced(self):
        """Mark application as synced in portal"""
        data = {
                "json":{

                "odooId": self.id,
                "department": "welfare"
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
    
    def _create_donee_in_portal(self):
        """Create donee in Sadqa Jaria portal"""
        donee = self.donee_id

        # Build a readable single-line address from standard partner fields
        address_parts = [
            donee.street,
            donee.street2,
            donee.city,
            donee.state_id.name if donee.state_id else None,
        ]
        full_address = ", ".join(part for part in address_parts if part)

        data = {
                "json":{
                "name": self.donee_id.name or '',
                "whatsapp": self.donee_id.mobile or '',
                "cnic": (
                    self.donee_id.cnic_no.replace("-", "")
                    if self.donee_id.cnic_no else ""
                ),
                "address": full_address,        
                "odooId": self.donee_id.id,
                "area" : self.donee_id.area.name if self.donee_id.area else '',
            }
        }
        result = self._make_sadqa_api_call(self.env.company.create_donee_endpoint, 'POST', data)
        return result

    def _portal_disbursement_info(self):
        """Form number, collection date, marriage date, products and their total for the portal
        (cancelled lines left out)"""
        lines = self.welfare_line_ids.filtered(lambda l: l.state != 'cancel')
        dates = [d for d in lines.mapped('collection_date') if d]
        # In Kind / Monetary Support Wedding lines only
        marriage_dates = [d for d in lines.filtered('is_wedding_type').mapped('marriage_date') if d]
        return {
            "formNumber": self.name,
            # lines can have their own date: the first one here, each line's below
            "collectionDate": str(min(dates)) if dates else None,
            "marriageDate": str(min(marriage_dates)) if marriage_dates else None,
            "totalAmount": sum(lines.mapped('total_amount')),
            "products": [{
                "productId": line.product_id.id,
                "productName": line.product_id.display_name,
                "applicationType": line.disbursement_application_type_id.name or None,
                "quantity": line.quantity,
                "amount": line.amount,
                "totalAmount": line.total_amount,
                "collectionDate": str(line.collection_date) if line.collection_date else None,
                "marriageDate": str(line.marriage_date)
                                if line.is_wedding_type and line.marriage_date else None,
            } for line in lines],
        }

    def _lines_without_marriage_date(self):
        """Wedding Disbursement Items without their Marriage Date (lines saved before it was required),
        as the user sees them: 'line 2 (Monetary Support Wedding)'"""
        self.ensure_one()
        return [
            f"line {number} ({line.disbursement_application_type_id.name})"
            for number, line in enumerate(self.welfare_line_ids, start=1)
            if line.state != 'cancel' and line.is_wedding_type and not line.marriage_date
        ]

    def _lines_without_product(self):
        """Disbursement Items sent to the portal that have no product, as the user sees them: 'line 2 (Ration)'"""
        self.ensure_one()
        return [
            f"line {number}" + (f" ({line.disbursement_application_type_id.name})"
                                if line.disbursement_application_type_id else '')
            for number, line in enumerate(self.welfare_line_ids, start=1)
            if line.state != 'cancel' and not line.product_id
        ]

    def create_portal_application(self):
        """Create application in Sadqa Jaria portal"""
        data = {
            "json": {
                "applicationData": {
                    "odooId": self.id,
                    "doneeOdooId": self.donee_id.id,
                    "inquiryOfficerEmployeeId": self.employee_id.barcode,
                    "department": "welfare",
                    "form": {
                        "category": "welfare",  # fix
                        "subcategory": "welfare",
                        "date": str(self.date) if self.date else None,
                        "loanRequestAmount": self.loan_request_amount,
                        "applicantInformation": {
                            "name": self.donee_id.name,
                            "fatherName": self.father_name,
                            "cnic": self.cnic_no,
                            "phoneNumber": self.donee_id.mobile,
                            "whatsappNumber": self.donee_id.mobile,
                            "applicantLocationLink": self.applicantLocationLink
                        },
                        "employmentInfo": {
                            "companyName": self.company_name,
                            "companyAddress": self.company_address,
                            "companyPhone": self.company_phone,
                            "designation": self.designation,
                            "durationOfService": self.service_duration,
                            "monthlySalary": self.monthly_salary
                        },
                        "residencyInfo": {
                            "residenceType": self.residence_type,
                            "homePhone": self.home_phone_no,
                            "landlordName": self.landlord_name,
                            "landlordCnic": self.landlord_cnic_no,
                            "landlordMobile": self.landlord_mobile,
                            "rentalDuration": self.rental_shared_duration,
                            "monthlyRent": self.per_month_rent,
                            "gasBill": self.gas_bill,
                            "electricityBill": self.electricity_bill,
                            "otherInfo": self.home_other_info
                        },
                        "disbursementInfo": self._portal_disbursement_info(),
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
            # The portal keys applications by odooId alone, so "already exists" can also mean another
            # record used this id (another department, or an older copy of this database).
            # Link only when it really is this welfare record: listed by the portal as a welfare
            # application, or sent from this record before (reverted to Completed and sent again)
            if f"odooId {self.id} already exists" not in str(e):
                raise
            portal_application, timed_out = self._search_portal_applications(
                time.monotonic() + PORTAL_SEARCH_BUTTON_SECONDS)
            portal_application = portal_application or {}
            if not portal_application.get('id') and not self.portal_application_id:
                if timed_out:
                    raise Exception(
                        f"The portal already has an application with odooId {self.id}, but its welfare list "
                        f"is too long to check within {PORTAL_SEARCH_BUTTON_SECONDS} seconds whether it is "
                        f"this welfare application. Ask the portal team to check odooId {self.id}.")
                raise Exception(
                    f"The portal already has an application with odooId {self.id}, but it is not this "
                    f"welfare application: this record was never sent before and the portal's welfare list "
                    f"does not have it. Another record used the same id; ask the portal team to check "
                    f"odooId {self.id}.")
            already_on_portal = True
            _logger.info("Welfare application %s already exists on portal; linking it (%s)",
                         self.display_name, portal_application.get('id') or self.portal_application_id)
        portal_application_id = portal_application.get('id') or self.portal_application_id

        # Update disbursement record with portal information
        update_vals = {
            'portal_donee_id': donee_data.get('id') if donee_data else existing_donee.get('id'),
            'is_synced': True,
            'last_sync_date': fields.Datetime.now(),
            'portal_application_id': portal_application_id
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
    
    def _update_sync_status_success(self, result):
        """Update successful sync status"""
        self.write({
            'portal_sync_status': 'synced',
            'portal_last_sync_message': f"Success: {result['message']} at {fields.Datetime.now()}"
        })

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
        
        self._message_log(body=message_body)

    def _show_notification(self, title, message, type='info', sticky=False):
        """Show notification to user"""
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': message,
                'type': type,
                'sticky': sticky,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},

            }
        }
    
    def _get_sadqa_api_headers(self):
        """Get API authentication headers"""
        return {
            'x-odoo-auth-key': f'{self.env.company.odoo_auth_key}',
            'Content-Type': 'application/json'
        }

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        locked = self.filtered(lambda r: r.state not in ('draft', 'reject'))
        if locked:
            raise UserError(_('Only Draft or Rejected welfare applications can be deleted (%s).')
                            % ', '.join(locked.mapped('name')))

    # ------------------------------------------------------------------
    # Workflow checks
    # ------------------------------------------------------------------
    def _check_welfare_state(self, allowed, action):
        labels = dict(state_selection)
        for rec in self:
            if rec.state not in allowed:
                raise UserError(_('"%(action)s" is not possible for %(name)s in status "%(state)s".') % {
                    'action': action, 'name': rec.name, 'state': labels.get(rec.state, rec.state)})

    def _check_welfare_group(self, xmlid, action):
        user = self.env.user
        if self.env.su or user._is_system() or user.has_group(xmlid):
            return
        group = self.env.ref(xmlid, raise_if_not_found=False)
        raise AccessError(_('Only "%(group)s" can do "%(action)s".') % {
            'group': group.name if group else xmlid, 'action': action})

    def _check_step_group(self, action):
        """The group in charge of the current status."""
        for rec in self:
            if rec.state in STEP_GROUPS:
                rec._check_welfare_group(STEP_GROUPS[rec.state], action)

    def action_send_for_inquiry(self):
        """Send for Inquiry - No automatic routing"""
        if not self:
            raise UserError("Please select at least one record.")
        
        invalid = self.filtered(lambda r: r.state != 'completed')
        if invalid:
            raise UserError("Some selected records are not completed and cannot be processed.")
        self._check_welfare_group(WF % 'group_bn_welfare_user', _('Send for Inquiry'))
        
        # Your existing portal sync code...
        success_msgs = []
        error_msgs = []
        
        for rec in self:
            if not rec.name:
                error_msgs.append(f"[{rec.display_name}] Donee name is required.")
                continue
            if not rec.cnic_no and not rec.donee_id.mobile:
                error_msgs.append(f"[{rec.display_name}] CNIC or WhatsApp/Mobile is required.")
                continue
            # before any portal call: an empty product goes out as false, and the donee would be created already
            no_product = rec._lines_without_product()
            if no_product:
                error_msgs.append(f"[{rec.display_name}] Select a Product in Disbursement Items: {', '.join(no_product)}.")
                continue
            # the inquiry officer sees the Marriage Date on the portal
            no_marriage_date = rec._lines_without_marriage_date()
            if no_marriage_date:
                error_msgs.append(f"[{rec.display_name}] Enter the Marriage Date in Disbursement Items: "
                                  f"{', '.join(no_marriage_date)}.")
                continue
            try:
                rec.write({
                    'portal_sync_status': 'syncing',
                    'portal_last_sync_message': f"Sync started at {fields.Datetime.now()}",
                })
                existing_donee = rec._check_donee_exists_in_portal()
                result = rec._handle_new_application(existing_donee)
                rec._update_sync_status_success(result)
                rec._create_sync_chatter_message(result)
                # Move on only once the portal has the application, so a failed send
                # stays in Completed and can simply be sent again (no Revert needed)
                rec.state = 'send_for_inquiry'
                success_msgs.append(f"[{rec.display_name}] {result['message']}")
            except Exception as e:
                error_message = f"[{rec.display_name}] Portal sync failed: {str(e)}"
                rec.write({
                    'portal_sync_status': 'error',
                    'portal_last_sync_message': error_message,
                    'is_synced': False
                })
                rec._message_log(body=f"❌ {error_message}")
                error_msgs.append(error_message)
        
        # Show results
        summary = ""
        if success_msgs:
            summary += "<b>Success:</b><br/>" + "<br/>".join(success_msgs) + "<br/>"
        if error_msgs:
            summary += "<b>Errors:</b><br/>" + "<br/>".join(error_msgs)
        if not summary:
            summary = "No records processed."
        
        return self._show_notification('Send for Inquiry Results', summary, 'info')
    def _welfare_inquiry_endpoint(self, operation):
        """The portal path of ``operation`` relative to the Welfare URL, which usually already ends with /rpc
        (https://<portal>/rpc + /odoo/changeInquiryOfficer, not /rpc/rpc/...)"""
        base = self.clean_url(self.env.company.welfare_url or '').rstrip('/')
        path = WELFARE_OFFICER_ROUTES[operation]
        for prefix in ('/rpc/odoo', '/rpc'):
            if base.endswith(prefix) and path.startswith(prefix + '/'):
                return path[len(prefix):]
        return path

    def _welfare_officer_call(self, operation, officer):
        """changeInquiryOfficer / reopenInquiry for ``officer`` (by Badge ID); the application is identified by its
        portal ID, Welfare and Sadqa e Jariya Odoo IDs overlap"""
        self.ensure_one()
        if not self.portal_application_id:
            raise UserError(_("%s has no Portal Application ID yet, send it for inquiry first.") % self.name)
        data = {'json': {'applicationId': self.portal_application_id, 'employeeId': officer.barcode.strip()}}
        try:
            return self._make_sadqa_api_call(self._welfare_inquiry_endpoint(operation), 'POST', data) or {}
        except Exception as e:
            # oRPC error kept by _make_sadqa_api_call: ... | Portal response: {"json": {"code": ..., "message": ...}}
            detail = str(e)
            try:
                error = json.loads(detail.split('Portal response: ', 1)[1])['json']
                detail = f"{error.get('code', '')} {error.get('message', '')}".strip()
            except (IndexError, ValueError, KeyError, TypeError, AttributeError):
                pass
            raise UserError(_("Portal %(operation)s: %(error)s", operation=operation, error=detail)) from e

    def _officer_wizard_check(self, mode):
        """Change Inquiry Officer / Reopen Inquiry is allowed for every selected application"""
        action = _('Reopen Inquiry') if mode == 'reopen' else _('Change Inquiry Officer')
        if not self:
            raise UserError(_("Please select at least one record."))
        self._check_welfare_group(WF % 'group_bn_welfare_user', action)
        self._check_welfare_state(WELFARE_REOPEN_STATES if mode == 'reopen' else WELFARE_CHANGE_OFFICER_STATES, action)
        return action

    def action_open_officer_wizard(self):
        """Change Inquiry Officer / Reopen Inquiry for the selected applications (form or list): pick the officer first"""
        mode = self.env.context.get('officer_wizard_mode', 'reopen')
        action = self._officer_wizard_check(mode)
        return {
            'type': 'ir.actions.act_window',
            'name': action,
            'res_model': 'welfare.officer.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_welfare_ids': [Command.set(self.ids)], 'default_mode': mode,
                        'default_employee_id': self.employee_id.id if mode == 'reopen' and len(self) == 1 else False},
        }

    @staticmethod
    def _check_inquiry_officer(officer):
        if not officer.active:
            raise UserError(_("Inquiry Officer %s is archived. Reactivate the employee first.") % officer.name)
        if not (officer.barcode or '').strip():
            raise UserError(_("Inquiry Officer %s has no Badge ID, the portal identifies the officer by it.") % officer.name)

    def _apply_officer_change(self, mode, officer, apply, done_message):
        """Run ``apply`` on each application, each with its own portal call. In bulk one failure must not roll back
        the others: the portal already took them. Returns the notification of the result."""
        action = self._officer_wizard_check(mode)
        self._check_inquiry_officer(officer)
        if len(self) == 1:
            apply(self)  # errors raise as they are
            return self._show_notification(action, done_message, 'success')
        errors = []
        for rec in self:
            try:
                with self.env.cr.savepoint():
                    apply(rec)
            except UserError as e:
                errors.append(f"{rec.name}: {e}")
        if len(errors) == len(self):
            # nothing changed on the portal, so nothing to keep
            raise UserError(_("%(action)s failed for every selected application:\n%(errors)s",
                              action=action, errors='\n'.join(errors)))
        done = len(self) - len(errors)
        if errors:
            return self._show_notification(action, _("%(done)s of %(total)s applications moved to %(officer)s. Not changed: %(errors)s",
                                                     done=done, total=len(self), officer=officer.name,
                                                     errors=' | '.join(errors)), 'warning', sticky=True)
        return self._show_notification(action, _("%(done)s applications moved to %(officer)s.",
                                                 done=done, officer=officer.name), 'success')

    def _change_inquiry_officer(self, officer):
        self.ensure_one()
        previous = self.employee_id
        self._welfare_officer_call('changeInquiryOfficer', officer)
        self.employee_id = officer
        self._message_log(body=_("👤 Inquiry officer changed on the portal: %s → %s") % (previous.name or '-', officer.name))

    def action_change_inquiry_officer(self, officer):
        """changeInquiryOfficer: the open inquiry (same report) of each application goes to ``officer``"""
        return self._apply_officer_change('change', officer, lambda rec: rec._change_inquiry_officer(officer),
                                          _('%s can now complete the inquiry.') % officer.name)

    def _reopen_inquiry(self, officer):
        self.ensure_one()
        self._welfare_officer_call('reopenInquiry', officer)
        # decided again on the new report: the previous remarks stay in the chatter
        previous = [(_('Committee Remarks'), self.committee_remarks), (_('HOD Remarks'), self.hod_remarks)]
        previous = [(label, value) for label, value in previous if value]
        if previous:
            self._message_log(body=Markup('%s<ul>%s</ul>') % (
                _('Remarks on the previous inquiry (cleared for the new one):'),
                Markup().join(Markup('<li>%s: %s</li>') % (label, value) for label, value in previous)))
        self.write({'state': 'send_for_inquiry', 'employee_id': officer.id,
                    'committee_remarks': False, 'hod_remarks': False})
        self._message_log(body=_("🔁 Inquiry reopened on the portal for %s.") % officer.name)

    def action_reopen_inquiry(self, officer):
        """reopenInquiry: a new inquiry report for ``officer``, each welfare goes back to Send for Inquiry
        (Check Portal Status / the scheduled action import it again once completed)"""
        return self._apply_officer_change('reopen', officer, lambda rec: rec._reopen_inquiry(officer),
                                          _('Inquiry reopened, %s can complete a new report.') % officer.name)

    def action_move_to_hod(self):
        """HOD Approval - Check required fields and documents"""
        self._check_welfare_state(('committee_approval',), _('Move to HOD'))
        self._check_step_group(_('Move to HOD'))
        for record in self:
            # Check for required documents
            missing_fields = []

            if not record.document_image_ids.filtered(lambda i: i.document_type == 'application_form'):
                missing_fields.append("Application Form")
            if not record.document_image_ids.filtered(lambda i: i.document_type == 'frc'):
                missing_fields.append("FRC")
            if not record.document_image_ids.filtered(lambda i: i.document_type == 'electricity_bill'):
                missing_fields.append("Electricity Bill")
            if not record.document_image_ids.filtered(lambda i: i.document_type == 'gas_bill'):
                missing_fields.append("Gas Bill")
            if not record.document_image_ids.filtered(lambda i: i.document_type == 'family_cnic'):
                missing_fields.append("Family CNIC")

            if missing_fields:
                raise ValidationError(_(
                    "Please upload the following documents before HOD approval:\n- %s"
                ) % ("\n- ".join(missing_fields)))

            # Check committee remarks
            if not record.committee_remarks:
                raise ValidationError('Please enter Committee Remarks before moving to HOD approval!')
            
            # Check welfare lines exist
            if not record.welfare_line_ids:
                raise ValidationError('Please add at least one Welfare Line before HOD approval!')

            # Move to HOD approval state
            record.state = 'hod_approve'
            record._add_hod_lines()

            # Add chatter message
            record._message_log(body=_("Application moved to HOD Approval by %s") % record.env.user.name)

    def _add_hod_lines(self):
        """Add an HOD line for every HOD product that has none yet (manual lines of the same product are separate)."""
        hod_products = self.env['product.product'].search([('product_tmpl_id.is_hod', '=', True)])
        cash_category = self.env.ref('bn_welfare.disbursement_category_Cash', raise_if_not_found=False)
        for record in self:
            new_products = hod_products - record.welfare_line_ids.filtered('is_hod').product_id
            if not new_products:
                continue
            self.env['welfare.line'].create([{
                'welfare_id': record.id,
                'product_id': product.id,
                'is_hod': True,
                'disbursement_category_id': cash_category.id if cash_category else False,
                'collection_point': 'branch',
                # The field default is frozen at server start; POS only picks lines due this month
                'collection_date': fields.Date.context_today(record),
            } for product in new_products])

    def action_move_to_member(self):
        """HOD decision: approved directly when within the HOD limit, else
        on to Final Approval."""
        self._check_welfare_state(('hod_approve',), _('Move to Member'))
        self._check_step_group(_('Move to Member'))
        for record in self:
            if not record.hod_remarks:
                raise ValidationError('Please enter HOD Remarks!')
            record.state = 'approve' if record._check_amount_within_hod_limit() else 'mem_approve'
        approved = self.filtered(lambda r: r.state == 'approve')
        if approved:
            # HOD lines may all have been disbursed from POS already
            approved._auto_disburse_if_all_lines_delivered()
        # the certificate is printed on every Move to Member (also when it goes on to Final Approval,
        # for its HOD lines); nothing approved yet (no HOD line): no certificate
        printable = self.filtered(lambda r: r._has_approved_lines())
        return printable._print_approval_certificate() if printable else True

    def _has_approved_lines(self):
        """Something on the Approval Certificate: every line once approved, the HOD lines while
        it waits for Final Approval."""
        self.ensure_one()
        lines = self.welfare_line_ids.filtered(lambda l: l.state != 'cancel')
        if self.state == 'mem_approve':
            lines = lines.filtered('is_hod')
        return bool(lines)

    def action_print_approval_certificate(self):
        """Print the Approval Certificate again, as it was given: after the Final Approval without the
        HOD lines already paid at the POS."""
        self.ensure_one()
        if self.state not in APPROVAL_CERTIFICATE_STATES or not self._has_approved_lines():
            raise UserError(_("This welfare has no approved line yet: there is no Approval Certificate to print."))
        return self._print_approval_certificate(skip_paid_hod=self.state != 'mem_approve' and bool(self.member_remarks))

    def action_print_payment_vouchers(self):
        """Payment Voucher of every line of the application (cancelled ones left out), three to an A4 page"""
        self.ensure_one()
        lines = self.welfare_line_ids.filtered(lambda l: l.state != 'cancel')
        if not lines:
            raise UserError(_("%s has no disbursement line to print a payment voucher for.") % self.name)
        return lines.action_print_payment_voucher()

    def _print_approval_certificate(self, skip_paid_hod=False):
        # options travel in the report's data (the web client drops the action context when downloading a PDF)
        data = {'skip_paid_hod': True} if skip_paid_hod else None
        return self.env.ref('bn_welfare.action_report_welfare_approval_certificate').report_action(self, data=data)

    @api.model
    def _has_urdu_text(self, text):
        """Urdu (Arabic script) in ``text``: reports print it right to left with the Urdu font"""
        return any('\u0600' <= char <= '\u06ff' for char in text or '')

    def _approval_certificate_values(self, skip_paid_hod=False):
        """Welfare Approval Certificate: Cash lines are the Cash Disbursement, the other (In Kind) lines the Ration.
        Moved on to Final Approval (over the HOD limit): only the HOD lines are approved yet; approved: all lines,
        less (Final Approve, ``skip_paid_hod``) the HOD lines already paid at the POS."""
        self.ensure_one()
        lines = self.welfare_line_ids.filtered(lambda l: l.state != 'cancel')
        if self.state == 'mem_approve':
            lines = lines.filtered('is_hod')
        elif skip_paid_hod:
            lines = lines.filtered(lambda l: not (l.is_hod and l.state in ('disbursed', 'collected')))
        cash = lines.filtered('is_cash_category')
        ration = lines - cash
        recurring = self.order_type == 'recurring'
        durations = dict(lines._fields['recurring_duration'].selection)
        ration_qty = sum(ration.mapped('quantity'))
        partner = self.donee_id
        return {
            'date': fields.Date.context_today(self),
            'phone': partner.mobile or partner.phone or '',
            'address': ', '.join(filter(None, [partner.street, partner.street2, partner.area.name, partner.city])),
            'assistance': ' + '.join(label for label, found in ((_('Cash Disbursement'), cash), (_('Ration'), ration)) if found) or '-',
            'has_cash': bool(cash),
            'cash_amount': sum(cash.mapped('total_amount')),
            'has_ration': bool(ration),
            'ration_qty': '%g %s' % (ration_qty, _('Ration Pack') if ration_qty == 1 else _('Ration Packs')),
            'ration_names': ', '.join(dict.fromkeys(ration.mapped('product_id.name'))),
            'recurring': recurring,
            'duration': ', '.join(dict.fromkeys(durations.get(d, d) for d in lines.mapped('recurring_duration') if d)) if recurring else '',
        }

    def action_approve(self):
        """Final approval logic"""
        self._check_welfare_state(('mem_approve',), _('Approve'))
        self._check_step_group(_('Approve'))
        for record in self:
            if not record.member_remarks:
                raise ValidationError('Please enter Member Remarks!')
            record.state = 'approve'

        # HOD lines may all have been disbursed from POS during Final Approval already
        self._auto_disburse_if_all_lines_delivered()

        # HOD lines already paid at the POS during Final Approval are left off the certificate
        return self._print_approval_certificate(skip_paid_hod=True)


    def action_reject(self):
        self._check_welfare_state(tuple(STEP_GROUPS), _('Reject and Close'))
        self._check_step_group(_('Reject and Close'))
        for rec in self:
            if not rec.rejection_remarks:
                raise ValidationError('Please enter Rejection Remarks before rejection.')
        self.write({'state': 'reject'})

    def action_create_recurring_order(self):
        self.ensure_one()
        self._check_welfare_state(('approve',), _('Create Recurring Orders'))
        self._check_welfare_group(WF % 'group_bn_welfare_user', _('Create Recurring Orders'))
        if self.welfare_recurring_line_ids:
            raise UserError(_('The recurring orders of %s were already created.') % self.name)
        for line in self.welfare_line_ids:
            if self.order_type != 'recurring':
                raise ValidationError('This request does not belong to recurring order.')
            
            if line.recurring_duration:
                month = 0
                num_months = int(line.recurring_duration.split('_')[0])
                
                # Get available advance donation lines if advance donation is linked to welfare line
                            
                for i in range(num_months):
                    recurring_line_vals = {
                        'welfare_id': line.welfare_id.id,
                        'collection_date': line.collection_date + relativedelta(months=month),
                        'product_id': line.product_id.id,
                        'currency_id': line.currency_id.id,
                        'analytic_account_id': line.analytic_account_id.id,
                        'disbursement_category_id': line.disbursement_category_id.id,
                        'disbursement_application_type_id': line.disbursement_application_type_id.id,
                        'quantity': line.quantity,
                        'collection_point': line.collection_point,
                        'payment_type': line.payment_type,
                        'assigned_officer_id': line.assigned_officer_id.id,
                        'amount': line.total_amount,
                    }
                    
                    self.env['welfare.recurring.line'].create(recurring_line_vals)
                    month += 1

        self.state = 'recurring'

    
    def action_committee_approval(self):
        self._check_welfare_state(('inquiry',), _('Move to Committee Approval'))
        self._check_step_group(_('Move to Committee Approval'))
        self.write({'state': 'committee_approval'})

    def action_complete(self):
        self._check_welfare_state(('draft',), _('Mark as Completed'))
        self._check_welfare_group(WF % 'group_bn_welfare_user', _('Mark as Completed'))
        for rec in self:
            if not rec.welfare_line_ids:
                raise ValidationError(_('You must add Welfare Line before completing.'))
            # every line is paid out (bill or POS) through its product: not found
            # missing only when the bill is made, after all the approvals
            no_product = rec._lines_without_product()
            if no_product:
                raise ValidationError(_('Select a Product in Disbursement Items: %s.') % ', '.join(no_product))
            no_marriage_date = rec._lines_without_marriage_date()
            if no_marriage_date:
                raise ValidationError(_('Enter the Marriage Date in Disbursement Items: %s.')
                                      % ', '.join(no_marriage_date))
        self.write({'state': 'completed'})

    def action_disburse(self):
        self._check_welfare_state(('approve', 'recurring'), _('Disburse'))
        self._check_step_group(_('Disburse'))
        self.write({'state': 'disbursed'})
    
    def action_view_previous_disbursement(self):
        """Open the form view of the most recent previous disbursement"""
        self.ensure_one()
        if not self.previous_disbursement_id:
            raise UserError(_('No previous application found for this donee.'))
        return {
            'type': 'ir.actions.act_window',
            'view_mode': 'form',
            'res_model': 'welfare',
            'res_id': self.previous_disbursement_id.id,
            'target': 'current',
        }
        
    def action_reverse_state(self):
        self._check_step_group(_('Revert'))
        for rec in self:
            if rec.state in WELFARE_NO_REVERT_STATES or rec.state not in WELFARE_FLOW:
                continue
            rec._revert_to(WELFARE_FLOW[WELFARE_FLOW.index(rec.state) - 1])

    def _revert_to(self, state):
        """One status back; whoever moved the application into the reverted status is notified"""
        self.ensure_one()
        labels = dict(state_selection)
        reverted = self.state
        approvers = dict(self.state_approvers or {})
        approver = self.env['res.users'].sudo().browse(approvers.pop(reverted, None) or []).exists()
        self.with_context(welfare_revert=True).write({'state': state, 'state_approvers': approvers})
        # nobody to tell: unknown (moved before this was recorded), the system (scheduled action) or the reverter
        if approver and (approver == self.env.user or approver._is_superuser() or approver.share or not approver.active):
            approver = approver.browse()
        body = _("↩️ Reverted from %(from_state)s to %(to_state)s by %(user)s.",
                 from_state=labels.get(reverted, reverted), to_state=labels.get(state, state), user=self.env.user.name)
        if approver:
            body += ' ' + _("%(approver)s, you moved it to %(from_state)s: please check.",
                            approver=approver.name, from_state=labels.get(reverted, reverted))
        self.message_post(body=body, partner_ids=approver.partner_id.ids, subtype_xmlid='mail.mt_note')

    # Add this method to your welfare model

    def action_open_full_edit_wizard(self):
        """Open the full-width wizard for editing all fields"""
        self.ensure_one()
        
        # Only allow in committee_approval and hod_approve states
        if self.state not in ['committee_approval', 'hod_approve']:
            raise ValidationError(_('This option is only available in Committee Approval and HOD Approval states.'))
        
        return {
            'name': _('Edit All Fields - Full View'),
            'type': 'ir.actions.act_window',
            'res_model': 'welfare.fields.wizard',
            'view_mode': 'form',
            'target': 'new',
            'res_id': False,
            'context': {
                'default_welfare_id': self.id,
                'active_id': self.id,
                'active_model': 'welfare',
            }
        }
        

    def _check_amount_within_hod_limit(self):
        """Check if request amount is within HOD limit"""
        self.ensure_one()

        hod_group = self.env.ref('bn_welfare.group_welfare_hod', raise_if_not_found=False)
        if not hod_group:
            return True

        limit = self.env['welfare.approval.limit'].search([
            ('group_id', '=', hod_group.id),
            ('active', '=', True)
        ], limit=1)

        if not limit:
            return True

        for line in self.welfare_line_ids:
            # Check amount limit
            if line.total_amount > limit.max_amount_limit:
                return False

            # Check product limit only if allowed products are set
            if limit.allowed_product_ids and line.product_id not in limit.allowed_product_ids:

                return False

        return True


    def action_return_to_pos(self):
        """
        Return all collected Assigned Officer (Marfat) lines for this welfare
        This method is called from the welfare form view button
        """
        self.ensure_one()
        
        # Find all eligible lines
        eligible_lines = self.welfare_line_ids.filtered(
            lambda l: l.payment_type == 'assigned_officer' and l.state == 'pending'
        )
        
        if not eligible_lines:
            raise ValidationError(_(
                "No eligible lines found to return.\n\n"
                "Requirements:\n"
                "• Payment Type: Assigned Officer (Marfat)\n"
                "• Current State: Pending"
            ))
        
        # Process returns
        success_count = 0
        total_amount = 0
        errors = []
        
        for line in eligible_lines:
            try:
                line.action_return_to_pos()
                success_count += 1
                total_amount += line.total_amount
            except Exception as e:
                errors.append(f"{line.product_id.name}: {str(e)}")
        
        # Show results
        if errors:
            error_message = "\n".join(errors)
            raise ValidationError(_(
                "Partial return completed.\n\n"
                "Successfully returned: %s line(s) totaling %s\n\n"
                "Errors:\n%s"
            ) % (success_count, total_amount, error_message))
        
        # Show success notification
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Return Successful'),
                'message': _('Successfully returned %s line(s) totaling %s') % (success_count, total_amount),
                'type': 'success',
                'sticky': False,
            }
        }
    
    
    def action_print_info(self):
        self.ensure_one()
        if not self.donee_id:
            raise UserError(_("No Donee is set on this Welfare record."))
        if not self.donee_id.exists():
            raise UserError(_("The linked Donee (partner) record does not exist or has been deleted."))
        
        # Use sudo to bypass potential access restrictions on the partner (e.g., inactive record)
        partner = self.donee_id.sudo()
        
        # Pass the welfare record ID in `data` (the action context is dropped for PDF downloads)
        # so the report can show welfare‑specific data
        return self.env.ref(
            'bn_profile_management.action_profile_management_report'
        ).report_action(partner, data={'welfare_id': self.id, 'partner_ids': partner.ids})