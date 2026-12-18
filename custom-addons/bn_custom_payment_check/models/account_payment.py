# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import AccessError, UserError
from markupsafe import Markup



class AccountPayment(models.Model):
    _inherit = 'account.payment'

    net_amount = fields.Monetary(
        string="Net Amount",
        compute="_compute_net_amount",
        store=True,
        currency_field="currency_id",
        help="Amount that is actually paid by cheque.",
    )

    cheque_print_mode = fields.Selection(
        [
            ('ac_payee_only', 'A/C Payee Only'),
            ('cash', 'Cash'),
            ('bearer', 'Bearer'),
        ],
        string="Cheque Print Mode",
        default='ac_payee_only',
    )

    # Who printed the cheque first (used to ask for a reason on reprint)
    cheque_first_printed_by = fields.Many2one(
        'res.users', string='Cheque First Printed By', copy=False, readonly=True)
    cheque_first_printed_date = fields.Datetime(copy=False, readonly=True)

    show_double_cheque = fields.Boolean(compute="_compute_show_double_cheque")

    @api.depends("amount")
    def _compute_net_amount(self):
        for payment in self:
            payment.net_amount = payment.amount

    # ------------------------------------------------------------------
    # Printing
    # ------------------------------------------------------------------
    def action_print_check(self):
        return self._print_with_reason('single')

    def action_print_double_check(self):
        return self._print_with_reason('double')

    def _print_with_reason(self, print_type):
        """First print: anyone with access to the payment. Reprint: only a
        Reprint Cheque user, giving a reason."""
        self.ensure_one()
        if self.payment_type != 'outbound' or self.state == 'cancel':
            raise UserError(_("Cheques are printed only for outgoing payments that are not cancelled."))
        if self.cheque_first_printed_by:
            if not self.env.user.has_group('bn_custom_payment_check.group_cheque_reprint'):
                raise AccessError(_("This cheque was already printed by %s. Only a user with the "
                                    "Reprint Cheque right can reprint it.") % self.cheque_first_printed_by.name)
            return {
                'type': 'ir.actions.act_window',
                'name': _('Reprint Cheque'),
                'res_model': 'cheque.reprint.wizard',
                'view_mode': 'form',
                'target': 'new',
                'context': {
                    'default_payment_id': self.id,
                    'default_print_type': print_type,
                },
            }
        action = self._get_print_action(print_type)
        self.sudo().write({
            'cheque_first_printed_by': self.env.user.id,
            'cheque_first_printed_date': fields.Datetime.now(),
        })
        self.message_post(body=_("Cheque printed by %s.") % self.env.user.name)
        return action

    def _get_print_action(self, print_type):
        self.ensure_one()
        if print_type == 'double':
            model, label = 'bank.double.cheque.config', _("Bank Double Cheque Configuration")
        else:
            model, label = 'bank.cheque.config', _("Bank Cheque Configuration")
        configs = self.env[model].search([('journal_ids', 'in', [self.journal_id.id])])
        if not configs:
            raise UserError(_("No %(config)s is linked to the journal %(journal)s.")
                            % {'config': label, 'journal': self.journal_id.display_name})
        if len(configs) > 1:
            raise UserError(_("More than one %(config)s is linked to the journal %(journal)s: %(names)s. "
                              "Keep one per journal.") % {
                'config': label, 'journal': self.journal_id.display_name,
                'names': ', '.join(configs.mapped('bank_name'))})
        if print_type == 'double':
            return configs.action_print_double_cheque_for_payment(self)
        return configs.action_print_cheque_for_payment(self)

    @api.depends('payment_method_line_id', 'currency_id', 'net_amount')
    def _compute_check_amount_in_words(self):
        super()._compute_check_amount_in_words()
        for pay in self:
            if not pay.currency_id:
                pay.check_amount_in_words = False
                continue

            amount = abs(pay.net_amount)
            rupees = int(amount)
            paisa = int(round((amount - rupees) * 100))

            words = (
                (pay.currency_id.amount_to_text(rupees) or "")
                .replace("Rupees", "").replace("Rupee", "").replace(",", "").replace("-", " ").strip()
            )
            words = " ".join(words.split()).lower()
            words = words.replace(" and ", " ")
            remainder = rupees % 1000

            if paisa == 0:
                if 0 < remainder < 100 and rupees >= 1000:
                    for unit in ("thousand", "lakh", "crore", "million"):
                        if unit in words:
                            words = words.replace(unit, unit + " and", 1)
                            break
                elif remainder in (100, 200, 300, 400, 500, 600, 700, 800, 900):
                    for unit in ("thousand", "lakh", "crore", "million"):
                        if unit in words:
                            words = words.replace(unit, unit + " and", 1)
                            break
                elif remainder > 100 and remainder % 100 != 0:
                    parts = words.split()
                    if "hundred" in parts:
                        idx = len(parts) - 1 - parts[::-1].index("hundred")
                        if idx + 1 < len(parts):
                            parts.insert(idx + 1, "and")
                    words = " ".join(parts)

                pay.check_amount_in_words = words.capitalize() + " only"
            else:
                paisa_words = pay.currency_id.amount_to_text(paisa) or ""
                paisa_words = (
                    paisa_words.replace("Rupees", "").replace("Rupee", "").replace(",", "").replace("-", " ")
                               .replace(" And ", " ").replace(" and ", " ").strip()
                )
                paisa_words = " ".join(paisa_words.split()).lower()
                pay.check_amount_in_words = f"{words.capitalize()} and {paisa_words} paisa only"

    @api.depends('journal_id')
    def _compute_show_double_cheque(self):
        for rec in self:
            if not rec.journal_id:
                rec.show_double_cheque = False
                continue
            # set-up lookup: users who read payments may not read the bank set-up
            config = self.env['bank.double.cheque.config'].sudo().search([
                ('journal_ids', 'in', [rec.journal_id.id])
            ], limit=1)
            rec.show_double_cheque = bool(config)


class ChequeReprintWizard(models.TransientModel):
    _name = 'cheque.reprint.wizard'
    _description = 'Cheque Reprint Reason'

    payment_id = fields.Many2one('account.payment', required=True)
    print_type = fields.Selection(
        [('single', 'Single Cheque'), ('double', 'Double Cheque')],
        required=True, default='single')
    reason = fields.Text(string='Reason', required=True)

    def action_confirm(self):
        self.ensure_one()
        if not self.env.user.has_group('bn_custom_payment_check.group_cheque_reprint'):
            raise AccessError(_("Only a user with the Reprint Cheque right can reprint a cheque."))
        payment = self.payment_id
        action = payment._get_print_action(self.print_type)
        payment.message_post(body=Markup(_(
            "Cheque reprinted by %s.<br/>Reason: %s<br/>First printed by %s on %s.")
        ) % (
            self.env.user.name,
            self.reason,
            payment.cheque_first_printed_by.name,
            fields.Datetime.to_string(payment.cheque_first_printed_date),
        ))
        return action