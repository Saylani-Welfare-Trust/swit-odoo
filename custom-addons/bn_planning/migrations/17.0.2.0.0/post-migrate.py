"""Planning 2.0: the Kitchen, Madaris, Medical, Livestock, Food, Ration and Meat
lines of every plan become manual plan lines (same date, product, quantity,
planned quantity, location, purchase requisitions and transfer); Planning Types
keep their tabs as programs; the program lines are planned. The old tables go
when Odoo removes the old models after this step."""
import logging

from odoo import SUPERUSER_ID, api
from odoo.tools.sql import column_exists, table_exists

_logger = logging.getLogger(__name__)

TABS = ('kitchen', 'madaris', 'medical', 'livestock', 'food', 'ration', 'meat')


def _rel_table(cr, tab):
    """The table of the old line's requisitions (many2many) and its columns."""
    cr.execute("""
        SELECT table_name FROM information_schema.tables
         WHERE table_name LIKE %s AND table_name LIKE '%%purchase_requisition%%'
    """, ('monthly_planning_%s_%%' % tab,))
    for (table,) in cr.fetchall():
        cr.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))
        columns = [c for (c,) in cr.fetchall()]
        line_col = next((c for c in columns if c.startswith('monthly_planning_%s' % tab)), None)
        pr_col = next((c for c in columns if c.startswith('purchase_requisition')), None)
        if line_col and pr_col:
            return table, line_col, pr_col
    return None


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'planning_migration': True, 'planning_sync': True,
                                             'tracking_disable': True, 'active_test': False,
                                             'bn_show_deleted': True})
    Program = env['planning.program']
    programs = {p.code: p for p in Program.search([])}

    # Planning Types: their tabs become their programs
    for tab in TABS:
        if column_exists(cr, 'planning_type', tab):
            cr.execute('SELECT id FROM planning_type WHERE %s' % tab)
            for (type_id,) in cr.fetchall():
                env['planning.type'].browse(type_id).program_ids = [(4, programs[tab].id)]
    Plan = env['monthly.planning']
    plans = Plan.search([])
    # the Branch / Site of a plan is its warehouse's now
    env.add_to_compute(Plan._fields['node_id'], plans)
    plans.flush_recordset(['node_id'])
    deleted = env['bn.deleted.record']._deleted_ids('monthly.planning')
    for plan in plans.filtered(lambda p: not p.node_id):
        _logger.warning('Planning: plan %s (%s): its warehouse %s has no Branch / Site; set it on the warehouse.',
                        plan.display_name, plan.id, plan.warehouse_id.display_name)
    for plan in plans:
        if plan.planning_type_id and not plan.program_ids:
            plan.program_ids = [(6, 0, plan.planning_type_id.program_ids.ids)]

    # the lines
    Line = env['planning.line']
    copied = 0
    for tab in TABS:
        table = 'monthly_planning_%s' % tab
        if not table_exists(cr, table):
            continue
        cr.execute("""
            SELECT l.id, l.monthly_planning_id, l.date, l.product_id, l.quantity, l.planned_qty, l.location_id,
                   l.purchase_requisition_id, l.transfer_picking_id
              FROM %s l JOIN monthly_planning p ON p.id = l.monthly_planning_id
             WHERE l.date IS NOT NULL
        """ % table)
        rows = cr.dictfetchall()
        rel = _rel_table(cr, tab)
        requisitions = {}
        if rel:
            cr.execute('SELECT %s, %s FROM %s' % (rel[1], rel[2], rel[0]))
            for line_id, pr_id in cr.fetchall():
                requisitions.setdefault(line_id, set()).add(pr_id)
        for row in rows:
            plan = Plan.browse(row['monthly_planning_id'])
            product = env['product.product'].browse(row['product_id']) if row['product_id'] else env['product.product']
            prs = requisitions.get(row['id'], set()) | ({row['purchase_requisition_id']}
                                                         if row['purchase_requisition_id'] else set())
            approved = plan.state in ('approved', 'closed')
            frozen = approved and row['planned_qty'] is not None
            planned_qty = (row['planned_qty'] or 0.0) if frozen else 0.0
            Line.create({
                'plan_id': plan.id, 'program_id': programs[tab].id, 'date': row['date'],
                'product_id': product.id, 'quantity': max(row['quantity'] or 0.0, 0.0),
                'location_id': row['location_id'],
                # a plan already ended: its lines are taken as done
                'status': 'done' if plan.state == 'closed' else 'planned',
                'frozen': frozen, 'planned_qty': planned_qty,
                'planned_amount': planned_qty * product.standard_price,
                'purchase_requisition_id': row['purchase_requisition_id'],
                'purchase_requisition_ids': [(6, 0, list(prs))],
                'transfer_picking_id': row['transfer_picking_id'],
                # the lines of a plan deleted with remarks are hidden with it
                'active': plan.id not in deleted,
            })
            copied += 1
    _logger.info('Planning: %s plan line(s) copied from the old tabs.', copied)

    # overlapping plans of the same period and Branch / Site are kept as they are
    for plan in plans.filtered(lambda p: p.id not in deleted):
        others = Plan.search([('id', '>', plan.id), ('node_id', '=', plan.node_id.id), ('period', '=', plan.period),
                              ('from_date', '<=', plan.to_date), ('to_date', '>=', plan.from_date)])
        others = others.filtered(lambda o: o.id not in deleted).filtered(lambda o: not plan.program_ids or not o.program_ids
                                 or plan.program_ids & o.program_ids)
        for other in others:
            _logger.warning('Planning: plans %s (%s) and %s (%s) overlap; both kept as they are.',
                            plan.display_name, plan.id, other.display_name, other.id)
    for plan in plans.filtered(lambda p: p.state == 'approved'):
        plan.message_post(body='Planning 2.0: this Active monthly plan is now Approved; its lines keep their '
                               'planned quantities.')

    # the programs plan themselves from now on: their lines of today on
    counts = env['planning.line'].with_context(planning_migration=False)._resync()
    _logger.info('Planning: program lines planned: %s', counts)
