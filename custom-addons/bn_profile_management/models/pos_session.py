from odoo import models
from odoo.osv import expression


def _is_id_lookup(domain):
    """[('id', 'in', ids)]: the POS loading the customers of orders it already
    has (paid orders, refunds); those are shown whatever their tags."""
    return (len(domain or []) == 1 and isinstance(domain[0], (list, tuple))
            and len(domain[0]) == 3 and domain[0][0] == 'id')


class PosSession(models.Model):
    _inherit = 'pos.session'

    def _loader_params_res_partner(self):
        vals = super()._loader_params_res_partner()
        vals["search_params"]["fields"] += ["cnic_no", "country_code_id"]
        return vals

    def _pos_donor_domain(self):
        donor = self.env.ref('bn_profile_management.donor_partner_category', raise_if_not_found=False)
        return [('category_id', 'in', donor.ids)] if donor else []

    def get_pos_ui_res_partner_by_params(self, custom_search_params):
        """POS customers are donors only: searching, 'load more' and the
        background refresh never bring donees or other contacts to the till."""
        domain = (custom_search_params or {}).get('domain') or []
        donor_domain = self._pos_donor_domain()
        if donor_domain and not _is_id_lookup(domain):
            custom_search_params = dict(custom_search_params, domain=expression.AND([domain, donor_domain]))
        return super().get_pos_ui_res_partner_by_params(custom_search_params)


class PosConfig(models.Model):
    _inherit = 'pos.config'

    def get_limited_partners_loading(self):
        """The customers loaded when the POS opens: the donors with the most
        orders (core loads any contact, so donees filled the list)."""
        donor = self.env.ref('bn_profile_management.donor_partner_category', raise_if_not_found=False)
        if not donor:
            return super().get_limited_partners_loading()
        self.env.cr.execute("""
            WITH pm AS (SELECT partner_id, COUNT(partner_id) order_count
                          FROM pos_order GROUP BY partner_id)
            SELECT partner.id
              FROM res_partner AS partner
              LEFT JOIN pm ON partner.id = pm.partner_id
             WHERE (partner.company_id = %s OR partner.company_id IS NULL)
               AND partner.active
               AND EXISTS (SELECT 1 FROM res_partner_res_partner_category_rel rel
                            WHERE rel.partner_id = partner.id AND rel.category_id = %s)
             ORDER BY COALESCE(pm.order_count, 0) DESC, partner.name
             LIMIT 100
        """, [self.company_id.id, donor.id])
        return self.env.cr.fetchall()
