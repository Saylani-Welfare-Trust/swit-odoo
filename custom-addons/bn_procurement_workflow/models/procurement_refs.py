# -*- coding: utf-8 -*-
"""Each procurement document carries the references of the documents it
comes from, on the form and on its print:

    Material Request -> Purchase Request -> RFQ -> Purchase Order -> GRN

- Purchase Request: its Material Requests (material_request_ids).
- RFQ / Purchase Order (one record): its Material Requests, Purchase Requests
  and its own RFQ Number, kept when the RFQ becomes a Purchase Order (the PO
  number is given at confirmation; an RFQ used to have no number at all).
- GRN (receipt): Material Requests, Purchase Requests, RFQ Number and PO.

The departments of the Material Requests go with them (who the goods are
for), on the RFQ / PO, the GRN and each GRN line, so the receiver knows which
Material Request's internal transfer takes the goods on to the department.
Transfers are searched by Material Request and Department.
"""
from odoo import api, fields, models
from odoo.osv import expression

RFQ_SEQUENCE = 'bn.purchase.rfq'


def _names(records):
    return ', '.join(n for n in records.sorted('id').mapped('name') if n) or False


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    rfq_number = fields.Char(
        'RFQ Number', readonly=True, copy=False, index=True,
        help="Number of the Request for Quotation, given when it is created and kept when it "
             "becomes a Purchase Order.")
    ref_purchase_requests = fields.Char(
        'Purchase Requests', compute='_compute_procurement_refs', store=True,
        help="Purchase Request(s) this RFQ / Purchase Order comes from.")
    ref_material_requests = fields.Char(
        'Material Requests', compute='_compute_procurement_refs', store=True,
        help="Material Request(s) of those Purchase Requests.")
    ref_departments = fields.Char(
        'Departments', compute='_compute_procurement_refs', store=True,
        help="Departments of those Material Requests: who the goods are for.")

    @api.depends('requisition_id.name', 'requisition_ids.name',
                 'requisition_id.material_request_ids.name', 'requisition_ids.material_request_ids.name',
                 'requisition_id.material_request_ids.department_id.name',
                 'requisition_ids.material_request_ids.department_id.name')
    def _compute_procurement_refs(self):
        for order in self:
            requisitions = order.requisition_id | order.requisition_ids
            order.ref_purchase_requests = _names(requisitions)
            order.ref_material_requests = _names(requisitions.material_request_ids)
            order.ref_departments = _names(requisitions.material_request_ids.department_id)

    def _material_requests_of_product(self, product):
        """The Material Requests whose lines of ``product`` are on this
        order's Purchase Requests (sudo: the receiver need not read them)."""
        requisitions = (self.requisition_id | self.requisition_ids).sudo()
        lines = requisitions.line_ids.filtered(lambda l: l.product_id == product)
        return lines.material_request_line_id.approval_id

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        Sequence = self.env['ir.sequence'].sudo()
        for order in orders.filtered(lambda o: not o.rfq_number):
            order.rfq_number = Sequence.with_company(order.company_id).next_by_code(RFQ_SEQUENCE)
        return orders

    @api.depends('name', 'partner_ref', 'amount_total', 'currency_id', 'rfq_number')
    @api.depends_context('show_total_amount')
    def _compute_display_name(self):
        # an RFQ is named "/" until it is confirmed: it shows its RFQ Number instead
        super()._compute_display_name()
        for order in self:
            if order.name == '/' and order.rfq_number and (order.display_name or '').startswith('/'):
                order.display_name = order.rfq_number + order.display_name[1:]

    @api.model
    def _backfill_rfq_number(self):
        """Data hook (idempotent): RFQs / Purchase Orders created before the RFQ
        Number get one, in the order they were created."""
        Sequence = self.env['ir.sequence'].sudo()
        for order in self.sudo().with_context(active_test=False).search([('rfq_number', '=', False)], order='id'):
            order.rfq_number = Sequence.with_company(order.company_id).next_by_code(RFQ_SEQUENCE)


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    ref_material_requests = fields.Char('Material Requests', compute='_compute_procurement_refs', compute_sudo=True,
                                        search='_search_ref_material_requests')
    ref_departments = fields.Char('Departments', compute='_compute_procurement_refs', compute_sudo=True,
                                  search='_search_ref_departments',
                                  help='Departments of its Material Requests: who the goods are for.')
    ref_purchase_requests = fields.Char('Purchase Requests', compute='_compute_procurement_refs', compute_sudo=True)
    ref_rfq_number = fields.Char('RFQ Number', compute='_compute_procurement_refs', compute_sudo=True)
    ref_purchase_order = fields.Char('Purchase Order', compute='_compute_procurement_refs', compute_sudo=True)

    @api.depends('purchase_id', 'material_request_id')
    def _compute_procurement_refs(self):
        for picking in self:
            order = picking.purchase_id
            picking.ref_purchase_order = order.name if order and order.name != '/' else False
            picking.ref_rfq_number = order.rfq_number or False
            picking.ref_purchase_requests = order.ref_purchase_requests or False
            # a receipt: the Material Requests of its order; an internal
            # transfer of a Material Request: that request
            picking.ref_material_requests = order.ref_material_requests or picking.material_request_id.name or False
            picking.ref_departments = order.ref_departments or picking.material_request_id.department_id.name or False

    @api.model
    def _search_ref(self, request_field, order_field, operator, value):
        if operator in expression.NEGATIVE_TERM_OPERATORS:
            positive = expression.TERM_OPERATORS_NEGATION[operator]
            return ['!'] + self._search_ref(request_field, order_field, positive, value)
        return ['|', ('material_request_id.%s' % request_field, operator, value),
                ('purchase_id.%s' % order_field, operator, value)]

    def _search_ref_material_requests(self, operator, value):
        return self._search_ref('name', 'ref_material_requests', operator, value)

    def _search_ref_departments(self, operator, value):
        return self._search_ref('department_id.name', 'ref_departments', operator, value)


class StockMove(models.Model):
    _inherit = 'stock.move'

    # per line: a receipt may bring goods of several Material Requests
    ref_material_requests = fields.Char('Material Requests', compute='_compute_procurement_refs', compute_sudo=True,
                                        help='Material Requests this product was bought for.')
    ref_departments = fields.Char('Departments', compute='_compute_procurement_refs', compute_sudo=True,
                                  help='Departments of those Material Requests: who the goods are for.')

    @api.depends('purchase_line_id', 'picking_id.material_request_id', 'product_id')
    def _compute_procurement_refs(self):
        for move in self:
            order = move.purchase_line_id.order_id
            requests = order._material_requests_of_product(move.product_id) if order else self.env['material.request']
            requests = requests or move.picking_id.material_request_id
            move.ref_material_requests = _names(requests)
            move.ref_departments = _names(requests.department_id)
