"""Cash Forecast: the cash the programs have already promised and not yet paid
or received, by due date, Branch / Site and program.

A read-only report (a database view): nothing is stored or planned, it is read
live from the program documents. Planning does not depend on the programs: the
view is built from the program tables that exist, and built again when the set
of installed programs changes.

Out: approved Welfare and Sadqa e Jariya cash (one-time and recurring) not yet
disbursed, approved Microfinance cash loans not yet given.
In: Microfinance instalments and security deposits still due, Medical Equipment
security deposits awaited after approval.
An overdue item (due before today, still open) is shown under today.
"""
import hashlib
import logging

from odoo import api, fields, models, tools

_logger = logging.getLogger(__name__)

PROGRAMS = [('welfare', 'Welfare'), ('sadqa_jariya', 'Sadqa e Jariya'), ('microfinance', 'Microfinance'),
            ('medical_equipment', 'Medical Equipment')]
KINDS = [('disbursement', 'Cash Disbursement'), ('loan', 'Cash Loan'), ('installment', 'Instalment'),
         ('security_deposit', 'Security Deposit')]

# applications whose cash is promised
APPROVED = "('approve', 'recurring', 'disbursed')"
# still to pay: the programs' own payment code pays 'draft' and 'delivered' lines;
# 'pending' means the officer has already collected the cash (Marfat)
OPEN_LINE = "('draft', 'delivered')"
# Microfinance: approved, waiting for the cash to be given
MF_TO_GIVE = "('approve', 'wfd', 'treasury')"
# Microfinance: nothing more will be received (or not approved yet)
MF_NOT_DUE = "('draft', 'hod_approve', 'mem_approve', 'reject', 'fully_recover', 'right_granted', 'close')"
# the Cash disbursement category of Welfare / Sadqa e Jariya
CASH_CATEGORY = ("(SELECT res_id FROM ir_model_data WHERE module = 'bn_welfare' "
                 "AND name = 'disbursement_category_Cash' AND model = 'disbursement.category')")

COLUMNS = ('key', 'res_model', 'res_id', 'program', 'kind', 'direction', 'name', 'node_id', 'partner_id',
           'due_date', 'amount')


def _select(code, key, res_model, res_id, program, kind, direction, name, node, partner, due, amount, source):
    """One part of the view. key: the row (a line), unique with the code;
    res_model / res_id: the document opened from the row; kind: an SQL
    expression (a quoted value or a CASE)."""
    return (f"SELECT {key} * 10 + {code} AS key, '{res_model}'::varchar AS res_model, {res_id} AS res_id, "
            f"'{program}'::varchar AS program, ({kind})::varchar AS kind, '{direction}'::varchar AS direction, "
            f"({name})::varchar AS name, {node} AS node_id, {partner} AS partner_id, "
            f"({due})::date AS due_date, ({amount})::numeric AS amount {source}")


def _application(code, program, res_model, header, line, link, line_amount, recurring):
    """Welfare / Sadqa e Jariya cash lines of approved applications."""
    one_time = '' if recurring else "AND COALESCE(a.order_type, 'one_time') != 'recurring'"
    label = "a.name || ' · ' || to_char(l.collection_date, 'Mon YYYY')" if recurring else 'a.name'
    return _select(code, 'l.id', res_model, 'a.id',
                   program, "'disbursement'", 'out', label, 'COALESCE(l.node_id, a.node_id)', 'a.donee_id',
                   'l.collection_date', f'l.{line_amount}',
                   f"""FROM {line} l JOIN {header} a ON a.id = l.{link}
                      WHERE a.state IN {APPROVED} {one_time} AND l.state IN {OPEN_LINE}
                        AND l.disbursement_category_id = {CASH_CATEGORY}
                        AND l.collection_date IS NOT NULL AND l.{line_amount} > 0""")


# (tables and the columns each part reads, the part)
SOURCES = [
    ({'welfare': ['state', 'order_type', 'node_id', 'donee_id', 'name'],
      'welfare_line': ['welfare_id', 'state', 'disbursement_category_id', 'collection_date', 'total_amount',
                       'node_id']},
     _application(1, 'welfare', 'welfare', 'welfare', 'welfare_line', 'welfare_id', 'total_amount', False)),
    ({'welfare': ['state', 'node_id', 'donee_id', 'name'],
      'welfare_recurring_line': ['welfare_id', 'state', 'disbursement_category_id', 'collection_date', 'amount',
                                 'node_id']},
     _application(2, 'welfare', 'welfare', 'welfare', 'welfare_recurring_line', 'welfare_id', 'amount', True)),
    ({'sadqa_jariya': ['state', 'order_type', 'node_id', 'donee_id', 'name'],
      'sadqa_jariya_line': ['application_id', 'state', 'disbursement_category_id', 'collection_date',
                            'total_amount', 'node_id']},
     _application(3, 'sadqa_jariya', 'sadqa.jariya', 'sadqa_jariya', 'sadqa_jariya_line', 'application_id', 'total_amount', False)),
    ({'sadqa_jariya': ['state', 'node_id', 'donee_id', 'name'],
      'sadqa_jariya_recurring_line': ['application_id', 'state', 'disbursement_category_id', 'collection_date',
                                      'amount', 'node_id']},
     _application(4, 'sadqa_jariya', 'sadqa.jariya', 'sadqa_jariya', 'sadqa_jariya_recurring_line', 'application_id', 'amount',
                  True)),
    # Microfinance cash loan, approved, not given yet: on its delivery date, else now
    ({'microfinance': ['state', 'asset_type', 'product_amount', 'delivery_date', 'node_id', 'donee_id', 'name']},
     _select(5, 'm.id', 'microfinance', 'm.id', 'microfinance', "'loan'", 'out', 'm.name', 'm.node_id', 'm.donee_id',
             'COALESCE(m.delivery_date, CURRENT_DATE)', 'm.product_amount',
             f"""FROM microfinance m
                WHERE m.asset_type = 'cash' AND m.state IN {MF_TO_GIVE} AND m.product_amount > 0""")),
    # Microfinance instalments and security deposits still to receive (what is left of a part payment)
    ({'microfinance': ['state', 'node_id', 'donee_id', 'name'],
      'microfinance_line': ['microfinance_id', 'state', 'payment_type', 'due_date', 'amount', 'paid_amount',
                            'donee_id']},
     _select(6, 'l.id', 'microfinance', 'm.id', 'microfinance',
             "CASE WHEN l.payment_type = 'security' THEN 'security_deposit' ELSE 'installment' END",
             'in', "m.name || ' · ' || to_char(l.due_date, 'DD Mon YYYY')", 'm.node_id',
             'COALESCE(l.donee_id, m.donee_id)', 'l.due_date', 'l.amount - COALESCE(l.paid_amount, 0)',
             f"""FROM microfinance_line l JOIN microfinance m ON m.id = l.microfinance_id
                WHERE l.state IN ('unpaid', 'partial', 'overdue') AND m.state NOT IN {MF_NOT_DUE}
                  AND l.due_date IS NOT NULL AND l.amount - COALESCE(l.paid_amount, 0) > 0""")),
    # Medical Equipment approved: its security deposit is awaited now
    ({'medical_equipment': ['state', 'node_id', 'donee_id', 'name'],
      'medical_equipment_line': ['medical_equipment_id', 'security_deposit']},
     _select(7, 'r.id', 'medical.equipment', 'r.id', 'medical_equipment', "'security_deposit'", 'in', 'r.name',
             'r.node_id', 'r.donee_id', 'CURRENT_DATE', 'd.deposit',
             """FROM medical_equipment r
                JOIN (SELECT medical_equipment_id, SUM(security_deposit) AS deposit
                        FROM medical_equipment_line GROUP BY medical_equipment_id) d
                  ON d.medical_equipment_id = r.id
               WHERE r.state = 'approved' AND d.deposit > 0""")),
]

# the view when no program is installed: no rows, same columns
EMPTY = ("SELECT 0::bigint AS key, ''::varchar AS res_model, 0 AS res_id, ''::varchar AS program, "
         "''::varchar AS kind, ''::varchar AS direction, ''::varchar AS name, NULL::integer AS node_id, "
         "NULL::integer AS partner_id, NULL::date AS due_date, 0::numeric AS amount WHERE FALSE")


class PlanningCashForecast(models.Model):
    _name = 'planning.cash.forecast'
    _description = 'Cash Forecast'
    _auto = False
    _order = 'date, program, name, id'
    _rec_name = 'name'

    name = fields.Char('Document', readonly=True)
    program = fields.Selection(PROGRAMS, readonly=True)
    kind = fields.Selection(KINDS, string='Type', readonly=True)
    direction = fields.Selection([('in', 'In'), ('out', 'Out')], readonly=True,
                                 help='Out: cash to pay. In: cash to receive.')
    due_date = fields.Date('Due Date', readonly=True)
    date = fields.Date('Forecast Date', readonly=True,
                       help='The due date; today for an item already overdue and still open.')
    overdue = fields.Boolean(readonly=True, help='Due before today and still open.')
    node_id = fields.Many2one('account.analytic.account', string='Branch / Site', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Donee', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    amount_in = fields.Monetary('In', readonly=True)
    amount_out = fields.Monetary('Out', readonly=True)
    amount_net = fields.Monetary('Net', readonly=True, help='In − Out.')
    res_model = fields.Char('Source Model', readonly=True)
    res_id = fields.Integer('Source ID', readonly=True)

    # ── the view ──────────────────────────────────────────────────────────
    @api.model
    def _sources_sql(self):
        """The parts whose tables and columns exist in this database."""
        cr = self.env.cr
        cr.execute("""SELECT table_name, column_name FROM information_schema.columns
                       WHERE table_schema = current_schema()""")
        columns = {}
        for table, column in cr.fetchall():
            columns.setdefault(table, set()).add(column)
        parts = [sql for needs, sql in SOURCES
                 if all(set(cols) <= columns.get(table, set()) for table, cols in needs.items())]
        return parts or [EMPTY]

    @api.model
    def _view_sql(self):
        union = '\nUNION ALL\n'.join('(%s)' % part for part in self._sources_sql())
        return f"""
            SELECT s.key AS id, s.res_model, s.res_id, s.program, s.kind, s.direction, s.name,
                   s.node_id, s.partner_id, s.due_date,
                   GREATEST(s.due_date, CURRENT_DATE) AS date,
                   s.due_date < CURRENT_DATE AS overdue,
                   (SELECT currency_id FROM res_company ORDER BY id LIMIT 1) AS currency_id,
                   CASE WHEN s.direction = 'in' THEN s.amount ELSE 0 END AS amount_in,
                   CASE WHEN s.direction = 'out' THEN s.amount ELSE 0 END AS amount_out,
                   CASE WHEN s.direction = 'in' THEN s.amount ELSE -s.amount END AS amount_net
              FROM ({union}) s"""

    def _build_view(self):
        sql = self._view_sql()
        signature = hashlib.sha1(sql.encode()).hexdigest()
        cr = self.env.cr
        if tools.table_kind(cr, self._table):
            cr.execute("SELECT obj_description(%s::regclass, 'pg_class')", (self._table,))
            if cr.fetchone()[0] == signature:
                return
        tools.drop_view_if_exists(cr, self._table)
        cr.execute(f'CREATE VIEW {self._table} AS ({sql})')
        cr.execute(f"COMMENT ON VIEW {self._table} IS %s", (signature,))
        _logger.info('Cash Forecast: view built (%s).', signature[:8])

    def init(self):
        self._build_view()

    def _register_hook(self):
        """A program installed (or removed) after Planning: build the view again."""
        super()._register_hook()
        try:
            with self.env.cr.savepoint():
                self._build_view()
        except Exception:  # never stop the server for a report
            _logger.exception('Cash Forecast: the view could not be built again.')

    # ── actions ───────────────────────────────────────────────────────────
    def action_open_source(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.name, 'res_model': self.res_model,
                'res_id': self.res_id, 'view_mode': 'form', 'target': 'current'}
