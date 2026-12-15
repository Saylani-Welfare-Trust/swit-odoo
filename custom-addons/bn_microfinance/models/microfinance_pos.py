import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

POS_GROUP = 'bn_microfinance.microfinance_pos_action_group'
# a security deposit is taken before the loan is delivered
SD_STATES = ('draft', 'hod_approve', 'mem_approve', 'approve', 'wfd', 'treasury')
INSTALLMENT_STATES = ('done',)
RECOVERY_STATES = ('done', 'in_recovery')


class Microfinance(models.Model):
    _inherit = 'microfinance'

    # ------------------------------------------------------------------
    # The POS (Actions > Microfinance) works offline too: it keeps the loans
    # the cashier can see, with what is still to pay on them, and finds a
    # loan there when the server cannot be reached. The payment itself is
    # applied by the server when it receives the order (pos.order), so an
    # order saved offline updates its loan once it is sent.
    # ------------------------------------------------------------------

    @api.model
    def _bn_pos_check(self):
        if not self.env.user.has_group(POS_GROUP):
            raise AccessError(_('You are not allowed to take Microfinance payments at the Point of Sale.'))

    @api.model
    def bn_pos_mf_loans(self, session_id=False):
        """The loans of this cashier (their record rules) a payment can be taken for."""
        if not self.env.user.has_group(POS_GROUP):
            # kept for offline use when the POS loads: a cashier without the right
            # gets nothing, without an access error logged on every POS load
            return {'no_access': True, 'loans': [], 'partners': []}
        self._bn_pos_check()
        loans = self.search([
            '|', '|',
            '&', ('state', 'in', SD_STATES), ('security_deposit', '>', 0),
            ('state', 'in', INSTALLMENT_STATES),
            ('state', 'in', RECOVERY_STATES),
        ])
        return loans._bn_pos_entries(session_id)

    @api.model
    def bn_pos_mf_loan(self, number, session_id=False):
        """One loan by its number (or its old system number), fresh from the server."""
        self._bn_pos_check()
        number = (number or '').strip()
        loan = self.search(['|', ('name', '=', number), ('old_system_record', '=', number)], limit=1)
        return loan._bn_pos_entries(session_id)

    def _bn_pos_entries(self, session_id=False):
        """{'loans': [...], 'partners': [...]} as the POS keeps them."""
        loans = []
        # the latest security deposit of each loan, in one query
        deposits = {}
        for slip in self.env['microfinance.installment'].sudo().search(
                [('microfinance_id', 'in', self.ids), ('payment_type', '=', 'security')], order='id desc'):
            deposits.setdefault(slip.microfinance_id.id, slip)
        for loan in self.sudo():
            deposit = deposits.get(loan.id)
            unpaid = loan.microfinance_line_ids.filtered(lambda l: l.state != 'paid').sorted(
                lambda l: (l.due_date or fields.Date.today(), l.id))
            recovery = loan.microfinance_recovery_line_ids
            loans.append({
                'id': loan.id,
                'name': loan.name,
                'old_system_record': loan.old_system_record or False,
                'state': loan.state,
                'donee_id': loan.donee_id.id or False,
                'security_deposit': loan.security_deposit,
                'deposit': deposit and {'id': deposit.id, 'state': deposit.state, 'amount': deposit.amount} or False,
                'lines': [{
                    'id': line.id,
                    'amount': line.amount,
                    'paid_amount': line.paid_amount,
                    'remaining_amount': line.remaining_amount,
                    'due_date': line.due_date and fields.Date.to_string(line.due_date) or False,
                } for line in unpaid],
                'has_recovery': bool(recovery),
                'recovery_lines': [{
                    'id': line.id,
                    'amount': line.amount,
                    'remaining_amount': line.remaining_amount,
                    'due_date': line.due_date and fields.Date.to_string(line.due_date) or False,
                } for line in recovery.filtered(lambda l: l.state != 'paid' and l.remaining_amount > 0)],
            })
        partners = self.sudo().donee_id
        session = self.env['pos.session'].browse(session_id).exists()
        if session:
            partner_fields = session._loader_params_res_partner()['search_params']['fields']
        else:
            partner_fields = ['name', 'mobile', 'phone', 'email']
        return {'loans': loans, 'partners': partners.read(partner_fields) if partners else []}

    def _bn_pos_security_deposit(self):
        self.ensure_one()
        return self.env['microfinance.installment'].sudo().search([
            ('microfinance_id', '=', self.id), ('payment_type', '=', 'security')], order='id desc', limit=1)
