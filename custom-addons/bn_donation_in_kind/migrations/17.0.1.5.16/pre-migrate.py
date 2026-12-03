import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Location and Operation Type leave the Donation In Kind config. Its
    inherited views (search filters, chatter form) still name them in the
    database and would fail the check of the base views reloaded first: drop
    them here, the module's files recreate them right after."""
    cr.execute("""
        SELECT v.id FROM ir_ui_view v
          JOIN ir_model_data d ON d.model = 'ir.ui.view' AND d.res_id = v.id AND d.module = 'bn_donation_in_kind'
         WHERE v.model = 'donation.in.kind.config' AND v.inherit_id IS NOT NULL
    """)
    view_ids = [row[0] for row in cr.fetchall()]
    if not view_ids:
        return
    cr.execute("DELETE FROM ir_ui_view WHERE id IN %s", (tuple(view_ids),))
    cr.execute("DELETE FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id IN %s", (tuple(view_ids),))
    _logger.info("Donation In Kind config: %s inherited views reloaded", len(view_ids))
