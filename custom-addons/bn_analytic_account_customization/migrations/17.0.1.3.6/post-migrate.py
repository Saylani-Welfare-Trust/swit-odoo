from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """The analytic set-up became read-only for Odoo's own groups: the Settings
    administrators get the Analytical Account Enhancement Administrator group
    so that someone can still change it."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['ir.model.access']._bn_grant_analytic_administrators()
