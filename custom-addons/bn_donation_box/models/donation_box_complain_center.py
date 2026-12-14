# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .workflow import in_transition

box_status_selection = [
    ('missing', 'Missing'),
    ('broken', 'Broken'),
    ('robbery', 'Robbery'),
    ('return', 'Return'),
    ('repaired', 'Repaired'),
]

status_selection = [
    ('draft', 'Draft'),
    ('process', 'Process'),
    ('not_recovered', 'Not Recovered'),
    ('resolved', 'Resolved'),
]

RESOLVE_GROUP = 'bn_donation_box.donation_box_manager_group'

# Complaint kinds a user can raise (``repaired`` is only ever a *result* of a repair).
RAISABLE_BOX_STATUS = ('missing', 'broken', 'robbery', 'return')


class DonationBoxComplain(models.Model):
    _name = 'donation.box.complain.center'
    _description = 'Donation Box Complain Center'
    _inherit = ['step.activity.mixin', "mail.thread", "mail.activity.mixin", "workflow.mixin"]
    _step_field = 'status'
    _guarded_fields = ('status',)

    lot_id = fields.Many2one('stock.lot', string="Lot", tracking=True)
    rider_id = fields.Many2one('hr.employee', string="Rider", tracking=True)
    complain_officer_id = fields.Many2one('hr.employee', string="Complain Officer", tracking=True)
    donation_box_registration_installation_id = fields.Many2one('donation.box.registration.installation', string="Donation Box", tracking=True, index=True)
    return_picking_id = fields.Many2one('stock.picking', string="Return", tracking=True, copy=False)
    scrap_picking_id = fields.Many2one('stock.scrap', string="Scrap", tracking=True, copy=False)
    scrap_return_picking_id = fields.Many2one('stock.picking', string="Scrap Return Picking", tracking=True, copy=False)
    # a box not recovered (missing / robbery) leaves the deployed location for
    # the inventory loss location
    loss_picking_id = fields.Many2one('stock.picking', string="Loss", tracking=True, copy=False, readonly=True)

    employee_category_id = fields.Many2one(
        'hr.employee.category', string="Employee Category",
        default=lambda self: self._default_category_id('bn_donation_box.donation_box_rider_hr_employee_category'))
    complain_officer_category_id = fields.Many2one(
        'hr.employee.category', string="Complain Officer Category",
        default=lambda self: self._default_category_id('bn_donation_box.donation_box_complain_officer_hr_employee_category'))

    name = fields.Char(related='donation_box_registration_installation_id.name', string='Registration / Installation No.', store=True, tracking=True)
    shop_name = fields.Char(related='donation_box_registration_installation_id.shop_name', string='Shop Name', store=True, tracking=True)
    contact_no = fields.Char(related='donation_box_registration_installation_id.contact_no', string='Contact No', store=True, tracking=True)
    location = fields.Char(related='donation_box_registration_installation_id.location', string='Requested Location', store=True, tracking=True)
    contact_person = fields.Char(related='donation_box_registration_installation_id.contact_person', string='Contact Person', store=True, tracking=True)

    status = fields.Selection(selection=status_selection, string='Status', default='draft', tracking=True, copy=False, index=True)
    box_status = fields.Selection(selection=box_status_selection, string="Box Status", tracking=True, index=True)

    installer_id = fields.Many2one(related='donation_box_registration_installation_id.installer_id', string="Installer")
    zone_id = fields.Many2one(related='donation_box_registration_installation_id.zone_id', string="Zone", store=True, tracking=True)
    city_id = fields.Many2one(related='donation_box_registration_installation_id.city_id', string="City", store=True, tracking=True)
    donor_id = fields.Many2one(related='donation_box_registration_installation_id.donor_id', string="Donor", store=True, tracking=True)
    sub_zone_id = fields.Many2one(related='donation_box_registration_installation_id.sub_zone_id', string="Sub Zone", store=True, tracking=True)
    product_id = fields.Many2one(related='donation_box_registration_installation_id.product_id', string="Donation Box Category", store=True, tracking=True)
    donation_box_request_id = fields.Many2one(related='donation_box_registration_installation_id.donation_box_request_id', string="Donation Box Request", store=True)
    installation_category_id = fields.Many2one(related='donation_box_registration_installation_id.installation_category_id', string="Installation Category", store=True, tracking=True)

    installation_date = fields.Date(related='donation_box_registration_installation_id.installation_date', string='Installation Date', store=True, tracking=True)
    date = fields.Date('Date', tracking=True, index=True)

    remarks = fields.Text('Remarks', tracking=True)
    complain_officer_remark = fields.Text('Complain Officer Remark', tracking=True)
    box_recovered = fields.Boolean('Box Recovered', default=False, tracking=True)
    active = fields.Boolean('Active', default=True, tracking=True)

    # ------------------------------------------------------------------
    # Defaults
    # ------------------------------------------------------------------
    @api.model
    def _default_category_id(self, xmlid):
        category = self.env.ref(xmlid, raise_if_not_found=False)
        return category.id if category else False

    # ------------------------------------------------------------------
    # ORM overrides
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('box_status') and vals['box_status'] not in RAISABLE_BOX_STATUS:
                raise ValidationError(_('A complaint cannot be raised with the box status "%s".') % vals['box_status'])
            registration_id = vals.get('donation_box_registration_installation_id')
            # sudo: the registration of a box is found whoever installed it (the
            # complaint itself keeps the record rules of the user)
            Registration = self.env['donation.box.registration.installation'].sudo()
            if not registration_id and vals.get('lot_id'):
                registration_id = Registration._find_by_lot(self.env['stock.lot'].browse(vals['lot_id'])).id
                vals['donation_box_registration_installation_id'] = registration_id
            if registration_id:
                registration = Registration.browse(registration_id)
                if vals.get('lot_id') and registration.lot_id.id != vals['lot_id']:
                    raise ValidationError(_('The Box No. does not match the selected registration.'))
                registration._check_in_service()
                # A resolved "Return" whose box was not taken back yet is still open.
                # sudo: the duplicate check must see complaints of every city.
                open_complaint = self.sudo().search([
                    ('donation_box_registration_installation_id', '=', registration_id),
                    '|', ('status', 'in', ('draft', 'process')),
                    '&', '&', ('status', '=', 'resolved'), ('return_picking_id', '=', False),
                    '|', ('box_status', '=', 'return'),
                    '&', ('box_status', 'in', ('missing', 'robbery')), ('box_recovered', '=', True),
                ], limit=1)
                if open_complaint:
                    raise ValidationError(_(
                        'Box "%(lot)s" already has an open complaint (%(status)s).'
                    ) % {'lot': registration.lot_id.display_name,
                         'status': _('resolved, awaiting Box Return') if open_complaint.status == 'resolved'
                         else open_complaint._selection_label('status', open_complaint.status)})
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and not in_transition():
            frozen = [name for name in ('lot_id', 'box_status', 'donation_box_registration_installation_id',
                                        'rider_id', 'remarks') if name in vals]
            if frozen:
                for rec in self:
                    if rec.status != 'draft':
                        raise UserError(_(
                            'The complaint details cannot be edited once the complaint left the Draft status.'))
            officer_fields = [name for name in ('complain_officer_id', 'complain_officer_remark',
                                                'box_recovered') if name in vals]
            if officer_fields:
                for rec in self:
                    if rec.status not in ('draft', 'process'):
                        raise UserError(_('A closed complaint cannot be edited.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            for rec in self:
                if rec.status != 'draft':
                    raise UserError(_('Only complaints in Draft status can be deleted.'))
        return super().unlink()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _registration(self):
        self.ensure_one()
        registration = self.donation_box_registration_installation_id
        if not registration:
            raise ValidationError(_("No installation record found for this serial."))
        if not self.lot_id:
            raise ValidationError(_("Please select a Serial (Lot) for this complaint."))
        if registration.lot_id != self.lot_id:
            raise ValidationError(_("The serial does not match the installation record."))
        return registration

    def _registration_in_service(self):
        """The registration, refusing a box already taken out of service by
        another complaint or by the Return button of its request line."""
        registration = self._registration()
        registration._check_in_service()
        return registration

    def _close_registration(self, registration):
        registration._take_box_out_of_service()

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_process(self):
        self._check_workflow_state('status', ('draft',), _('Process Complain'))
        for rec in self:
            rec._registration_in_service()
            rec._check_required(['rider_id', 'lot_id', 'box_status', 'remarks'])
            if rec.box_status in ('missing', 'robbery'):
                rec._check_required(['complain_officer_id'])
            rec._workflow_write({'status': 'process'})
        return True

    def action_resolve(self):
        self._require_group(RESOLVE_GROUP)
        self._check_workflow_state('status', ('process',), _('Complain Resolved'))
        for rec in self:
            rec._resolve()
        return True

    def _resolve(self):
        self.ensure_one()
        registration = self._registration_in_service()

        # Every key of the box must be back before the complaint can be resolved.
        pending_keys = registration._unreturned_key_messages()
        if pending_keys:
            raise ValidationError(
                _("Cannot resolve complaint!\n\nKey(s) must be returned before resolution.\n\n"
                  "Unreturned Keys:\n%s\n\nPlease ensure all keys are returned and marked as available.")
                % "\n".join("  • %s" % message for message in pending_keys))

        box_status = self.box_status
        if box_status in ('missing', 'robbery'):
            if not self.complain_officer_remark:
                raise ValidationError(_(
                    "Complain Officer Remark is required before resolving Missing or Robbery cases."))
            recovered = self.box_recovered
            self._close_registration(registration)
            registration._key_close()
            # a recovered box is allocated again only once "Box Return" has
            # brought it back into stock; one not recovered is written off
            self.lot_id.sudo().write({'is_not_return': True})
            vals = {'status': 'resolved' if recovered else 'not_recovered'}
            if not recovered:
                vals['loss_picking_id'] = self._write_off_box(registration).id
            self._workflow_write(vals)
        elif box_status == 'broken':
            self._do_scrap()
        elif box_status == 'return':
            # the box is being taken away: its key leaves the bunch now, so no
            # bulk issuance sends a rider to it before Box Return
            registration._key_close()
            self._workflow_write({'status': 'resolved'})
        else:
            raise UserError(_('A complaint with the box status "%s" cannot be resolved.')
                            % self._selection_label('box_status', box_status))

    def action_return(self):
        """Return ONLY the selected serial (lot) of the original transfer to stock."""
        self._require_group(RESOLVE_GROUP)
        self._check_workflow_state('status', ('resolved',), _('Box Return'))
        for rec in self:
            rec._do_return()
        return True

    def _do_return(self):
        self.ensure_one()
        if self.return_picking_id:
            raise UserError(_('This box has already been returned (%s).') % self.return_picking_id.display_name)
        eligible = self.box_status == 'return' or (self.box_status in ('missing', 'robbery') and self.box_recovered)
        if not eligible:
            raise UserError(_(
                'Box Return is only available for "Return" complaints and recovered Missing / Robbery boxes.'))

        # A recovered Missing / Robbery box was already closed when resolved.
        registration = (self._registration() if self.box_status in ('missing', 'robbery')
                        else self._registration_in_service())
        request = registration.donation_box_request_id
        picking = request._find_done_picking(request)
        if not picking:
            raise ValidationError(_("No completed Stock Picking found for this box."))

        return_picking = request._return_lot(picking, self.lot_id)

        self._close_registration(registration)
        registration._key_close()
        self.lot_id.sudo().write({'lot_consume': False, 'is_not_return': False})
        self._workflow_write({'return_picking_id': return_picking.id})

    def _do_scrap(self):
        self.ensure_one()
        if self.scrap_picking_id:
            raise UserError(_('This box has already been scrapped (%s).') % self.scrap_picking_id.display_name)

        registration = self._registration_in_service()
        request = registration.donation_box_request_id
        picking = request._find_done_picking(request)
        if not picking:
            raise ValidationError(_("No completed Stock Picking found for this box."))

        serial_used = picking.move_line_ids.filtered(lambda ml: ml.lot_id == self.lot_id)[:1]
        if not serial_used:
            raise ValidationError(_("This serial does not belong to the selected picking."))

        # Stock runs as superuser: the Manager group checked by the action is the gate.
        scrap_location = self.env['stock.location'].sudo().search([
            ('scrap_location', '=', True),
            ('company_id', 'in', [picking.company_id.id, False]),
        ], limit=1)
        if not scrap_location:
            raise ValidationError(_("Scrap location not configured in the system."))

        # Where the box is: normally the Donation Box location its request delivered it
        # to; a box moved since (or found back in a warehouse) is scrapped from there.
        location = picking.location_dest_id
        in_stock = self.env['stock.quant'].sudo().search([
            ('lot_id', '=', self.lot_id.id), ('quantity', '>', 0),
            ('location_id.usage', 'in', ('internal', 'transit', 'customer')),
        ], order='in_date desc')
        if in_stock and location not in in_stock.location_id:
            location = in_stock[:1].location_id

        scrap = self.env['stock.scrap'].sudo().create({
            'product_id': serial_used.product_id.id,
            'lot_id': self.lot_id.id,
            'scrap_qty': 1,
            'product_uom_id': serial_used.product_uom_id.id,
            'location_id': location.id,
            'scrap_location_id': scrap_location.id,
            'company_id': picking.company_id.id,
            'origin': picking.name,
        })
        # action_validate() returns the "Insufficient Quantity" wizard instead of
        # scrapping when Odoo has no stock of the box there.
        scrap.action_validate()
        if scrap.state != 'done':
            # The box is not in stock anywhere in Odoo (registered before its stock was
            # recorded): it is scrapped all the same, as that wizard's Confirm does.
            scrap.do_scrap()
            self.message_post(body=_(
                'Box %(lot)s had no stock in Odoo at %(location)s: it was scrapped all the same '
                '(%(scrap)s), so its stock now shows it in Scrap.'
            ) % {'lot': self.sudo().lot_id.display_name, 'location': location.display_name,
                 'scrap': scrap.display_name})
        if scrap.state != 'done':
            raise UserError(_(
                'The scrap of box "%s" could not be validated. Please check the stock of the box.'
            ) % self.sudo().lot_id.display_name)

        self._close_registration(registration)
        registration._key_close()
        self._workflow_write({'status': 'resolved', 'scrap_picking_id': scrap.id})

    def _write_off_box(self, registration):
        """Move the box from where it is deployed (its request's destination)
        to the inventory loss location: it is no longer listed as deployed."""
        self.ensure_one()
        request = registration.donation_box_request_id
        picking = request._find_done_picking(request)
        if not picking:
            raise ValidationError(_("No completed Stock Picking found for this box."))
        line = picking.move_line_ids.filtered(lambda ml: ml.lot_id == self.lot_id)[:1]
        if not line:
            raise ValidationError(_('Box "%(lot)s" does not belong to transfer %(picking)s.') % {
                'lot': self.sudo().lot_id.display_name, 'picking': picking.display_name})
        product = line.product_id
        source = picking.location_dest_id
        loss = product.with_company(picking.company_id).property_stock_inventory
        if not loss:
            raise ValidationError(_('No inventory loss location is set on %s.') % product.display_name)
        Picking = self.env['stock.picking'].sudo()
        loss_picking = Picking.create({
            'picking_type_id': picking.picking_type_id.id,
            'location_id': source.id, 'location_dest_id': loss.id,
            'origin': _('Lost box %(lot)s (%(complaint)s)') % {
                'lot': self.sudo().lot_id.display_name, 'complaint': self.display_name},
            'source_record_ref': '%s,%s' % (self._name, self.id),
        })
        move = self.env['stock.move'].sudo().create({
            'name': _('Lost: %s') % product.display_name, 'product_id': product.id,
            'product_uom_qty': 1.0, 'product_uom': line.product_uom_id.id,
            'location_id': source.id, 'location_dest_id': loss.id,
            'picking_id': loss_picking.id, 'company_id': loss_picking.company_id.id,
        })
        self.env['stock.move.line'].sudo().create({
            'move_id': move.id, 'picking_id': loss_picking.id, 'product_id': product.id,
            'product_uom_id': line.product_uom_id.id, 'quantity': 1.0, 'lot_id': self.lot_id.id,
            'location_id': source.id, 'location_dest_id': loss.id,
        })
        loss_picking.action_confirm()
        request._validate_request_picking(loss_picking)
        return loss_picking

    def action_loss_picking(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'view_mode': 'form',
            'res_id': self.loss_picking_id.id,
        }

    def action_return_picking(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': self.return_picking_id.id,
            'target': 'current'
        }

    def action_scrap_picking(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.scrap',
            'view_mode': 'form',
            'res_id': self.scrap_picking_id.id,
            'target': 'current'
        }

    def action_scrap_return_move(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': self.scrap_return_picking_id.id,
            'target': 'current'
        }

    def action_repair(self):
        """
        Repair broken donation boxes (single or bulk).
        The scrap is reversed (scrap location -> warehouse stock), so the box becomes
        available in stock again for a new request.
        """
        self._require_group(RESOLVE_GROUP)
        if not self:
            raise UserError(_('Please select the complaints to repair.'))

        # Validate every selected record first: this action is also reachable from the
        # list view, where the form's button conditions do not apply.
        problems = []
        for rec in self:
            label = rec.lot_id.display_name or rec.display_name
            if rec.box_status != 'broken':
                problems.append(_('%s: only "Broken" boxes can be repaired.') % label)
            elif rec.status != 'resolved':
                problems.append(_('%s: the complaint must be resolved (scrapped) first.') % label)
            elif not rec.scrap_picking_id or rec.scrap_picking_id.state != 'done':
                problems.append(_('%s: no completed scrap found.') % label)
            elif rec.scrap_return_picking_id:
                problems.append(_('%s: already repaired (%s).') % (label, rec.scrap_return_picking_id.display_name))
        if problems:
            raise UserError('\n'.join(problems))

        for rec in self:
            rec._do_repair()

        if len(self) > 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Repair Successful'),
                    'message': _('%s boxes have been repaired and are now available for re-allocation.') % len(self),
                    'type': 'success',
                    'sticky': False,
                }
            }
        return True

    def _do_repair(self):
        self.ensure_one()
        scrap = self.scrap_picking_id.sudo()
        registration = self._registration()
        request = registration.donation_box_request_id
        original_picking = request._find_done_picking(request)

        warehouse = original_picking.picking_type_id.warehouse_id or request.warehouse_id
        stock_location = warehouse.lot_stock_id
        if not stock_location:
            raise ValidationError(_("Cannot determine the warehouse stock location for this box."))

        picking_type = warehouse._program_type('donation_box_repair')

        origin = _('Repair - %s') % (self.name or self.lot_id.name)
        picking = self.env['stock.picking'].sudo().create({
            'picking_type_id': picking_type.id,
            'location_id': scrap.scrap_location_id.id,
            'location_dest_id': stock_location.id,
            'origin': origin,
            'source_record_ref': '%s,%s' % (self._name, self.id),
        })
        move = self.env['stock.move'].sudo().create({
            'name': _('Repair Return: %s') % self.lot_id.name,
            'product_id': scrap.product_id.id,
            'product_uom_qty': scrap.scrap_qty,
            'product_uom': scrap.product_uom_id.id,
            'location_id': scrap.scrap_location_id.id,
            'location_dest_id': stock_location.id,
            'picking_id': picking.id,
            'origin': origin,
            'company_id': picking.company_id.id,
        })
        self.env['stock.move.line'].sudo().create({
            'move_id': move.id,
            'picking_id': picking.id,
            'product_id': scrap.product_id.id,
            'product_uom_id': scrap.product_uom_id.id,
            'quantity': scrap.scrap_qty,
            'lot_id': self.lot_id.id,
            'location_id': scrap.scrap_location_id.id,
            'location_dest_id': stock_location.id,
        })
        picking.action_confirm()
        request._validate_request_picking(picking)

        self.lot_id.sudo().write({'lot_consume': False, 'is_not_return': False})
        self._close_registration(registration)
        registration._key_close()
        self._workflow_write({
            'box_status': 'repaired',
            'scrap_return_picking_id': picking.id,
            'status': 'resolved',
        })
