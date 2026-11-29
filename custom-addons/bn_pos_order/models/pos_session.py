from odoo import api, models

from .pos_order import PAID_STATES


class PosSession(models.Model):
    _inherit = 'pos.session'

    def _get_captured_payments_domain(self):
        # the session's Payments (amount and button): a refunded order's
        # payments stay counted, as its order does in the session's Orders
        return [('session_id', 'in', self.ids), ('pos_order_id.state', 'in', list(PAID_STATES))]


class ReportSaleDetails(models.AbstractModel):
    _inherit = 'report.point_of_sale.report_saledetails'

    @api.model
    def get_sale_details(self, date_start=False, date_stop=False, config_ids=False, session_ids=False):
        # Daily Sale report: the refunded orders too, else their refund
        # (negative) is counted without them
        return super(ReportSaleDetails, self.with_context(bn_paid_with_refunded=True)).get_sale_details(
            date_start, date_stop, config_ids, session_ids)
