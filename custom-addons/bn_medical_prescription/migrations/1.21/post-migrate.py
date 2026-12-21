from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """A referred prescription is no longer visible to the doctor who referred it: the referrals already made
    are recorded in Referrers, and the users of those doctors get no more messages about them."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    for prescription in env['medical.prescription'].search([('referred_by_id', '!=', False)]):
        referrer = prescription.referred_by_id
        prescription.write({'referrer_ids': [(4, referrer.id)]})
        prescription._unfollow_referrer(referrer)
