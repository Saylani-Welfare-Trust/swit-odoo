from odoo import api, models


class MedicalSecurityDepositNode(models.Model):
    """Paid at a POS: that POS's Branch / Site; else that of its equipment application."""
    _inherit = 'medical.security.deposit'

    @api.model
    def _node_sources(self):
        return super()._node_sources() + ['medical_equipment_id']


class MedicalEquipmentNode(models.Model):
    _inherit = 'medical.equipment'

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['employee_id']
