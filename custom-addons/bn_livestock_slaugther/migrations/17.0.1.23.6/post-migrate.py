"""Livestock 1.23.6.

The livestock Transfer proposed the location named SDC/Karachi/Head Office.
It is now the Livestock Transfer Destination of Inventory › Settings: fill
it with that same location so nothing changes for the users.
"""
from odoo import SUPERUSER_ID, api

PARAM = 'bn_livestock_slaugther.transfer_location_id'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ICP = env['ir.config_parameter']
    if ICP.get_param(PARAM):
        return
    Location = env['stock.location']
    location = Location.search([('usage', '=', 'internal'), ('complete_name', '=', 'SDC/Karachi/Head Office')], limit=1) \
        or Location.search([('usage', '=', 'internal'), ('name', '=', 'Head Office'),
                            ('complete_name', 'ilike', 'SDC/Karachi/Head Office')], limit=1)
    if location:
        ICP.set_param(PARAM, location.id)
