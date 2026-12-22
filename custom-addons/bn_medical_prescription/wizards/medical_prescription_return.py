from odoo import _, fields, models


class MedicalPrescriptionReturn(models.TransientModel):
    """Back to the doctor who referred the prescription, with the remarks of the doctor it was referred to.
    A popup for the same reason as the referral: the user can't open the prescription anymore afterwards"""
    _name = 'medical.prescription.return'
    _description = 'Return Prescription'

    prescription_id = fields.Many2one('medical.prescription', 'Prescription', required=True, ondelete='cascade')
    partner_id = fields.Many2one(related='prescription_id.partner_id')
    doctor_id = fields.Many2one(related='prescription_id.referred_by_id', string='Return To')
    category_name = fields.Char(related='prescription_id.category_name', string='Referred For')
    remarks = fields.Text('Remarks', required=True)

    def action_return(self):
        self.ensure_one()
        doctor_name = self.doctor_id.name
        self.prescription_id._return_to_referrer(self.remarks)
        return self.prescription_id._action_back_to_list(_(
            "%(name)s was returned to %(doctor)s.", name=self.prescription_id.sudo().name, doctor=doctor_name))
