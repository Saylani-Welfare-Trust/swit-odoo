"""Delete with Remarks is removed: the documents it kept hidden would show
again. They are deleted for real (as superuser, each on its own); one that
cannot be is archived when it can be, else listed in the log."""
import logging

from odoo import SUPERUSER_ID, api
from odoo.tools.sql import table_exists

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version or not table_exists(cr, 'bn_deleted_record'):
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("""SELECT res_model, res_id, res_name FROM bn_deleted_record
                   WHERE NOT COALESCE(restored, FALSE) AND parent_id IS NULL ORDER BY id""")
    for model, res_id, name in cr.fetchall():
        if model not in env:
            continue
        record = env[model].with_context(active_test=False).browse(res_id).exists()
        if not record:
            continue
        try:
            with cr.savepoint():
                record.unlink()
            _logger.info('Delete with Remarks removed: %s %s (%s) deleted.', model, res_id, name)
        except Exception as exc:  # noqa: BLE001 - each record on its own
            if 'active' in record._fields:
                record.write({'active': False})
                _logger.warning('Delete with Remarks removed: %s %s (%s) could not be deleted (%s): archived.',
                                model, res_id, name, exc)
            else:
                _logger.warning('Delete with Remarks removed: %s %s (%s) could not be deleted (%s): it shows '
                                'again, delete or cancel it by hand.', model, res_id, name, exc)
