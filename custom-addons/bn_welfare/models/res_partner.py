from odoo import _, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _profile_welfare_installed(self):
        return True

    def _profile_after_register(self, microfinance):
        # Registering one welfare donee opens the application it created: its
        # next step (otherwise the Record Search popup closed on a blank page)
        res = super()._profile_after_register(microfinance)
        if res is True and len(self) == 1 and self.env['welfare'].check_access_rights('read', raise_exception=False):
            application = self.env['welfare'].search([('donee_id', '=', self.id)], order='id desc', limit=1)
            if application:
                return {
                    'type': 'ir.actions.act_window',
                    'name': _('Welfare Application'),
                    'res_model': 'welfare',
                    'res_id': application.id,
                    'view_mode': 'form',
                    'target': 'current',
                }
        return res

    def action_welfare_application(self):
        """Create the Welfare application of a newly registered welfare donee."""
        self.ensure_one()
        Welfare = self.env['welfare']
        existing = Welfare.search([('donee_id', '=', self.id)], limit=1)
        if existing:
            return existing
        return Welfare.create({
            'donee_id': self.id,
            'is_individual': 'Individual' in self.category_id.mapped('name'),
        })
