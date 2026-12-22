"""Planning 4.5.

- The planning values leave the company: Periods to Average, Adjustment and
  Cover move to the new Planning Setup (Master Setup › Planning), one per
  company; values the setup refuses keep its defaults (logged).
- No Central Store any more: the Planning Manager chooses the Source Location
  on each Consolidated Plan before approving. The consolidated plans waiting
  for the Manager without one are logged.
- The planning_* columns of res_company are dropped."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# res_company column → planning.setup field (None: not carried over)
COLUMNS = {
    'planning_trend_periods': 'trend_periods',
    'planning_trend_adjust': 'trend_adjust',
    'planning_cover_periods': 'cover_periods',
    'planning_source_location_id': None,
}


def _valid(field, value):
    if value is None:
        return False
    if field in ('trend_periods', 'cover_periods'):
        return 1 <= value <= 12
    if field == 'trend_adjust':
        return value > -100
    return True


def _company_columns(cr):
    cr.execute("""SELECT column_name FROM information_schema.columns
                  WHERE table_name = 'res_company' AND column_name IN %s""", (tuple(COLUMNS),))
    return {row[0] for row in cr.fetchall()}


def move_to_setup(env):
    """Copy the company values to each company's Planning Setup; returns how
    many setups were given a value."""
    cr = env.cr
    present = [c for c in _company_columns(cr) if COLUMNS[c]]
    Setup = env['planning.setup']
    moved = 0
    if present:
        cr.execute('SELECT id, %s FROM res_company' % ', '.join(present))
        for row in cr.dictfetchall():
            setup = Setup._for_company(env['res.company'].browse(row['id']))
            vals = {}
            for column in present:
                field = COLUMNS[column]
                if _valid(field, row[column]):
                    vals[field] = row[column]
                elif row[column] is not None:
                    _logger.warning('Planning 4.5: company %s: %s = %s is not allowed, the default is kept.',
                                    row['id'], column, row[column])
            if vals:
                setup.with_context(tracking_disable=True).write(vals)
                moved += 1
    Setup._ensure_all()
    for column in _company_columns(cr):
        cr.execute('ALTER TABLE res_company DROP COLUMN IF EXISTS "%s"' % column)
    return moved


def report_missing_sources(env):
    # 5.0 has no Source Location any more (the goods leave from the warehouse holding them)
    if 'source_location_id' not in env['monthly.planning']._fields:
        return env['monthly.planning']
    waiting = env['monthly.planning'].search([('plan_kind', '=', 'consolidated'), ('legacy', '=', False),
                                              ('state', 'in', ('submitted', 'manager')),
                                              ('source_location_id', '=', False)])
    if waiting:
        _logger.warning('Planning 4.5: choose the Source Location of these consolidated plans before approving: %s',
                        ', '.join(waiting.mapped('display_name')))
    return waiting


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'planning_sync': True, 'tracking_disable': True})
    moved = move_to_setup(env)
    report_missing_sources(env)
    _logger.info('Planning 4.5: %s Planning Setup(s) given the company values.', moved)
