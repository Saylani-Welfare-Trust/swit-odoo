# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import float_compare

# who may use the Donation Box button of the POS (the button and these calls)
POS_BOX_GROUPS = ('bn_donation_box.donation_box_pos_action_group', 'bn_donation_box.donation_box_manager_group')


class KeyIssuance(models.Model):
    _inherit = 'key.issuance'

    rider_collection_id = fields.Many2one('rider.collection', string="Rider Collection", copy=False)

    def _money_to_settle(self):
        """A rider collection with cash collected, submitted or pending, not yet
        paid at the POS: the issuance stays open so the POS can still settle it."""
        settled_or_none = ('donation_not_collected', 'key_returned', 'paid')
        return super()._money_to_settle() | self.filtered(
            lambda i: i.state != 'donation_receive' and i.rider_collection_id
            and i.rider_collection_id.state not in settled_or_none)

    def _do_return(self):
        pending = self.rider_collection_id.filtered(lambda c: c.state == 'pending') if self.state == 'pending' else False
        super()._do_return()
        if pending:
            pending.sudo().write({'state': 'key_returned'})

    def _do_issue(self):
        super()._do_issue()
        # Rider Shift record: created as superuser, the Key Management group
        # checked by action_issue is the gate.
        key = self.key_id
        collection = self.env['rider.collection'].sudo().create({
            'rider_id': self.rider_id.id,
            'donation_box_registration_installation_id': key.donation_box_registration_installation_id.id,
            'lot_id': key.lot_id.id,
            'date': self.issue_date,
        })
        self._workflow_write({'rider_collection_id': collection.id})

    # ------------------------------------------------------------------
    # POS RPC entry point
    # ------------------------------------------------------------------
    @api.model
    def _can_use_pos_box(self):
        """The Donation Box button of the POS: its POS Action group (or a
        Donation Box Manager)."""
        user = self.env.user
        return self.env.su or any(user.has_group(group) for group in POS_BOX_GROUPS)

    @api.model
    def _check_pos_box_access(self):
        if not self._can_use_pos_box():
            raise AccessError(_('Only the users of "Donation Box / POS Action" can collect donation boxes '
                                'at the Point of Sale.'))

    @api.model
    def set_donation_amount(self, data):
        """POS Donation Box screen. With check_validation (the popup) the box
        is only checked and its donor returned; the collection is closed when
        the POS order is saved (pos.order._process_order), never before."""
        self._check_pos_box_access()
        result, collection, issuance = self._check_donation_box(data)
        if result.get('status') != 'success' or (data or {}).get('check_validation'):
            return result
        self._apply_donation_box(collection, issuance, data)
        return {"status": "success"}

    def _special_donor(self, name):
        donor = self.env['res.partner'].sudo().search([('name', 'ilike', name)], limit=1)
        return donor or self.env['res.partner'].sudo().create({
            'name': name, 'is_company': False, 'customer_rank': 1,
        })

    def _check_donation_box(self, data):
        """(result, collection, issuance) - nothing is written."""
        none = self.env['rider.collection'], self.browse()
        if not data:
            return ({"status": "error", "body": "Please specify Key and Collection Amount"},) + none
        collection_id = data.get('collection_id')
        if not collection_id:
            return ({"status": "error", "body": "Collection ID is required"},) + none
        collection = self.env['rider.collection'].sudo().browse(collection_id).exists()
        if not collection:
            return ({"status": "error", "body": "Collection record not found for %s" % data.get('box_no', 'unknown box')},) + none
        if collection.state == 'paid':
            return ({"status": "error", "body": "The collection of %s is already paid." % data.get('box_no', '')},) + none

        # CFB (counterfeit notes) / FCB (foreign currency): no box amount to match
        if collection.remarks == 'CFB':
            donor = self._special_donor('Counterfeit Donor')
            return {"status": "success", "donor_id": donor.id, "is_cfb": True}, collection, self.browse()
        if collection.remarks == 'FCB':
            donor = self._special_donor('Foreign Currency Donor')
            return {"status": "success", "donor_id": donor.id, "is_fcb": True}, collection, self.browse()

        if collection.state != 'donation_submit':
            return ({"status": "error", "body": "Please first submit your Collection against %s" % data.get('box_no')},) + none
        try:
            amount = float(data.get('amount'))
        except (TypeError, ValueError):
            return ({"status": "error", "body": "Invalid amount for %s" % data.get('box_no')},) + none
        if float_compare(collection.amount, amount, precision_digits=2):
            return ({"status": "error", "body": "Please enter the correct amount collected against %s" % data.get('box_no')},) + none

        issuance = self.sudo().search([('rider_collection_id', '=', collection.id)], limit=1)
        if not issuance:
            issuance = self.sudo().search([
                ('key_id.lot_id', '=', data.get('lot_id')),
                ('issue_date', '=', data.get('date')),
                ('state', 'in', ['issued', 'overdue']),
            ], limit=1)
        if not issuance:
            return ({"status": "error", "body": "Invalid Donation Box"},) + none

        # The issuance's own registration: a reused box number also has closed ones.
        box = issuance.donation_box_registration_installation_id or self.env['donation.box.registration.installation'].sudo().search([
            ('lot_id', '=', data.get('lot_id')),
            ('status', '!=', 'close'),
            ('shop_name', '=', data.get('shop_name')),
            ('contact_person', '=', data.get('contact_person')),
            ('contact_no', '=', data.get('contact_number')),
            ('location', '=', data.get('box_location')),
        ], limit=1)
        return {"status": "success", "id": issuance.id, "donor_id": box.donor_id.id}, collection, issuance

    def _apply_donation_box(self, collection, issuance, data):
        """Close the collection paid at the POS."""
        collection = collection.sudo()
        if collection.remarks == 'CFB':
            collection.write({'state': 'paid'})
            collection.counterfeit_note_ids.write({'state': 'paid'})
            self._mark_collection_issuance(collection, is_cfb=True)
        elif collection.remarks == 'FCB':
            collection.write({'state': 'paid'})
            self.env['foreign.currency'].sudo().search([
                ('rider_collection_id', '=', collection.id),
                ('state', '=', 'payment_received'),
            ]).write({'state': 'paid'})
            self._mark_collection_issuance(collection, is_fcb=True)
        else:
            issuance._workflow_write({'donation_amount': float(data.get('amount'))})
            issuance.action_donation_receive()
            collection.state = 'paid'

    def _mark_collection_issuance(self, collection, is_fcb=False, is_cfb=False):
        """CFB/FCB collections have no real box return: close their issuance record
        (if any) explicitly so it does not block a later bulk issuance of its bunch."""
        issuance = self.sudo().search([('rider_collection_id', '=', collection.id)], limit=1)
        if issuance and issuance.state in ('issued', 'overdue', 'pending'):
            issuance._workflow_write({
                'state': 'returned',
                'returned_on': fields.Datetime.now(),
                'is_fcb': is_fcb,
                'is_cfb': is_cfb,
            })
            issuance.key_id._lock_key()
            # the key of a box taken out of service stays closed
            if issuance.key_id.state != 'closed':
                issuance.key_id._workflow_write({'state': 'available'})


class KeyIssuancePosLink(models.Model):
    """The POS order that received the box's donation, with its session, POS
    and cashier (pos.link.mixin)."""
    _name = 'key.issuance'
    _inherit = ['pos.link.mixin', 'key.issuance']
