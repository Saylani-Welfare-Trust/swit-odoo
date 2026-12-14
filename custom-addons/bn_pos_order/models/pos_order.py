from odoo import models, fields, api, _
from odoo.exceptions import AccessError, UserError
from odoo.tools.sql import column_exists, create_column

# Statuses of an order whose money was taken: Odoo's, plus "Refunded" (the
# original of a refund keeps its payments, the refund order carries its own)
PAID_STATES = ('paid', 'done', 'invoiced', 'refund')
_ODOO_PAID_STATES = {'paid', 'done', 'invoiced'}


class POSOrder(models.Model):
    _inherit = 'pos.order'

    customer_note = fields.Char(
        string='Customer Note',
        compute='_compute_customer_note',
        store=True,
        readonly=False,
    )

    @api.depends('lines.customer_note')
    def _compute_customer_note(self):
        # POS keeps the customer note on each line; the order shows them together
        for order in self:
            notes = (line.customer_note.strip() for line in order.lines if line.customer_note)
            order.customer_note = ', '.join(note for note in notes if note) or False

    def _auto_init(self):
        # Fill the new column from the line notes in SQL, so the upgrade
        # doesn't recompute it for every existing order through the ORM
        if not column_exists(self.env.cr, 'pos_order', 'customer_note'):
            create_column(self.env.cr, 'pos_order', 'customer_note', 'varchar')
            self.env.cr.execute("""
                UPDATE pos_order o
                   SET customer_note = l.note
                  FROM (
                        SELECT order_id, string_agg(btrim(customer_note), ', ' ORDER BY id) AS note
                          FROM pos_order_line
                         WHERE btrim(customer_note) != ''
                      GROUP BY order_id
                       ) l
                 WHERE o.id = l.order_id
            """)
        return super()._auto_init()

    mobile = fields.Char(related='partner_id.mobile', string="Mobile No.")

    # added to the POS statuses (not a new list: other modules can still add theirs)
    state = fields.Selection(
        selection_add=[('cfo_approval', 'CFO Approval'), ('paid',), ('done',), ('invoiced',),
                       ('refund', 'Refunded'), ('reject', 'Reject')],
        ondelete={'cfo_approval': 'set default', 'refund': 'set default', 'reject': 'set default'})
    
    @api.model
    def _search(self, domain, *args, **kwargs):
        # Odoo's own lists of paid orders (Daily Sale report) know only its
        # statuses: a refunded order is still paid
        if self.env.context.get('bn_paid_with_refunded'):
            domain = [('state', 'in', list(PAID_STATES))
                      if isinstance(leaf, (list, tuple)) and len(leaf) == 3 and leaf[0] == 'state'
                      and leaf[1] == 'in' and set(leaf[2]) == _ODOO_PAID_STATES else leaf
                      for leaf in domain]
        return super()._search(domain, *args, **kwargs)

    analytic_account_id = fields.Many2one('account.analytic.account', string="Branch", compute="_set_employee_branch", store=True, index='btree_not_null')
    

    # ------------------------------------------------------------------
    # Refunds: a refund order waits for CFO approval before it is paid
    # ------------------------------------------------------------------
    def _check_refund_request(self, action):
        """``self`` must be draft refund orders, handled by a CFO approver."""
        if not self.env.su and not self.env.user.has_group('bn_pos_order.pos_order_cfo_approval_group'):
            raise AccessError(_('Only "CFO Approval" users can do "%s".') % action)
        for order in self:
            if order.state != 'draft' or not order.refunded_order_ids:
                raise UserError(_('"%(action)s" is only possible for a refund waiting for approval (%(order)s).')
                                % {'action': action, 'order': order.name})

    def _restore_refunded_state(self):
        """Put the original orders of a rejected refund back to their status."""
        for order in self:
            if order.state != 'refund':
                continue
            if order.account_move:
                order.state = 'invoiced'
            elif order.session_id.state == 'closed':
                order.state = 'done'
            else:
                order.state = 'paid'

    def action_reject(self):
        self._check_refund_request(_('Reject'))
        self.refunded_order_ids._restore_refunded_state()
        self.write({'state': 'reject'})

    def action_cfo_approval(self):
        self._check_refund_request(_('CFO Approval'))
        self._bn_check_refund_programs()
        self.write({'state': 'cfo_approval'})

    # A refund gives back what its order paid on its programs (a Home
    # Service, an installment, a deposit...): that is undone when the refund
    # is paid, and checked when it is requested and approved, so a refund
    # that cannot undo its program is refused before the money goes out.
    def _bn_refund_reason(self):
        self.ensure_one()
        return _('refund %s') % self.name

    def _bn_check_refund_programs(self):
        for refund in self:
            refund._bn_refund_program_orders()._bn_check_programs_undo(refund._bn_refund_reason())

    def action_pos_order_paid(self):
        refunds = self.filtered(lambda order: order.refunded_order_ids and order.state != 'paid')
        result = super().action_pos_order_paid()
        if not self.env.context.get('bn_skip_program_undo'):
            for refund in refunds.filtered(lambda order: order.state == 'paid'):
                refund._bn_refund_program_orders()._bn_undo_programs(refund._bn_refund_reason())
        return result

    def refund(self):
        for order in self:
            if order.state not in ('paid', 'done', 'invoiced'):
                raise UserError(_('Only paid orders can be refunded (%s is "%s").') % (
                    order.name, dict(self._fields['state'].selection).get(order.state)))
            if order.refunded_order_ids:
                raise UserError(_('%s is itself a refund: it cannot be returned.') % order.name)
        # all or nothing: a refund whose programs cannot be undone leaves the order as it was
        with self.env.cr.savepoint():
            self.write({'state': 'refund'})
            refund = self._refund()
            refund._bn_check_refund_programs()
        return {
            'name': _('Return Products'),
            'view_mode': 'form',
            'res_model': 'pos.order',
            'res_id': refund.ids[0],
            'view_id': False,
            'context': self.env.context,
            'type': 'ir.actions.act_window',
            'target': 'current',
        }

    @api.depends('session_id')
    def _set_employee_branch(self):
        """The Branch of the shop the order was taken at (its session's)."""
        for rec in self:
            rec.analytic_account_id = rec._branch()