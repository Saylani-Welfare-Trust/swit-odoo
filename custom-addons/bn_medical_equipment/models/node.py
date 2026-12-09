from odoo import api, fields, models


class MedicalSecurityDepositNode(models.Model):
    """Paid at a POS: that POS's Branch / Site; else that of its equipment application."""
    _inherit = 'medical.security.deposit'

    @api.model
    def _node_sources(self):
        return super()._node_sources() + ['medical_equipment_id']


class MedicalEquipmentNode(models.Model):
    _inherit = 'medical.equipment'

    # The branch that serves the donee: its cashiers take the security
    # deposit and settle the request at their POS (their record rules show
    # them only their Branch / Site's requests, online and offline). Chosen
    # on the request, by default the creator's own branch, so a request made
    # at Head Office (a user of several branches) is not left without one.
    service_node_id = fields.Many2one(
        'account.analytic.account', string='Served at (Branch / Site)', tracking=True, copy=False,
        default=lambda self: self.env.user._default_node(),
        domain="[('id', 'in', allowed_service_node_ids)]",
        help="The branch whose POS takes the security deposit and settles this request.")
    allowed_service_node_ids = fields.Many2many(
        'account.analytic.account', compute='_compute_allowed_service_node_ids')

    @api.depends_context('uid')
    def _compute_allowed_service_node_ids(self):
        nodes = self.env.user.node_scope_ids
        for request in self:
            request.allowed_service_node_ids = nodes | request.service_node_id

    @api.model
    def _node_sources(self):
        # the branch chosen on the request comes first
        return ['service_node_id'] + super()._node_sources()

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['employee_id']
