from odoo import api, models


class KeyBunchNode(models.Model):
    _name = 'key.bunch'
    _inherit = ['key.bunch', 'node.document.mixin']

    @api.model
    def _node_sources(self):
        return super()._node_sources() + ['zone_id', 'city_id']


class KeyIssuanceNode(models.Model):
    _name = 'key.issuance'
    _inherit = ['key.issuance', 'node.document.mixin']

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['rider_id']

    @api.model
    def _node_sources(self):
        # the Branch / Site of the box the key opens, before the POS and a Zone / City
        return (['donation_box_registration_installation_id', 'donation_box_request_id', 'key_id']
                + super()._node_sources() + ['zone_id', 'city_id'])


class KeyNode(models.Model):
    _name = 'key'
    _inherit = ['key', 'node.document.mixin']

    @api.model
    def _node_sources(self):
        # the Branch / Site of its box (registration, request), else of its bunch
        return super()._node_sources() + ['donation_box_registration_installation_id', 'donation_box_request_id',
                                          'key_bunch_id']
