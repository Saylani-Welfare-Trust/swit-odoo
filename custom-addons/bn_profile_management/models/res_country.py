from odoo import api, models
from odoo.osv import expression


class ResCountry(models.Model):
    _inherit = 'res.country'

    # The Phone Code picker (country_code_id on donors / donees) shows and
    # finds countries by their dialling code: "Pakistan (+92)", typing 92 or
    # +92 finds Pakistan.

    @api.depends_context('bn_phone_code')
    def _compute_display_name(self):
        super()._compute_display_name()
        if self.env.context.get('bn_phone_code'):
            for country in self.filtered('phone_code'):
                country.display_name = '%s (+%s)' % (country.display_name, country.phone_code)

    @api.model
    def _name_search(self, name, domain=None, operator='ilike', limit=None, order=None):
        code = (name or '').strip().lstrip('+').strip()
        if code.isdigit() and operator in ('ilike', 'like', '=', '=ilike', '=like'):
            by_code = expression.AND([domain or [], [('phone_code', '=', int(code))]])
            found = list(self._search(by_code, limit=limit, order=order))
            if found:
                return found
        return super()._name_search(name, domain, operator, limit, order)
