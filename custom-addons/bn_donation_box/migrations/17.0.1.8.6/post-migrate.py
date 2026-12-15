import logging

from markupsafe import Markup

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Boxes took the Branch / Site of their request even when that request was
    issued from another place (old requests made at Head Office for boxes in
    Hyderabad...). A box now keeps it only when it lies in the box's Zone / City,
    else takes its Zone (or City). Each change is noted on the box; its
    complaints follow it."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Registration = env['donation.box.registration.installation'].with_context(
        active_test=False, tracking_disable=True)
    ids = Registration.search([]).ids
    fixed = 0
    for start in range(0, len(ids), 1000):
        records = Registration.browse(ids[start:start + 1000])
        changes = []
        for rec in records:
            new = rec._node_from_sources()
            if new and new != rec.node_id:
                changes.append((rec, rec.node_id.display_name or '-', new.display_name))
        if changes:
            wrong = Registration.browse([rec.id for rec, _old, _new in changes])
            env.add_to_compute(Registration._fields['node_id'], wrong)
            wrong.flush_recordset(['node_id'])
            for rec, old, new in changes:
                rec.message_post(body=Markup(
                    'Branch / Site corrected from %s to %s: the box is in %s, outside the '
                    'Branch / Site of its request.') % (old, new, rec._node_place().display_name))
            fixed += len(changes)
        env.invalidate_all()
    env['node.document.mixin']._correct_documents(['donation.box.complain.center'])
    _logger.info("Donation Box: Branch / Site corrected on %s box(es) outside their request's place.", fixed)
