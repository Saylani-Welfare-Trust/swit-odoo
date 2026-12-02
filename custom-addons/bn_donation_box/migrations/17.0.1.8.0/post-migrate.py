import logging

from markupsafe import Markup

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Boxes installed from a request got the City of the requester (the first
    of their Cities, or none). They take the City of the request's Branch /
    Site; each change is noted on the box. Their Branch / Site is recomputed."""
    env = api.Environment(cr, SUPERUSER_ID, {'tracking_disable': True})
    Registration = env['donation.box.registration.installation'].with_context(active_test=False)
    fixed = 0
    for registration in Registration.search([('donation_box_request_id', '!=', False)]):
        city = registration.donation_box_request_id._registration_city()
        if city and registration.city_id != city:
            old = registration.city_id.display_name or '-'
            registration.city_id = city
            registration.message_post(body=Markup('City corrected from %s to %s (the City of request %s).') % (
                old, city.display_name, registration.donation_box_request_id.display_name))
            fixed += 1
    registrations = Registration.search([])
    env.add_to_compute(Registration._fields['node_id'], registrations)
    registrations.flush_recordset(['node_id'])
    _logger.info("Donation Box: City corrected on %s box(es) from their request; Branch / Site recomputed.", fixed)
