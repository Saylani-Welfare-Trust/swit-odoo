"""Planning 4.0, last step: Odoo removes the old models from its registry but
leaves their tables: the program lines, planning types and their link tables
go (the programs stay)."""
import logging

_logger = logging.getLogger(__name__)

TABLES = (
    'planning_line_purchase_requisition_rel', 'planning_line_supply_picking_rel',
    'monthly_planning_pr_wizard_line_planning_line_rel', 'monthly_planning_pr_wizard_planning_line_rel',
    'monthly_planning_program_rel', 'planning_type_program_rel',
    'planning_line', 'planning_type',
)


def migrate(cr, version):
    if not version:
        return
    for table in TABLES:
        cr.execute('DROP TABLE IF EXISTS "%s" CASCADE' % table)
    _logger.info('Planning 4.0: old tables dropped.')
