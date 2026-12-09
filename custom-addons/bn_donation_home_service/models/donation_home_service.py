from odoo import models, fields, api, _
from odoo.exceptions import AccessError, UserError, ValidationError

import re
from odoo.addons.bn_profile_management.models.partner_tag_domain import tag_domain


status_selection = [       
    ('draft', 'Draft'),
    ('gate_out', 'Gate Out'),
    ('gate_in', 'Gate In'),
    ('paid', 'Paid'),
    ('cancel', 'Cancelled')
]


class DonationHomeService(models.Model):
    _name = 'donation.home.service'
    # the application is filled in these states; its form is read-only after
    # them, except the fields each later step fills (bn_master_setup)
    _bn_edit_states = ('draft',)
    _inherit = ["mail.thread", "mail.activity.mixin", 'pos.link.mixin']
    _description = "Donation Home Service"


    donor_id = fields.Many2one('res.partner', string="Donor", domain=tag_domain('donor'))
    currency_id = fields.Many2one('res.currency', 'Currency', default=lambda self: self.env.company.currency_id)
    picking_id = fields.Many2one('stock.picking', string="Stock Picking")
    second_picking_id = fields.Many2one('stock.picking', string='Second Stock Picking')
    country_code_id = fields.Many2one(related='donor_id.country_code_id', string="Country Code", store=True)

    name = fields.Char('Name', default="New")
    mobile = fields.Char(related='donor_id.mobile', string="Mobile No.", size=10)

    address = fields.Text('Address')
    remarks = fields.Text('Remarks')

    state = fields.Selection(selection=status_selection, string="Status", default="draft")

    amount = fields.Monetary('Amount', currency_field='currency_id')
    total_amount = fields.Monetary('Total Amount', currency_field='currency_id')
    service_charges = fields.Monetary('Service Charges', currency_field='currency_id')

    tag_number = fields.Char('Tag Number')
    pos_offline_ref = fields.Char('POS Offline Reference', index=True, copy=False, readonly=True,
                                  help="Reference of an order created at the POS while offline (on its provisional receipt).")

    donation_home_service_line_ids = fields.One2many('donation.home.service.line', 'donation_home_service_id', string="Donation Home Service Lines")


    def set_remarks(self):
        remarks = []
        for line in self.donation_home_service_line_ids:
            if line.remarks:
                remarks.append(line.remarks)
        
        self.remarks = "-".join(remarks)

    @api.constrains('mobile')
    def _check_mobile_number(self):
        for rec in self:
            if rec.mobile:
                if not re.fullmatch(r"\d{10}", rec.mobile):
                    raise ValidationError(
                        "Mobile number must contain exactly 10 digits."
                    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name') or vals.get('name') == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('donation_home_service') or ('New')
        return super().create(vals_list)
    
    def calculate_amount(self):
        self.amount = sum(line.amount * line.quantity for line in self.donation_home_service_line_ids)

    def calculate_service_charges(self):
        self.total_amount = self.amount + self.service_charges

    def action_cancel(self):
        # the button is the group's: also refused over RPC
        if not self.env.su and not any(self.env.user.has_group(group) for group in ('bn_donation_home_service.donation_home_service_manager_group', 'bn_donation_home_service.donation_home_service_cancel_group')):
            raise AccessError(_('You are not allowed to do this action.'))

        def _create_return_for_picking(picking):
            ReturnWizard = self.env['stock.return.picking']

            wizard = ReturnWizard.with_context(
                active_id=picking.id,
                active_ids=[picking.id],
            ).create({'picking_id': picking.id})

            # Encode quantities (THIS SATISFIES VALIDATION)
            for line in wizard.product_return_moves:
                line.quantity = line.move_id.product_uom_qty

            # _create_returns() returns (action, picking_id) - picking_id is a single int, not a list
            action_result = wizard._create_returns()
            # Get the return picking ID from the action result
            if isinstance(action_result, tuple):
                return_picking_id = action_result[0]
            else:
                # In some versions, it might return an action dict
                return_picking_id = action_result.get('res_id')
            
            return_picking = self.env['stock.picking'].browse(return_picking_id)
            
            return_picking.action_confirm()
            
            # Only assign if there are moves to assign
            if return_picking.move_ids:
                try:
                    return_picking.action_assign()
                except Exception:
                    pass  # Continue even if assignment fails
            
            # Set quantities on move lines for validation
            for move in return_picking.move_ids:
                move.quantity = move.product_uom_qty

            return_picking.button_validate()

        self._check_dhs_state(('draft', 'gate_out', 'gate_in'), _('Cancel'))
        for record in self:
            for picking in [record.picking_id, record.second_picking_id]:
                if picking:
                    if picking.state == 'done':
                        _create_return_for_picking(picking)
                    elif picking.state not in ['cancel', 'done']:
                        picking.action_cancel()

        self.state = 'cancel'

    def _check_dhs_state(self, allowed, action):
        labels = dict(status_selection)
        for rec in self:
            if rec.state not in allowed:
                raise UserError(_('"%(action)s" is not possible for %(name)s in status "%(state)s".') % {
                    'action': action, 'name': rec.name, 'state': labels.get(rec.state, rec.state)})

    def action_gate_out(self):
        """Confirm donation and create stock picking if stockable product lines exist."""
        StockPicking = self.env['stock.picking']
        StockMove = self.env['stock.move']
        GateOutLocation = self.env.ref('bn_donation_home_service.gate_out_location')

        self._check_dhs_state(('draft',), _('Gate Out'))
        for record in self:

            # tag number is mandatory
            if not record.tag_number:
                raise ValidationError("Tag Number is required before proceeding.")

            # Skip if picking already exists
            if record.picking_id:
                continue


            # Only NON-service product lines
            stockable_lines = record.donation_home_service_line_ids.filtered(
                lambda l: l.product_id.detailed_type not in ['service', 'consu'] and l.product_id.type == 'product'
            )

            # If NO stockable products → do NOT create picking
            if not stockable_lines:
                record.state = 'gate_out'   # or 'paid' if you prefer
                continue

            # the DHS Gate Out operation type of the service's branch (POS where it
            # was booked) warehouse holding the items (a branch may run several;
            # else the user's): from its stock
            # (or the service's chosen Source Location and its warehouse's type)
            PickingType, StockLocation, _destination = record._bn_route(
                [(line.product_id, line.quantity) for line in stockable_lines])

            # -----------------------------------------
            # Create Picking
            # -----------------------------------------
            picking = StockPicking.create({
                'partner_id': record.donor_id.id,
                'picking_type_id': PickingType.id,
                'origin': record.name,
                'source_record_ref': '%s,%s' % (record._name, record.id),
                'dhs_id': record.id,
                'state': 'draft',
            })

            # -----------------------------------------
            # Create Moves for Stockable Products Only
            # -----------------------------------------
            moves_vals = [{
                'name': f'Gate Out against {record.name}',
                'product_id': line.product_id.id,
                'product_uom': line.product_id.uom_id.id,
                'product_uom_qty': line.quantity,
                'location_id': StockLocation.id,
                'location_dest_id': GateOutLocation.id,
                'picking_id': picking.id,
                'state': 'draft',
            } for line in stockable_lines]

            StockMove.create(moves_vals)

            # -----------------------------------------
            # Confirm & Validate Picking
            # -----------------------------------------
            picking.action_confirm()
            picking.action_assign()

            for move in picking.move_ids:
                move.quantity = move.product_uom_qty

            picking.button_validate()

            # -----------------------------------------
            # Link Picking
            # -----------------------------------------
            record.picking_id = picking.id

            if not picking.dhs_id:
                picking.dhs_id = record.id

            record.state = 'gate_out'
    
    def action_gate_in(self):
        """Confirm donation and create stock picking if stockable product lines exist."""
        StockPicking = self.env['stock.picking']
        StockMove = self.env['stock.move']
        StockLocation = self.env.ref('bn_donation_home_service.gate_out_location')
        GateOutLocation = self.env.ref('bn_donation_home_service.gate_in_location')

        self._check_dhs_state(('gate_out',), _('Gate In'))
        for record in self:
            # back into the warehouse the items left at Gate Out
            PickingType = self.env['stock.warehouse']._get_program_type(
                'dhs_gate_in', location=record.picking_id.location_id or None,
                branch=record.pos_analytic_account_id)

            # Skip if picking already exists
            if record.second_picking_id:
                record.state = 'gate_in'
                continue

            # Only NON-service product lines
            stockable_lines = record.donation_home_service_line_ids.filtered(
                lambda l: l.product_id.detailed_type not in ['service', 'consu'] and l.product_id.type == 'product'
            )

            # If NO stockable products → do NOT create picking
            if not stockable_lines:
                record.state = 'gate_in'
                continue

            # -----------------------------------------
            # Create Picking
            # -----------------------------------------
            picking = StockPicking.create({
                'partner_id': record.donor_id.id,
                'picking_type_id': PickingType.id,
                'origin': record.name,
                'source_record_ref': '%s,%s' % (record._name, record.id),
                'dhs_id': record.id,
                'state': 'draft',
            })

            # -----------------------------------------
            # Create Moves for Stockable Products Only
            # -----------------------------------------
            moves_vals = [{
                'name': f'Gate Out against {record.name}',
                'product_id': line.product_id.id,
                'product_uom': line.product_id.uom_id.id,
                'product_uom_qty': line.quantity,
                'location_id': StockLocation.id,
                'location_dest_id': GateOutLocation.id,
                'picking_id': picking.id,
                'state': 'draft',
            } for line in stockable_lines]

            StockMove.create(moves_vals)

            # -----------------------------------------
            # Confirm & Validate Picking
            # -----------------------------------------
            picking.action_confirm()
            picking.action_assign()

            for move in picking.move_ids:
                move.quantity = move.product_uom_qty

            picking.button_validate()

            # -----------------------------------------
            # Link Picking
            # -----------------------------------------
            record.second_picking_id = picking.id

            if not picking.dhs_id:
                picking.dhs_id = record.id

            record.state = 'gate_in'
    
    def action_show_picking(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Gate Out',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': self.picking_id.id,
            'target': 'current',
        }
    
    def action_show_second_picking(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Gate Out',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': self.second_picking_id.id,
            'target': 'current',
        }

    @api.model
    def create_dhs_record(self, data):
        """POS Action Donation Home Service > Create an order. Saved while
        offline, the POS sends it later with ``offline_ref`` (sent again, it
        returns the record the first one made, with ``already``), its
        ``pos_session_id`` and, for a donor also created offline,
        ``offline_partner`` ({ref, vals})."""
        self._bn_pos_check_access()
        offline_ref = data.get('offline_ref') or False
        if offline_ref:
            done = self.sudo().search([('pos_offline_ref', '=', offline_ref)], limit=1)
            if done:
                return {"status": "success", "id": done.id, "name": done.name, "already": True}
        if data.get('offline_partner'):
            # a donor created on the POS while offline: the contact its orders made, else created now
            data['donor_id'] = self.env['pos.order']._bn_offline_partner(data['offline_partner'])
            if not data['donor_id']:
                return {"status": "error", "body": _("The donor %s could not be created: check the donor's details.")
                        % ((data['offline_partner'].get('vals') or {}).get('name') or '')}
        # records made here carry the POS session / POS they come from
        self = self.with_context(pos_link_create=True)
        # -------------------------
        # 1. Prepare Line Items
        # -------------------------
        product_lines = []
        for line in data['order_lines']:
            product_lines.append((0, 0, {
                'product_id': line['product_id'],
                'quantity': line['quantity'],
                'amount': line['price'],
                'remarks': line['remarks'] if line.get('remarks') else '',
            }))

        # -------------------------
        # 2. Create DHS Record
        # -------------------------
        vals = {'pos_offline_ref': offline_ref}
        if data.get('pos_session_id'):
            vals['pos_session_id'] = data['pos_session_id']
        dhs = self.env['donation.home.service'].create({
            **vals,
            'donor_id': data['donor_id'],
            'address': data['address'],
            'service_charges': data['service_charges'],
            'donation_home_service_line_ids': product_lines,
        })

        # -------------------------
        # 3. Check if ALL lines are service products
        # -------------------------
        all_service = all(
            line.product_id.detailed_type == 'service'
            for line in dhs.donation_home_service_line_ids
        )

        if all_service:
            dhs.state = 'gate_in'     # ✔ only if 100% service lines

        # -------------------------
        # 4. Calculate prices & taxes for all lines
        # -------------------------
        for line in dhs.donation_home_service_line_ids:
            base_price = line.product_id.lst_price
            taxes = line.product_id.taxes_id

            total_price_incl_tax = base_price
            for tax in taxes:
                if tax.amount_type == 'percent':
                    total_price_incl_tax += base_price * (tax.amount / 100)
                else:
                    total_price_incl_tax += tax.amount

            if not line.amount:
                line.amount = total_price_incl_tax

        # -------------------------
        # 5. Recalculate totals
        # -------------------------
        dhs.calculate_amount()
        dhs.set_remarks()
        dhs.calculate_service_charges()

        return {
            "status": "success",
            "id": dhs.id,
            "name": dhs.name,
        }
    

class DonationHomeServiceLocation(models.Model):
    """Gate Out takes the items from the service's Source Location (a Branch /
    Site may run several warehouses and stock locations); they go to the fixed
    Gate Out location."""
    _name = 'donation.home.service'
    _inherit = ['donation.home.service', 'bn.program.location.mixin']

    _bn_location_program = 'dhs_gate_out'
    _bn_location_destination = False

    def _bn_location_depends(self):
        return ['pos_analytic_account_id', 'donation_home_service_line_ids.product_id',
                'donation_home_service_line_ids.quantity']

    def _bn_location_branch(self):
        return self.pos_analytic_account_id

    def _bn_location_needs(self):
        return [(line.product_id, line.quantity) for line in self.donation_home_service_line_ids
                if line.product_id.type == 'product']
