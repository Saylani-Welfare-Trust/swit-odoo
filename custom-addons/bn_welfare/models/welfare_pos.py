from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

POS_GROUP = 'bn_welfare.welfare_pos_action_group'
# one-time requests paid at the POS (HOD lines from Member approval on);
# recurring requests once their recurring lines exist
PAY_STATES = ('approve', 'mem_approve')
RECURRING_STATES = ('recurring',)


def _cash_at_branch(line):
    """Paid in cash at the branch counter (not In Kind, not by bank)."""
    return line.disbursement_category_id.name == 'Cash' and line.collection_point == 'branch'


class Welfare(models.Model):
    _inherit = 'welfare'

    # ------------------------------------------------------------------
    # The POS (Actions > Welfare > Pay / Return) works offline too: it keeps
    # the requests this cashier can pay or take a return for, and finds a
    # request there when the server cannot be reached. The payment / return
    # is applied by the server when it receives the order (pos.order), so an
    # order saved offline updates its request once it is sent.
    # ------------------------------------------------------------------

    @api.model
    def _bn_pos_check_access(self):
        if not self.env.user.has_group(POS_GROUP):
            raise AccessError(_('You are not allowed to pay Welfare at the Point of Sale.'))

    @api.model
    def bn_pos_wf_requests(self, session_id=False):
        """The requests of this cashier (their record rules) with a line to
        pay this month or next, or a Marfat line to take back."""
        if not self.env.user.has_group(POS_GROUP):
            # kept for offline use when the POS loads: a cashier without the right
            # gets nothing, without an access error logged on every POS load
            return {'no_access': True, 'requests': [], 'partners': []}
        self._bn_pos_check_access()
        start = fields.Date.today().replace(day=1)
        window = [('collection_date', '>=', start), ('collection_date', '<', start + relativedelta(months=2))]
        to_pay = [('state', '=', 'draft'), ('disbursement_category_id.name', '=', 'Cash'),
                  ('collection_point', '=', 'branch')] + window
        to_return = [('state', '=', 'pending'), ('payment_type', '=', 'assigned_officer')]
        Line, Recurring = self.env['welfare.line'], self.env['welfare.recurring.line']
        requests = (
            Line.search(to_pay + [('welfare_id.state', 'in', PAY_STATES)]).welfare_id
            | Recurring.search(to_pay + [('welfare_id.state', 'in', RECURRING_STATES)]).welfare_id
            | Line.search(to_return).welfare_id
            | Recurring.search(to_return).welfare_id
        )
        return requests._bn_pos_entries(session_id)

    @api.model
    def bn_pos_wf_request(self, number, session_id=False):
        """One request by its number (or old system id), fresh from the
        server, whatever its state (the POS says why it cannot be paid)."""
        self._bn_pos_check_access()
        number = (number or '').strip()
        request = self.search(['|', ('name', '=', number), ('old_system_id', '=', number)], limit=1)
        return request._bn_pos_entries(session_id)

    def _bn_pos_entries(self, session_id=False):
        """{'requests': [...], 'partners': [...]} as the POS keeps them: each
        request with its lines the POS may pay (cash at the branch, draft) or
        take back (Marfat, pending)."""
        def payable(line):
            return line.state == 'draft' and _cash_at_branch(line)

        def returnable(line):
            return line.state == 'pending' and line.payment_type == 'assigned_officer'

        def entry(line, amount):
            return {
                'id': line.id,
                'product_id': line.product_id.id or False,
                'product_name': line.product_id.display_name or '',
                'quantity': line.quantity,
                'amount': amount,
                'collection_date': fields.Date.to_string(line.collection_date) if line.collection_date else False,
                'state': line.state,
                'payment_type': line.payment_type,
            }

        requests = []
        for request in self.sudo():
            lines = request.welfare_line_ids.filtered(lambda l: payable(l) or returnable(l))
            recurring = request.welfare_recurring_line_ids.filtered(lambda l: payable(l) or returnable(l))
            requests.append({
                'id': request.id,
                'name': request.name,
                'old_system_id': request.old_system_id or False,
                'state': request.state,
                'order_type': request.order_type,
                'donee_id': request.donee_id.id or False,
                'lines': [dict(entry(line, line.total_amount), is_hod=line.is_hod) for line in lines],
                'recurring_lines': [entry(line, line.amount) for line in recurring],
            })
        partners = self.sudo().donee_id
        session = self.env['pos.session'].browse(session_id).exists()
        if session:
            partner_fields = session._loader_params_res_partner()['search_params']['fields']
        else:
            partner_fields = ['name', 'mobile', 'phone', 'email']
        return {'requests': requests, 'partners': partners.read(partner_fields) if partners else []}
