import logging

from odoo.tools.sql import column_exists

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Prescription is switched on category by category in Medical & Health > Configuration > Categories:
    a sub-category isn't included through its parent anymore. The sub-categories the prescription
    lines offered through a parent are switched on, so that they keep offering them."""
    if not version or not column_exists(cr, 'pos_category', 'mh_prescription'):
        return
    cr.execute("""
        WITH RECURSIVE tree AS (
            SELECT id FROM pos_category WHERE mh_prescription
             UNION
            SELECT child.id FROM pos_category child JOIN tree ON child.parent_id = tree.id
        )
        UPDATE pos_category SET mh_prescription = TRUE
         WHERE id IN (SELECT id FROM tree) AND mh_prescription IS NOT TRUE
    """)
    _logger.info("Medical & Health: Prescription switched on for %s sub-categories", cr.rowcount)
