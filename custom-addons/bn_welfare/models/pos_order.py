from odoo import api, models


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def _pos_process_products(self):
        """Welfare disbursement / return: added by the Welfare POS Actions."""
        res = super()._pos_process_products()
        res['welfare_product'] = ('welfare', 'welfare_return')
        return res

    def _pos_documents(self, extra_data):
        res = super()._pos_documents(extra_data)
        Line, Recurring = self.env['welfare.line'], self.env['welfare.recurring.line']
        wf = extra_data.get('welfare') or {}
        ids = [line.get('id') for line in (wf.get('recurring_line_ids') if wf.get('is_recurring') else wf.get('welfare_line_ids')) or []
               if isinstance(line, dict) and line.get('id')]
        res.append((Recurring if wf.get('is_recurring') else Line).browse(ids).exists())
        ret = extra_data.get('welfare_return') or {}
        ret_ids = [line.get('id') for line in ret.get('line_ids') or [] if isinstance(line, dict) and line.get('id')]
        res.append((Recurring if ret.get('return_type') == 'recurring' else Line).browse(ret_ids).exists())
        return res
