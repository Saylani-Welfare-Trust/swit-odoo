from odoo import api, models


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def _bn_offline_partner_create(self, vals, info):
        """A patient registered on a Medical & Health counter while offline is
        registered as the counter does online: the person already known by CNIC
        (or by mobile, without CNIC) becomes the patient instead of a duplicate."""
        if info.get('kind') == 'patient':
            patient, _existing = self.env['res.partner']._mh_register_patient(vals)
            return patient
        return super()._bn_offline_partner_create(vals, info)
