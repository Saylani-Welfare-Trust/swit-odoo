from odoo import fields, models


class MedicalPrescriptionReferral(models.Model):
    """One referral of a prescription to another doctor (e.g. for an MRI or an X-Ray), and its return with the
    doctor's remarks. Written by the Refer and Return popups only (medical.prescription._refer_to, _return_to_referrer)"""
    _name = 'medical.prescription.referral'
    _description = 'Prescription Referral'
    _order = 'id desc'

    prescription_id = fields.Many2one(
        'medical.prescription', 'Prescription', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='prescription_id.company_id', store=True, index=True)
    from_doctor_id = fields.Many2one('medical.doctor', 'Referred By', ondelete='restrict')
    to_doctor_id = fields.Many2one('medical.doctor', 'Referred To', required=True, ondelete='restrict')
    referred_date = fields.Datetime('Referred On', required=True, default=fields.Datetime.now)
    category_id = fields.Many2one('product.product', 'For', ondelete='restrict')
    request = fields.Text('Instructions')
    # the Category of the prescription before the referral: it gets it back with the return
    previous_category_ids = fields.Many2many(
        'product.product', 'medical_prescription_referral_category_rel', 'referral_id', 'product_id',
        'Category Before')
    returned_date = fields.Datetime('Returned On')
    returned_by_id = fields.Many2one('res.users', 'Returned By')
    remarks = fields.Text('Remarks')
