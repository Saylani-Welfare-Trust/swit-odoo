import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ResCompany(models.Model):
    _inherit = 'res.company'

    advance_donation_journal_id = fields.Many2one(
        'account.journal', string="Advance Donation Journal",
        domain="[('type', 'in', ('bank', 'cash')), ('company_id', '=', id)]",
        help="Bank / cash journal of Advance Donation: the deposit entry of a cheque receipt "
             "and the refund payment of a cancelled amount are posted in it.")

    advance_donation_account_id = fields.Many2one(
        'account.account', string="Advance Donation Liability Account",
        domain="[('company_id', '=', id), ('deprecated', '=', False)]",
        help="Account holding donors' advance money. Open contract sales in the POS are debited to it. "
             "Leave empty to use the income account of the Advance Donation products.")

    def _get_advance_donation_account(self):
        """The configured account; else the one account the Advance Donation
        products credit the donors' money to."""
        self.ensure_one()
        account = self.sudo().advance_donation_account_id
        if account:
            return account
        products = self.env['product.product'].sudo().with_company(self).search([
            ('is_advance_donation', '=', True), '|', ('company_id', '=', False), ('company_id', '=', self.id)])
        accounts = self.env['account.account'].browse()
        for product in products:
            # as a POS sale of the product posts it (Odoo: the product's account, else its category's)
            accounts |= product.product_tmpl_id._get_product_accounts()['income']
        if len(accounts) == 1:
            return accounts
        raise UserError(_(
            "Set the Advance Donation Liability Account of %(company)s "
            "(Master Setup > Advance Donation > Settings): %(why)s",
            company=self.name,
            why=_("the Advance Donation products use different accounts (%s).", ', '.join(accounts.mapped('display_name')))
            if accounts else _("no Advance Donation product has an income account.")))

    def _get_advance_donation_payment_method(self):
        """The company's Advance Donation POS payment method, created and kept on
        the liability account by the system: nothing to configure."""
        self.ensure_one()
        Method = self.env['pos.payment.method'].sudo().with_context(active_test=False)
        method = Method.search([('is_advance_donation', '=', True), ('company_id', '=', self.id)],
                               order='active desc, id', limit=1)
        try:
            account = self._get_advance_donation_account()
        except UserError:
            if not method.receivable_account_id:
                raise
            account = method.receivable_account_id  # set up by hand before: kept as it is
        if not method:
            return Method.create({
                'name': _('Advance Donation'), 'is_advance_donation': True,
                'receivable_account_id': account.id, 'company_id': self.id})
        vals = {}
        if not method.active:
            vals['active'] = True
        if method.receivable_account_id != account:
            vals['receivable_account_id'] = account.id
        if method.journal_id:
            vals['journal_id'] = False
        if method.split_transactions:
            vals['split_transactions'] = False
        if vals and not method.open_session_ids:
            method.write(vals)
        return method

    def _get_advance_donation_journal(self):
        """The configured journal; never a journal found by chance."""
        self.ensure_one()
        journal = self.sudo().advance_donation_journal_id
        if not journal or not journal.active:
            raise UserError(_(
                "Set the Advance Donation Journal of %s first "
                "(Master Setup > Advance Donation > Settings).", self.name))
        return journal

    @api.model
    def _set_default_advance_donation_journal(self):
        """Upgrade / install: keep the journal the code has used so far (the first
        bank journal of the company), so posting goes on as before until it is changed."""
        for company in self.sudo().search([('advance_donation_journal_id', '=', False)]):
            journal = self.env['account.journal'].sudo().search([
                ('type', '=', 'bank'), ('company_id', '=', company.id)], order='sequence, id', limit=1)
            if journal:
                company.advance_donation_journal_id = journal


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    advance_donation_journal_id = fields.Many2one(
        related='company_id.advance_donation_journal_id', readonly=False)
    advance_donation_account_id = fields.Many2one(
        related='company_id.advance_donation_account_id', readonly=False)
