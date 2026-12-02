"""Purchase Requests select their Material Requests (many2many) instead of
being created by them: every existing Purchase Request keeps its Material
Request in the new field."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        INSERT INTO purchase_requisition_material_request_rel (requisition_id, material_request_id)
        SELECT id, material_request_id FROM purchase_requisition WHERE material_request_id IS NOT NULL
        ON CONFLICT DO NOTHING
    """)
    _logger.info('Material Request: %s Purchase Request(s) linked to their Material Request.', cr.rowcount)
