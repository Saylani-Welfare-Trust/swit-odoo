import logging

from odoo import models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class PosConfig(models.Model):
    _inherit = 'pos.config'

    def _add_advance_donation_payment_method(self):
        """Give each Point of Sale the company's Advance Donation payment method.
        A company whose account cannot be found yet keeps its POS as it is:
        open contracts there say so, the rest of the POS works."""
        for config in self.sudo():
            try:
                method = config.company_id._get_advance_donation_payment_method()
            except UserError as error:
                _logger.info("POS %s: no Advance Donation payment method: %s", config.name, error)
                continue
            if method not in config.payment_method_ids:
                config.payment_method_ids = [(4, method.id)]
