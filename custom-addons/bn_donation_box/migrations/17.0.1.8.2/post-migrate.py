from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """The Branch / Site of these documents now comes first from the document
    they belong to (box registration -> request, key -> box, line -> its
    application...). Documents that got another one (a Zone / City, their
    creator's branch) are corrected."""
    env = api.Environment(cr, SUPERUSER_ID, {'tracking_disable': True})
    env['node.document.mixin']._correct_documents(['donation.box.registration.installation', 'donation.box.complain.center'])
