from odoo import _, api, fields, models
from odoo.exceptions import UserError


class DonationInKindConfig(models.Model):
    _name = 'donation.in.kind.config'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = "Donation In Kind Config"


    # where in-kind donations are received: the location marked Is Donation In
    # Kind Location in each warehouse (no longer one location for the country)
    journal_id = fields.Many2one('account.journal', string='Journal')
    transfer_location_id = fields.Many2one(
        'stock.location', string='Default Transfer Destination', domain="[('usage', '=', 'internal')]",
        help="Proposed destination when Draft donations in kind are sent on a truck (Transfer). "
             "Empty: the donation's own location.")

    @api.model_create_multi
    def create(self, vals_list):
        # one setup only: a second record would leave the choice to chance
        if self.sudo().search_count([]) + len(vals_list) > 1:
            raise UserError(_("There is already a Donation In Kind configuration: edit it instead of adding another."))
        return super().create(vals_list)
