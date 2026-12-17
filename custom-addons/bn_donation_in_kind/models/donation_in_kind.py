from odoo import models, fields, api, _
from odoo.exceptions import AccessError, ValidationError, UserError
from odoo.tools.sql import column_exists, create_column

from markupsafe import Markup
import logging
from odoo.addons.bn_profile_management.models.partner_tag_domain import tag_domain

POS_GROUP = 'bn_donation_in_kind.donation_in_kind_pos_action_group'
MANAGER_GROUP = 'bn_donation_in_kind.donation_in_kind_manager_group'

_logger = logging.getLogger(__name__)

status_selection = [
    ('draft', 'Draft'),
    ('delivered', 'Delivered'),
    ('validate', 'Validate'),
    ('box_open', 'Open Box'),
    ('valuation_committee', 'Valuation Committee'),
    ('approval', 'Approval'),
    ('box_validate', 'Box Validate'),
    ('cancel', 'Cancelled')
]

type_selection = [
    ('default', 'Default'),
    ('yes', 'Yes'),
    ('no', 'No'),
]


class DonationInKind(models.Model):
    _name = 'donation.in.kind'
    _description = "Donation In Kind"
    _inherit = ['step.activity.mixin', "mail.thread", "mail.activity.mixin", 'pos.link.mixin']

    
    def default_set_value(self, name):
        if name == 'location_id':
            return self._din_location().id
        if name == 'picking_type_id':
            # the Donation In Kind operation type of the default location's warehouse
            return self._din_picking_type(self._din_location()).id
        if name == 'journal_id':
            return self.env['donation.in.kind.config'].sudo().search([], limit=1).journal_id.id
        return False

    @api.model
    def _din_location(self, warehouse=None):
        """Where a warehouse receives in-kind donations: its location marked Is
        Donation In Kind Location, else its stock. No warehouse given: the
        user's (of their Branch / Site)."""
        if not warehouse:
            try:
                warehouse = self.env['stock.warehouse']._warehouse_for()
            except UserError:  # no warehouse at all: nothing to propose
                return self.env['stock.location']
        return (self.env['stock.location']._program_location('is_donation_in_kind_location', warehouse)
                or warehouse.lot_stock_id)

    donor_id = fields.Many2one('res.partner', string="Donor", domain=tag_domain('donor'), tracking=True)
    # the name the donation is registered in at the POS (Donor button): printed on the receipt instead of the donor's
    favor = fields.Char('Register Name', tracking=True)
    # until Validate the header follows the lines: their first product and their
    # total quantity (kept for the list, the filters and the Shariah sync); from
    # Validate it is what came in and is kept
    product_id = fields.Many2one('product.product', string="Product", tracking=True, domain=[('is_donation_in_kind', '=', True)],
                                 compute='_compute_header_from_lines', store=True, readonly=False, precompute=True)
    # always the product's own unit: it is not chosen on the screen
    product_uom_id = fields.Many2one('uom.uom', string='Unit of Measure', related='product_id.uom_id', store=True)
    picking_type_id = fields.Many2one('stock.picking.type', string='Operations Types', default=lambda self: self.default_set_value('picking_type_id'),
                                      domain=[('program_type', '=', 'donation_in_kind')])
    location_id = fields.Many2one(
        'stock.location', string='Location', default=lambda self: self.default_set_value('location_id'),
        domain="[('id', 'in', allowed_location_ids)]",
        help="Where the goods are received: a location marked Is Donation In Kind Location (else the "
             "stock) of your Branches / Sites' warehouses.")
    allowed_location_ids = fields.Many2many('stock.location', compute='_compute_allowed_location_ids',
                                            string='Location Choices')

    # a field dependency: a new form gets its choices (a compute without one is left out of the form)
    @api.depends('location_id')
    @api.depends_context('uid')
    def _compute_allowed_location_ids(self):
        # per warehouse of the user's Branches / Sites: its Donation In Kind
        # locations, else its stock
        # (read as the user: the Branch / Site location rule keeps their own)
        Location = self.env['stock.location']
        flagged = Location._role_locations('is_donation_in_kind_location')
        stocks = self.env['stock.warehouse'].search([]).lot_stock_id
        locations = flagged | stocks.filtered(lambda stock: stock.warehouse_id not in flagged.warehouse_id)
        for record in self:
            record.allowed_location_ids = locations | record.location_id

    def write(self, vals):
        res = super().write(vals)
        if vals.get('location_id'):
            # lines not yet received follow the donation's location
            self.donation_in_kind_line_ids.filtered(
                lambda line: line.location_id.id != vals['location_id']
                and line.donation_in_kind_id.state == 'draft').write({'location_id': vals['location_id']})
        return res

    @api.onchange('location_id')
    def _onchange_location_id_lines(self):
        # the lines are received where the donation is
        for line in self.donation_in_kind_line_ids:
            line.location_id = self.location_id
    previous_location_id = fields.Many2one('stock.location', string='Previous Location', readonly=True, copy=False)
    # "Not Delivered": the truck came back with it. Shown on the Draft record
    # until it is sent again (the chatter keeps every return)
    not_delivered = fields.Boolean('Returned', readonly=True, copy=False,
                                   help='Sent on a truck, but not delivered: it came back.')
    not_delivered_location_id = fields.Many2one('stock.location', string='Not Delivered To', readonly=True, copy=False)
    not_delivered_truk_number = fields.Char('Returned Truck', readonly=True, copy=False)
    not_delivered_date = fields.Datetime('Returned On', readonly=True, copy=False)
    journal_id = fields.Many2one('account.journal', string='Journal', default=lambda self: self.default_set_value('journal_id'))
    account_move_id = fields.Many2one('account.move', string='Account Move')
    picking_id = fields.Many2one('stock.picking', string='Stock Picking')
    reversal_picking_id = fields.Many2one('stock.picking', string='Reversal Picking', domain="[('picking_type_id', '=', picking_type_id)]")
    box_return_picking_id = fields.Many2one('stock.picking', string='Box Return', readonly=True, copy=False,
                                            help='The box product sent back out once the box is itemised.')
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)

    name = fields.Char('Name', default="New")

    state = fields.Selection(selection=status_selection, string='Status', default='draft', tracking=True)
    check_bool = fields.Selection(selection=type_selection, string='Check Bool', default='default')

    quantity = fields.Float('Quantity', compute='_compute_header_from_lines', store=True, readonly=False, precompute=True)
    products_summary = fields.Char('Products', compute='_compute_products_summary')
    # the reference a POS gave the form saved while offline: sent again, it finds this record
    pos_offline_ref = fields.Char('POS Offline Reference', index='btree_not_null', copy=False, readonly=True)
    truk_number = fields.Char('Truck Number')
    warehouse_name = fields.Char(string='Warehouse', compute='_compute_warehouse_name')
    is_sync = fields.Boolean('Is Sync', default=False)

    remarks = fields.Text('Remarks')

    # like a POS order's Customer Note: the Remarks typed on the lines at the
    # POS form, together; it can be changed afterwards (from the list too)
    customer_note = fields.Char(
        string='Customer Note',
        compute='_compute_customer_note',
        store=True,
        readonly=False,
    )

    @api.depends('donation_in_kind_line_ids.remarks')
    def _compute_customer_note(self):
        for record in self:
            notes = (line.remarks.strip() for line in record.donation_in_kind_line_ids if line.remarks)
            record.customer_note = ', '.join(note for note in notes if note) or False

    def _auto_init(self):
        # Fill the new column from the line Remarks in SQL, so the upgrade
        # doesn't recompute it for every existing record through the ORM
        if not column_exists(self.env.cr, 'donation_in_kind', 'customer_note'):
            create_column(self.env.cr, 'donation_in_kind', 'customer_note', 'varchar')
            self.env.cr.execute("""
                UPDATE donation_in_kind d
                   SET customer_note = l.note
                  FROM (
                        SELECT donation_in_kind_id, string_agg(btrim(remarks), ', ' ORDER BY id) AS note
                          FROM donation_in_kind_line
                         WHERE btrim(remarks) != ''
                      GROUP BY donation_in_kind_id
                       ) l
                 WHERE d.id = l.donation_in_kind_id
            """)
        return super()._auto_init()

    # ---------- DONATION NOTIFICATION ----------
    def _build_din_receipt_message(self):
        items = self._receipt_items('\n')
        return self.env['donor.notifier']._receipt_message(
            self, 'donation', donor=self.donor_id[:1].name, reference=', '.join(self.mapped('name')),
            items=items, details='Items:\n%s' % items if items else '')

    def _receipt_items(self, separator):
        """2 Kg x Rice, 1 Units x Blanket ..."""
        Notifier = self.env['donor.notifier']
        return separator.join('%s %s x %s' % (
            Notifier._fmt_qty(line.quantity), line.product_uom_id.name or line.product_id.uom_id.name or '',
            line.product_id.display_name) for line in self.donation_in_kind_line_ids)

    def _send_din_notification(self):
        """Donation receipt to the donor when Donation In Kind records are created
        from POS: WhatsApp first, SMS fallback (donor.notifier). A POS order creates
        one record per order line, so self holds all of them and the donor gets a
        single message and one combined receipt for the whole order."""
        donor = self.donor_id[:1]
        message = self._build_din_receipt_message()
        return self.env['donor.notifier']._send(
            self, donor,
            lambda link: message + (f"\n\nReceipt: {link}" if link else ''),
            report_name='bn_donation_in_kind.donation_in_kind_whatsapp_report',
            filename=f"Receipt_{self[:1].name.replace('/', '_')}.pdf")

    @api.depends('location_id')
    def _compute_warehouse_name(self):
        for record in self:
            record.warehouse_name = False
            if record.location_id:
                warehouse = getattr(record.location_id, 'warehouse_id', False)
                if warehouse:
                    record.warehouse_name = warehouse.name
                else:
                    get_wh = getattr(record.location_id, 'get_warehouse_id', None)
                    if callable(get_wh):
                        warehouse_obj = get_wh()
                        if warehouse_obj:
                            record.warehouse_name = warehouse_obj.name

    # the Branch of the POS shop it was made at; made in the back office: the creator's branch
    analytical_account_id = fields.Many2one('account.analytic.account', string='Branch',
                                            compute='_compute_branch', store=True, readonly=True)

    @api.depends('pos_analytic_account_id', 'create_uid')
    def _compute_branch(self):
        for rec in self:
            rec.analytical_account_id = rec.pos_analytic_account_id or rec.create_uid.employee_id.analytic_account_id

    donation_in_kind_line_ids = fields.One2many('donation.in.kind.line', 'donation_in_kind_id', string="Donation In Kind Lines")
    valuation_committee_line_ids = fields.One2many('valuation.committee.line', 'donation_in_kind_id', string="Product Valuation Committee Lines")


    @api.depends('donation_in_kind_line_ids.product_id', 'donation_in_kind_line_ids.quantity')
    def _compute_header_from_lines(self):
        for record in self:
            lines = record.donation_in_kind_line_ids.filtered('product_id')
            if record.state not in (False, 'draft', 'delivered') or not lines:
                # validated: the goods came in as they were; without lines: as entered
                record.product_id = record.product_id
                record.quantity = record.quantity
                continue
            record.product_id = lines[0].product_id
            record.quantity = sum(lines.mapped('quantity'))

    @api.depends('donation_in_kind_line_ids.product_id', 'donation_in_kind_line_ids.quantity')
    def _compute_products_summary(self):
        for record in self:
            lines = record.donation_in_kind_line_ids.filtered('product_id')
            record.products_summary = ', '.join(
                '%s x %s' % (line.product_id.display_name, ('%g' % line.quantity)) for line in lines
            ) or record.product_id.display_name or False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('donation_in_kind') or ('New')
        return super().create(vals_list)

    @api.constrains('donor_id', 'product_id', 'quantity')
    def compute_quantity(self):
        for record in self:
            if record.quantity == 0.0:
                raise ValidationError('Quantity cannot be zero.')
            if not record.quantity:
                raise ValidationError('Quantity is missing or invalid.')

    def _check_din_state(self, allowed, action):
        labels = dict(status_selection)
        for rec in self:
            if rec.state not in allowed:
                raise UserError(_('"%(action)s" is not possible for %(name)s in status "%(state)s".') % {
                    'action': action, 'name': rec.name, 'state': labels.get(rec.state, rec.state)})

    @api.model
    def _din_picking_type(self, location):
        return self.env['stock.warehouse']._get_program_type('donation_in_kind', location or None)

    def _incoming_products(self):
        """[(product, unit, quantity)] that come in at Validate: the lines, one
        per product (a record without lines: its header product)."""
        self.ensure_one()
        lines = self.donation_in_kind_line_ids.filtered('product_id')
        if not lines:
            if not self.product_id or not self.quantity:
                raise ValidationError(_('Add the products given on %s first.') % self.name)
            return [(self.product_id, self.product_uom_id or self.product_id.uom_id, self.quantity)]
        totals = {}
        for line in lines:
            if line.quantity <= 0:
                raise ValidationError(_('The quantity of %s must be more than zero.') % line.product_id.display_name)
            totals[line.product_id] = totals.get(line.product_id, 0.0) + line.quantity
        return [(product, product.uom_id, qty) for product, qty in totals.items()]

    def action_validate(self):
        self._check_din_state(('delivered',), _('Validate'))
        for record in self:
            # the goods arrived where the truck took them: that warehouse's type
            if record.location_id and record.picking_type_id.warehouse_id != record.location_id.warehouse_id:
                record.picking_type_id = record._din_picking_type(record.location_id)
            if not record.picking_type_id:
                raise ValidationError('Please Select Stock Picking Type')
            if record.picking_type_id.default_location_src_id:
                vendor_location_id = record.picking_type_id.default_location_src_id.id
            elif record.donor_id.property_stock_supplier:
                vendor_location_id = record.donor_id.property_stock_supplier.id
            else:
                vendor_location_id = False
            if not vendor_location_id:
                raise ValidationError('Please Select Vendor Location')
            
            move_ids = []
            stock_picking = self.env['stock.picking'].sudo().search([('id', '=', record.picking_id.id), ('picking_type_id', '=', record.picking_type_id.id)])
            
            if not stock_picking:
                for product, uom, qty in record._incoming_products():
                    move_ids.append((0, 0, {
                        'product_id': product.id,
                        'description_picking': product.name,
                        'name': product.name,
                        'product_uom_qty': qty,
                        'product_uom': uom.id,
                        'location_dest_id': record.location_id.id,
                        'location_id': vendor_location_id,
                    }))
                move_vals = {
                    'partner_id': record.donor_id.id,
                    'picking_type_id': record.picking_type_id.id,
                    'location_dest_id': record.location_id.id,
                    'location_id': vendor_location_id,
                    'scheduled_date': fields.Datetime.today(),
                    'origin': record.name,
                    'source_record_ref': '%s,%s' % (record._name, record.id),
                    'move_ids_without_package': move_ids,
                }
                picking_id = self.env['stock.picking'].sudo().create(move_vals)
                if picking_id:
                    record.write({
                        'picking_id': picking_id.id,
                    })
                    picking_id.button_validate()
            
            record.state = 'validate'
    def action_cancel(self):
        # "Not Delivered": the truck never brought it
        # the button is the group's: also refused over RPC
        if not self.env.su and not any(self.env.user.has_group(group) for group in ('bn_donation_in_kind.donation_in_kind_manager_group',)):
            raise AccessError(_('You are not allowed to do this action.'))
        self._check_din_state(('delivered',), _('Not Delivered'))
        for record in self:
            sent_to, truck = record.location_id, record.truk_number
            # one write: the lines follow the location back (they follow it in Draft)
            record.write({
                'state': 'draft',
                'truk_number': False,
                'location_id': record.previous_location_id.id,
                'previous_location_id': False,
                'not_delivered': True,
                'not_delivered_location_id': sent_to.id,
                'not_delivered_truk_number': truck,
                'not_delivered_date': fields.Datetime.now(),
            })
            record.message_post(body=_(
                'Not delivered: truck %(truck)s did not deliver it to %(sent_to)s. Returned to %(back)s.') % {
                'truck': truck or '-', 'sent_to': sent_to.display_name or '-',
                'back': record.location_id.display_name or '-'})

    def action_box_open(self):
        self._check_din_state(('validate',), _('Open Box'))
        if not self.env.user.has_group('bn_donation_in_kind.donation_in_kind_open_box_group'):
            raise AccessError(_('Only the Open Box group can open a donation box.'))
        for record in self:
            record.state = 'box_open'

    @api.constrains('donation_in_kind_line_ids', 'donation_in_kind_line_ids.quantity')
    def constrains_donation_in_kind_line_ids(self):
        for record in self:
            for move_lines in record.donation_in_kind_line_ids:
                if move_lines.quantity == 0.0:
                    raise ValidationError('Quantity cannot be zero.')
                elif not move_lines.quantity:
                    raise ValidationError('Quantity is missing or invalid.')

    def action_check(self):
        self._check_din_state(('box_open',), _('Check Item'))
        for record in self:
            if not record.donation_in_kind_line_ids:
                raise ValidationError("No product stock move lines to process.")
            for move_lines in record.donation_in_kind_line_ids:
                if move_lines.quantity == 0.0:
                    raise ValidationError('Quantity cannot be zero.')
                elif not move_lines.quantity:
                    raise ValidationError('Quantity is missing or invalid.')
                if move_lines.avg_price == 0.0:
                    move_lines.check_price_bool = True
                elif not move_lines.avg_price:
                    move_lines.check_price_bool = True
                else:
                    move_lines.check_price_bool = False
            for lines in record.donation_in_kind_line_ids:
                if lines.avg_price == 0.0:
                    record.check_bool = 'yes'
                    break
                elif not lines.avg_price:
                    record.check_bool = 'yes'
                    break
                else:
                    record.check_bool = 'no'

    def _get_html_link_product_stock_move(self, title=None):
        self.ensure_one()
        
        return Markup("<a href=# data-oe-model='%s' data-oe-id='%s'>%s <i class='fa fa-check'></i></a>") % (
            self._name, self.id, title or self.display_name)

    def message_post_to_product_stock_move(self, users):
        for record in self.with_company(self.company_id):
            subject = f"Approval ({users.name})"
            body = _("This status of the 'Warehouses Stock' has changed to 'Approval' %s.", record._get_html_link_product_stock_move())
            mail_message = self.env['mail.message'].sudo().search([('author_id', '=', users.partner_id.id)], limit=1)
        
            if mail_message:
                parent_id = mail_message.id
            else:
                parent_id = False
        
            record.message_post(
                body=body,
                subject=subject,
                message_type='notification',
                email_from=self.env.user.partner_id.email,
                author_id=self.env.user.partner_id.id,
                parent_id=parent_id,
                subtype_xmlid='mail.mt_comment',
                subtype_id=self.env.ref('mail.mt_comment').id,
                partner_ids=users.partner_id.mapped('id')
            )

    def message_notify_to_product_stock_move(self, users):
        for record in self.with_company(self.company_id):
            subject = f"Approval ({users.name})"
            body = _("This status of the 'Warehouses Stock' has changed to 'Approval' %s.", record._get_html_link_product_stock_move())
            
            record.message_notify(
                body=body,
                subject=subject,
                author_id=self.env.user.partner_id.id,
                email_from=self.env.user.partner_id.email,
                model=self._name,
                res_id=record.id,
                subtype_xmlid='mail.mt_comment',
                subtype_id=self.env.ref('mail.mt_comment').id,
                email_layout_xmlid='mail.mail_notification_layout',
                partner_ids=users.partner_id.mapped('id')
            )

    def action_valuation_committee(self):
        self._check_din_state(('box_open',), _('Valuation Committee'))
        for record in self:
            if not record.donation_in_kind_line_ids:
                raise ValidationError("No product stock move lines to process.")
            
            approval = self.env['res.groups'].sudo().search([('id', '=', self.env.ref('bn_donation_in_kind.donation_in_kind_valuation_committee_group').id)])
            
            if approval:
                for lines in approval.users:
                    self.message_post_to_product_stock_move(lines)
                    self.message_notify_to_product_stock_move(lines)
            
            for donation_in_kind_lines in record.donation_in_kind_line_ids.filtered(lambda rec: rec.check_price_bool == True):
                product_valuation_lines = self.env['valuation.committee.line'].sudo().search([('donation_in_kind_id', '=', donation_in_kind_lines.donation_in_kind_id.id), ('product_id', '=', donation_in_kind_lines.product_id.id), ('location_id', '=', donation_in_kind_lines.location_id.id)])
            
                if product_valuation_lines:
                    for lines in product_valuation_lines:
                        lines.write({
                            'product_id': donation_in_kind_lines.product_id.id,
                            'location_id': donation_in_kind_lines.location_id.id,
                            'quantity': donation_in_kind_lines.quantity,
                            'avg_price': donation_in_kind_lines.avg_price,
                            'check_price_bool': True,
                            'company_id': self.env.company.id,
                            'donation_in_kind_id': record.id,
                            'donation_in_kind_line_id': donation_in_kind_lines.id,
                        })
                else:
                    self.env['valuation.committee.line'].sudo().create({
                        'product_id': donation_in_kind_lines.product_id.id,
                        'location_id': donation_in_kind_lines.location_id.id,
                        'quantity': donation_in_kind_lines.quantity,
                        'avg_price': donation_in_kind_lines.avg_price,
                        'check_price_bool': True,
                        'company_id': self.env.company.id,
                        'donation_in_kind_id': record.id,
                        'donation_in_kind_line_id': donation_in_kind_lines.id,
                    })
            
            record.state = 'valuation_committee'

    def action_approval(self):
        self._check_din_state(('valuation_committee',), _('Approval'))
        if not self.env.user.has_group('bn_donation_in_kind.donation_in_kind_valuation_committee_group'):
            raise AccessError(_('Only the Valuation Committee can approve the valuation.'))
        for record in self:
            if not record.donation_in_kind_line_ids:
                raise ValidationError("No product stock move lines to process.")
            if not record.valuation_committee_line_ids:
                raise ValidationError("No product valuation lines to process.")
            
            for lines in record.valuation_committee_line_ids:
                if lines.avg_price == 0.0:
                    raise ValidationError("The average price cannot be 0. Please check the valuation lines.")
                    break
                elif not lines.avg_price:
                    raise ValidationError("The average price is missing. Please ensure all valuation have a price.")
                    break
            for valuation_lines in record.valuation_committee_line_ids:
                # the committee sets the price, it need not manage products
                valuation_lines.product_id.sudo().write({
                    'lst_price': valuation_lines.avg_price
                })
                
                stock_move = self.env['donation.in.kind.line'].sudo().search([('id', '=', valuation_lines.donation_in_kind_line_id.id), ('donation_in_kind_id', '=', valuation_lines.donation_in_kind_id.id), ('product_id', '=', valuation_lines.product_id.id), ('location_id', '=', valuation_lines.location_id.id)])
                
                for stock_move_lines in stock_move:
                    stock_move_lines.write({
                        'avg_price': valuation_lines.avg_price
                    })
            
            record.state = 'approval'

    def _settle_box_stock(self, vendor_location_id):
        self.ensure_one()
        net = {}
        for line in self.donation_in_kind_line_ids:
            # Convert quantity to the product's base UoM to correctly calculate net stock
            qty = line.product_uom_id._compute_quantity(line.quantity, line.product_id.uom_id) if line.product_uom_id else line.quantity
            net[line.product_id] = net.get(line.product_id, 0.0) + qty
        if self.picking_id.state == 'done':
            for move in self.picking_id.move_ids.filtered(lambda m: m.state == 'done'):
                net[move.product_id] = net.get(move.product_id, 0.0) - move.quantity
        incoming = [(product, qty) for product, qty in net.items() if qty > 0]
        outgoing = [(product, -qty) for product, qty in net.items() if qty < 0]
        if incoming:
            self.reversal_picking_id = self._create_din_picking(
                self.picking_type_id, vendor_location_id, self.location_id.id, incoming)
        if outgoing:
            self.box_return_picking_id = self._create_din_picking(
                self.picking_type_id.return_picking_type_id or self.picking_type_id,
                self.location_id.id, vendor_location_id, outgoing)

    def _create_din_picking(self, picking_type, location_id, location_dest_id, products):
        self.ensure_one()
        picking = self.env['stock.picking'].sudo().create({
            'partner_id': self.donor_id.id,
            'picking_type_id': picking_type.id,
            'location_id': location_id,
            'location_dest_id': location_dest_id,
            'scheduled_date': fields.Datetime.now(),
            'origin': self.name,
            'source_record_ref': '%s,%s' % (self._name, self.id),
            'move_ids_without_package': [(0, 0, {
                'product_id': product.id,
                'name': product.name,
                'description_picking': product.name,
                'product_uom_qty': qty,
                'product_uom': product.uom_id.id,
                'location_id': location_id,
                'location_dest_id': location_dest_id,
            }) for product, qty in products],
        })
        picking.action_confirm()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking.button_validate()
        return picking

    def action_box_validate(self):
        if not self.env.user.has_group('bn_donation_in_kind.donation_in_kind_box_validate_group'):
            raise AccessError(_('Only the Box Validate group can validate a donation box.'))
        for record in self:
            # priced items skip the valuation committee
            if not (record.state == 'approval' or (record.state == 'box_open' and record.check_bool == 'no')):
                record._check_din_state(('approval',), _('Box Validate'))
            if not record.donation_in_kind_line_ids:
                raise ValidationError("No product stock move lines to process.")
            if not record.journal_id:
                raise ValidationError('Please Select Journal')
            if not record.picking_type_id:
                raise ValidationError('Please Select Stock Picking Type')
            if record.picking_type_id.default_location_src_id:
                vendor_location_id = record.picking_type_id.default_location_src_id.id
            elif record.donor_id.property_stock_supplier:
                vendor_location_id = record.donor_id.property_stock_supplier.id
            else:
                vendor_location_id = False
            if not vendor_location_id:
                raise ValidationError('Please Select Vendor Location')
            
            # The box itself came into stock at Validate; now that it is
            # opened, stock is corrected to its itemised contents: only the
            # difference moves (nothing at all when the contents are the box).
            if not record.reversal_picking_id and not record.box_return_picking_id:
                record._settle_box_stock(vendor_location_id)

            if not record.journal_id:
                raise ValidationError('Please Select Journal')
            
            # value of the box: each item at its own price, on the stock account
            # of the item's own category (not the box product's)
            amount = 0.0
            stock_debits = {}
            income_credits = {}
            for line in record.donation_in_kind_line_ids:
                qty = line.product_uom_id._compute_quantity(line.quantity, line.product_id.uom_id) if line.product_uom_id else line.quantity
                value = self.env.company.currency_id.round(qty * line.avg_price)
                if not value:
                    continue
                categ = line.product_id.categ_id
                if categ.property_valuation == 'real_time':
                    # the receipt already debited the stock account (against Stock
                    # Input): this entry clears Stock Input, it doesn't add stock again
                    stock_account = categ.property_stock_account_input_categ_id
                else:
                    stock_account = (categ.property_stock_valuation_account_id
                                     or record.product_id.categ_id.property_stock_valuation_account_id)
                if not stock_account:
                    raise ValidationError(_('Set a Stock Valuation Account on the category of %s.') % line.product_id.display_name)
                stock_debits[stock_account] = stock_debits.get(stock_account, 0.0) + value
                # the income of each item: its own (else its category's, else the box product's)
                income_account = (line.product_id.property_account_income_id
                                  or line.product_id.categ_id.property_account_income_categ_id
                                  or record.product_id.property_account_income_id
                                  or record.product_id.categ_id.property_account_income_categ_id)
                if not income_account:
                    raise ValidationError(_('Set an Income Account on %s or its category.') % line.product_id.display_name)
                income_credits[income_account] = income_credits.get(income_account, 0.0) + value
                amount += value
            if not amount:
                raise ValidationError(_('The items of %s have no value.') % record.name)
            box_lines = [
                {
                    'account_id': stock_account.id,
                    'partner_id': record.donor_id.id,
                    'name': f'Donation In Kind {record.name}',
                    'debit': value,
                    'credit': 0.0,
                }
                for stock_account, value in stock_debits.items()
            ] + [
                {
                    'account_id': income_account.id,
                    'partner_id': record.donor_id.id,
                    'name': f'Donation In Kind {record.name}',
                    'debit': 0.0,
                    'credit': value,
                }
                for income_account, value in income_credits.items()
            ]
            box_lines_tuples = [(0, 0, line) for line in box_lines]
            vals = {
                'ref': record.name,
                'partner_id': record.donor_id.id,
                'date': fields.Date.today(),
                'journal_id': record.journal_id.id,
                'line_ids': box_lines_tuples,
            }
            
            account_move = self.env['account.move'].with_context(default_source_record_ref='%s,%s' % (record._name, record.id)).sudo().create(vals)
            
            if account_move:
                account_move.action_post()
                record.write({
                    'account_move_id': account_move.id
                })

            record.state = 'box_validate'
            record._send_receipt_notification()

    def _send_receipt_notification(self):
        """Donation receipt to the donor once the items are received:
        WhatsApp first, SMS fallback (donor.notifier). A failed message
        never stops the validation."""
        self.ensure_one()
        try:
            items = self._receipt_items(', ')
            message = self.env['donor.notifier']._receipt_message(
                self, 'donation', donor=self.donor_id.name, reference=self.name, items=items,
                details='Items: %s' % (items or '-'))
            return self.env['donor.notifier']._send(
                self, self.donor_id,
                lambda link: message + (f"\n\nReceipt: {link}" if link else ''),
                report_name='bn_donation_in_kind.donation_in_kind_whatsapp_report',
                filename=f"Receipt_{self.name.replace('/', '_')}.pdf")
        except Exception as e:  # noqa: BLE001
            _logger.error('DIN %s: receipt message failed: %s', self.name, e)
            return {'status': 'error', 'message': str(e)}

    def action_operations_type_receipts(self):
        for record in self:
            return {
                'name': _('Receipts'),
                'view_mode': 'form',
                'res_model': 'stock.picking',
                'type': 'ir.actions.act_window',
                'res_id': record.picking_id.id,
            }

    def action_reversal_operations_type_receipts(self):
        for record in self:
            return {
                'name': _('Receipts'),
                'view_mode': 'form',
                'res_model': 'stock.picking',
                'type': 'ir.actions.act_window',
                'res_id': record.reversal_picking_id.id,
            }

    def action_box_return_picking(self):
        self.ensure_one()
        return {
            'name': _('Box Return'),
            'view_mode': 'form',
            'res_model': 'stock.picking',
            'type': 'ir.actions.act_window',
            'res_id': self.box_return_picking_id.id,
        }

    def action_journal_entries(self):
        for record in self:
            return {
                'name': _('Journal Entries'),
                'view_mode': 'form',
                'res_model': 'account.move',
                'type': 'ir.actions.act_window',
                'res_id': record.account_move_id.id,
            }

    def action_open_transfer_wizard(self):
        # only Draft ones go on a truck: not those already delivered or validated further
        records = self.filtered(lambda rec: rec.state == 'draft')
        if not records:
            raise ValidationError(_('Please select at least one Draft record: delivered or validated ones cannot be transferred.'))
        default_location = self.env['stock.location'].search([
            ('usage', '=', 'internal'),
            ('name', '=', 'Donation in Kind'),
            ('location_id.name', '=', 'Highway Hub Logistics'),
            ('location_id.location_id.name', '=', 'Karachi'),
            ('location_id.location_id.location_id.name', '=', 'SDC'),
        ], limit=1)
        return {
            'name': _('Donation In Kind Transfer'),
            'type': 'ir.actions.act_window',
            'res_model': 'donation.in.kind.transfer.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'active_ids': records.ids,
                'default_location_id': default_location.id or records[0].location_id.id,
                'default_truk_number': records[0].truk_number or False,
            },
        }

    def set_remarks(self):
        remarks = []

        for line in self.donation_in_kind_line_ids:
            if line.remarks:
                remarks.append(line.remarks)
        
        self.remarks = "-".join(remarks)

    def _check_din_pos_access(self):
        """Donations in kind are recorded at the counter by the Donation In Kind
        POS Action group (its managers may do it too)."""
        if not self.env.su and not (self.env.user.has_group(POS_GROUP) or self.env.user.has_group(MANAGER_GROUP)):
            raise AccessError(_('You are not allowed to record donations in kind at the Point of Sale.'))

    @api.model
    def create_din_record(self, data):
        """POS Action Donation In Kind: the form filled at the counter (donor,
        Register Name and its product lines) is saved as one Draft record
        received at this counter's location. ``data``: {donor_id, favor,
        lines: [{product_id, quantity, remarks}]} (``order_lines`` is read too).
        Saved while offline, the POS sends it later with ``offline_ref`` (sent
        again, it returns the same record), its ``pos_session_id`` and, for a
        donor also created offline, ``offline_partner`` ({ref, vals})."""
        self._check_din_pos_access()
        data = data or {}
        offline_ref = data.get('offline_ref') or False
        if offline_ref:
            done = self.sudo().search([('pos_offline_ref', '=', offline_ref)], limit=1)
            if done:
                return {"status": "success", "origin": done.name, "id": done.id, "ids": done.ids,
                        "notification": {'status': 'success'}, "already": True}
        # records made here carry the POS session / POS they come from
        self = self.with_context(pos_link_create=True)
        if data.get('pos_session_id'):
            self = self.with_context(pos_session_id=data['pos_session_id'])
        if data.get('offline_partner'):
            # a donor created on the POS while offline: the contact its orders made, else created now
            data['donor_id'] = self.env['pos.order']._bn_offline_partner(data['offline_partner'])
            if not data['donor_id']:
                return {"status": "error", "body": _("The donor %s could not be created: check the donor's details.")
                        % ((data['offline_partner'].get('vals') or {}).get('name') or '')}
        lines = [line for line in (data.get('lines') or data.get('order_lines') or [])
                 if isinstance(line, dict) and line.get('product_id')]
        if not data.get('donor_id'):
            return {"status": "error", "body": _("Select the donor first.")}
        if not lines:
            return {"status": "error", "body": _("Add at least one product.")}
        product_ids = list({line['product_id'] for line in lines})
        products = self.env['product.product'].browse(product_ids).exists()
        wrong = products.filtered(lambda p: not p.is_donation_in_kind)
        if len(products) != len(product_ids) or wrong:
            return {"status": "error", "body": _("%s is not a Donation In Kind product.")
                    % (', '.join(wrong.mapped('display_name')) or _('A product'))}
        for line in lines:
            try:
                quantity = float(line.get('quantity') or 0)
            except (TypeError, ValueError):
                quantity = 0
            if quantity <= 0:
                return {"status": "error", "body": _("The quantity of %s must be more than zero.")
                        % products.browse(line['product_id']).display_name}
            line['quantity'] = quantity

        # the goods are received at this counter: its warehouse's Donation In Kind location (else stock)
        session = self._current_pos_session()
        warehouse = session.config_id.warehouse_id
        if not warehouse:
            return {
                "status": "error",
                "body": _("This POS has no warehouse. Ask your administrator to set the POS warehouse."),
            }
        location = self._din_location(warehouse)

        favor = (data.get('favor') or '').strip() or False
        din = self.create({
            'donor_id': data['donor_id'],
            'favor': favor,
            'pos_offline_ref': offline_ref,
            'location_id': location.id,
            'picking_type_id': self._din_picking_type(location).id,
            'donation_in_kind_line_ids': [(0, 0, {
                'product_id': line['product_id'],
                'quantity': line['quantity'],
                'avg_price': products.browse(line['product_id']).standard_price,
                'location_id': location.id,
                'remarks': (line.get('remarks') or '').strip(),
            }) for line in lines],
        })
        din.set_remarks()

        try:
            notification = din._send_din_notification()
        except Exception as e:  # noqa: BLE001 - the record is created; the message can be resent
            _logger.exception('DIN %s: notification step failed', din.name)
            notification = {'status': 'error', 'message': str(e)}

        return {
            "status": "success",
            "origin": din.name,
            "id": din.id,
            "ids": din.ids,
            "notification": notification,
        }


class DonationInKindTransferWizard(models.TransientModel):
    _name = 'donation.in.kind.transfer.wizard'
    _description = 'Donation In Kind Transfer Wizard'

    # helper alias field named `user` so view domain can reference it safely
    user = fields.Many2one('res.users', string='User', default=lambda self: self.env.user, readonly=True)

    user_id = fields.Many2one('res.users', string='User (alias)', default=lambda self: self.env.user, readonly=True)

    # expose user's allowed locations as a related field so the client can evaluate domains safely
    user_allowed_location_ids = fields.Many2many(
        'stock.location',
        related='user.scope_location_ids',
        string='User Allowed Locations',
        readonly=True,
    )

    truk_number = fields.Char(string='Truck Number', required=True)
    location_id = fields.Many2one(
        'stock.location',
        string='Location',
        required=True,
        # Guard against undefined `user`/`user_id` on the client side when evaluating the domain
        # use the related m2m directly; client typically receives it as an id list
        # guard with `or []` so evaluation won't fail if the field is absent
        domain="[('id', 'in', user_allowed_location_ids or [])]",
    )

    def action_confirm_transfer(self):
        records = self.env['donation.in.kind'].browse(self.env.context.get('active_ids', []))
        if not records:
            raise UserError(_('No donation records selected for transfer.'))
        # checked again here: the wizard may be confirmed for records that moved on meanwhile
        records = records.filtered(lambda rec: rec.state == 'draft')
        if not records:
            raise UserError(_('Only Draft records can be transferred: the selected ones are already delivered or validated.'))

        for record in records:
            record.write({
                'previous_location_id': record.location_id.id,
                'truk_number': self.truk_number,
                'location_id': self.location_id.id,
                'state': 'delivered',
                # sent again: no longer a returned one
                'not_delivered': False,
                'not_delivered_location_id': False,
                'not_delivered_truk_number': False,
                'not_delivered_date': False,
            })
            record.donation_in_kind_line_ids.write({'location_id': self.location_id.id})

        report_action = self.env.ref(
            'bn_donation_in_kind.action_report_donation_in_kind_transfer'
        ).report_action(records)
        report_action['close_on_report_download'] = True
        return report_action