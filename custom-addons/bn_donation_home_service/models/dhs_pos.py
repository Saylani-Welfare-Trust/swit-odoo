from odoo import _, api, models
from odoo.exceptions import AccessError

POS_GROUP = 'bn_donation_home_service.donation_home_service_pos_action_group'
# settled (paid) at the POS once the goods are back at the gate
SETTLE_STATES = ('gate_in',)


class DonationHomeService(models.Model):
    _inherit = 'donation.home.service'

    # ------------------------------------------------------------------
    # The POS (Actions > Donation Home Service) works offline too: it keeps
    # the orders this cashier can settle and finds one there when the server
    # cannot be reached. The order is marked Paid by the server when it
    # receives the POS order (pos.order), so an order paid offline updates
    # its Home Service once it is sent. An order created offline is kept on
    # the POS and created when the connection is back (create_dhs_record).
    # ------------------------------------------------------------------

    def _bn_undo_pos_payment(self, order, reason):
        """The POS order that paid these Home Services was refunded (its
        cheque cancelled before deposit): back to Gate In."""
        for service in self:
            service.state = 'gate_in'
            service.message_post(body=_(
                'POS order %(order)s that paid this Home Service was refunded (%(reason)s): back to Gate In, '
                'to be paid again.', order=order.name, reason=reason))

    @api.model
    def _bn_pos_check_access(self):
        if not self.env.su and not self.env.user.has_group(POS_GROUP):
            raise AccessError(_('You are not allowed to use Donation Home Service at the Point of Sale.'))

    @api.model
    def bn_pos_dhs_requests(self, session_id=False):
        """The Home Services of this cashier (their record rules) to settle."""
        if not self.env.user.has_group(POS_GROUP):
            # kept for offline use when the POS loads: a cashier without the right
            # gets nothing, without an access error logged on every POS load
            return {'no_access': True, 'requests': [], 'partners': []}
        self._bn_pos_check_access()
        return self.search([('state', 'in', SETTLE_STATES)])._bn_pos_entries(session_id)

    @api.model
    def bn_pos_dhs_request(self, number, session_id=False):
        """One Home Service by its number, fresh from the server, whatever its
        state (the POS says why it cannot be settled)."""
        self._bn_pos_check_access()
        number = (number or '').strip()
        return self.search([('name', '=', number)], limit=1)._bn_pos_entries(session_id)

    def _bn_pos_entries(self, session_id=False):
        """{'requests': [...], 'partners': [...]} as the POS keeps them."""
        requests = [{
            'id': record.id,
            'name': record.name,
            'state': record.state,
            'donor_id': record.donor_id.id or False,
            'service_charges': record.service_charges,
            'lines': [{
                'id': line.id,
                'product_id': line.product_id.id or False,
                'quantity': line.quantity,
                'amount': line.amount,
            } for line in record.donation_home_service_line_ids],
        } for record in self.sudo()]
        partners = self.sudo().donor_id
        session = self.env['pos.session'].browse(session_id).exists()
        if session:
            partner_fields = session._loader_params_res_partner()['search_params']['fields']
        else:
            partner_fields = ['name', 'mobile', 'phone', 'email']
        return {'requests': requests, 'partners': partners.read(partner_fields) if partners else []}
