from odoo import _, api, models
from odoo.exceptions import AccessError

POS_GROUP = 'bn_medical_equipment.medical_equipment_pos_action_group'
SD_GROUP = 'bn_medical_equipment.medical_equipment_pos_security_deposit_action_group'
SETTLE_GROUP = 'bn_medical_equipment.medical_equipment_pos_settle_action_group'
# the security deposit is taken once the request is approved (as
# pos.order._apply_medical_equipment_payment and _receive_security_deposit)
SD_STATES = ('cfo_approval', 'approved')
# settled at the POS: equipment paid, deposit refunded, or deposit donated
SETTLE_STATES = ('sd_received', 'refund', 'donate')


class MedicalEquipment(models.Model):
    _inherit = 'medical.equipment'

    # ------------------------------------------------------------------
    # The POS (Actions > Medical Equipment) works offline too: it keeps the
    # requests the cashier can take a security deposit for or settle, and
    # finds a request there when the server cannot be reached. The payment
    # is applied by the server when it receives the order (pos.order), so an
    # order saved offline updates its request once it is sent.
    # ------------------------------------------------------------------

    @api.model
    def _bn_pos_states(self):
        """The request states this cashier may take payments for."""
        user = self.env.user
        if not user.has_group(POS_GROUP):
            raise AccessError(_('You are not allowed to take Medical Equipment payments at the Point of Sale.'))
        states = ()
        if user.has_group(SD_GROUP):
            states += SD_STATES
        if user.has_group(SETTLE_GROUP):
            states += SETTLE_STATES
        return states

    @api.model
    def bn_pos_me_requests(self, session_id=False):
        """The requests of this cashier (their record rules) a payment can be taken for."""
        if not self.env.user.has_group(POS_GROUP):
            # kept for offline use when the POS loads: a cashier without the right
            # gets nothing, without an access error logged on every POS load
            return {'no_access': True, 'requests': [], 'partners': []}
        states = self._bn_pos_states()
        requests = self.search([('state', 'in', states)]) if states else self.browse()
        return requests._bn_pos_entries(session_id)

    @api.model
    def bn_pos_me_request(self, number, session_id=False):
        """One request by its number, fresh from the server, whatever its state
        (the POS says why it cannot be paid)."""
        self._bn_pos_states()
        number = (number or '').strip()
        return self.search([('name', '=', number)], limit=1)._bn_pos_entries(session_id)

    def _bn_pos_entries(self, session_id=False):
        """{'requests': [...], 'partners': [...]} as the POS keeps them."""
        requests = []
        state_labels = dict(self._fields['state']._description_selection(self.env))
        for request in self.sudo():
            deposit = request._get_security_deposit()
            requests.append({
                'id': request.id,
                'name': request.name,
                'state': request.state,
                'state_label': state_labels.get(request.state, request.state),
                'donee_id': request.donee_id.id or False,
                'total_amount': request.total_amount,
                'remaining_amount': request.remaining_amount,
                'deposit': deposit and {'id': deposit.id, 'state': deposit.state} or False,
                'lines': [{
                    'id': line.id,
                    'product_id': line.product_id.id or False,
                    'quantity': line.quantity,
                    'security_deposit': line.security_deposit,
                } for line in request.medical_equipment_line_ids],
            })
        partners = self.sudo().donee_id
        session = self.env['pos.session'].browse(session_id).exists()
        if session:
            partner_fields = session._loader_params_res_partner()['search_params']['fields']
        else:
            partner_fields = ['name', 'mobile', 'phone', 'email']
        return {'requests': requests, 'partners': partners.read(partner_fields) if partners else []}
