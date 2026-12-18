"""Donation In Kind 1.6.10.

The Transfer button proposed a location found by its name
(SDC / Karachi / Highway Hub Logistics / Donation in Kind). It is now the
Default Transfer Destination of the configuration: fill it with that same
location so nothing changes for the users.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    config = env['donation.in.kind.config'].search([], limit=1)
    if not config or config.transfer_location_id:
        return
    location = env['stock.location'].search([
        ('usage', '=', 'internal'),
        ('name', '=', 'Donation in Kind'),
        ('location_id.name', '=', 'Highway Hub Logistics'),
        ('location_id.location_id.name', '=', 'Karachi'),
        ('location_id.location_id.location_id.name', '=', 'SDC'),
    ], limit=1)
    if location:
        config.transfer_location_id = location
