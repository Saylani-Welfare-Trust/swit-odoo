"""Planning 4.0: no more program lines or planning types (the programs stay:
each plan is for one program). Their records go with their models when Odoo
removes them; what Odoo keeps (data loaded once: the program-line job) goes
here."""
import logging

_logger = logging.getLogger(__name__)

GONE = ('planning.type', 'planning.line')


def migrate(cr, version):
    if not version:
        return
    # the daily re-check of the program lines (its server action too)
    cr.execute("""
        SELECT c.id, c.ir_actions_server_id FROM ir_cron c
          JOIN ir_model_data d ON d.res_id = c.id AND d.model = 'ir.cron'
         WHERE d.module = 'bn_planning' AND d.name = 'ir_cron_planning_resync'
    """)
    for cron_id, action_id in cr.fetchall():
        cr.execute('DELETE FROM ir_cron WHERE id = %s', (cron_id,))
        cr.execute('DELETE FROM ir_act_server WHERE id = %s', (action_id,))
    cr.execute("""
        DELETE FROM ir_model_data WHERE module = 'bn_planning'
           AND name IN ('ir_cron_planning_resync', 'ir_cron_planning_resync_ir_actions_server')
    """)
    # the planning types loaded once (noupdate): Odoo would keep their references
    cr.execute("DELETE FROM ir_model_data WHERE module = 'bn_planning' AND model IN %s", (GONE,))
    _logger.info('Planning 4.0: program line and planning type data removed.')
