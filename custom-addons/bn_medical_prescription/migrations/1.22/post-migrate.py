from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """A referred prescription can be returned to the doctor who referred it: the referrals already made and
    still open get their record. The category they had before wasn't kept: the return takes the till's."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    for prescription in env['medical.prescription'].search([('referred_by_id', '!=', False)]):
        if prescription.referral_ids:
            continue
        # referred more than once: the last one is Referred By, the order of the others wasn't kept
        last = prescription.referred_by_id
        doctors = [*(prescription.referrer_ids - last - prescription.doctor_id), last]
        for doctor, receiver in zip(doctors, [*doctors[1:], prescription.doctor_id]):
            if receiver:
                env['medical.prescription.referral'].create({
                    'prescription_id': prescription.id,
                    'from_doctor_id': doctor.id,
                    'to_doctor_id': receiver.id,
                    'referred_date': prescription.write_date,
                    'category_id': prescription.category_product_ids[:1].id if receiver == prescription.doctor_id else False,
                })
