from odoo import api, models


class DonationBoxRequestNode(models.Model):
    _name = 'donation.box.request'
    _inherit = ['donation.box.request', 'node.document.mixin']

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['rider_id']

    @api.model
    def _node_sources(self):
        return super()._node_sources() + ['warehouse_id', 'source_location_id', 'destination_location_id']


class DonationBoxComplainCenterNode(models.Model):
    _name = 'donation.box.complain.center'
    _inherit = ['donation.box.complain.center', 'node.document.mixin']

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['rider_id', 'complain_officer_id']

    @api.model
    def _node_sources(self):
        # the Branch / Site of its box (its request), a Zone / City only without one
        return super()._node_sources() + ['donation_box_registration_installation_id', 'donation_box_request_id',
                                          'zone_id', 'city_id']


class DonationBoxInstallationNode(models.Model):
    _name = 'donation.box.registration.installation'
    _inherit = ['donation.box.registration.installation', 'node.document.mixin']

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['installer_id']

    @api.model
    def _node_sources(self):
        # the Branch / Site of its request (kept in step with it); a Zone / City
        # only for a box registered without a request
        return super()._node_sources() + ['donation_box_request_id', 'zone_id', 'city_id']
