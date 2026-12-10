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

    def _node_place(self):
        """Where the box is: its Zone, else its City (Location tree accounts only)."""
        self.ensure_one()
        for place in (self.zone_id, self.city_id):
            if place and self._node_is_location_account(place):
                return place
        return self.env['account.analytic.account']

    @api.model
    def _node_within(self, node, place):
        """The Branch / Site lies in that Zone / City (or is it): the place is the
        node or one of its parents in the Location tree."""
        node = node.sudo()
        seen = set()
        while node and node.id not in seen:
            if node == place:
                return True
            seen.add(node.id)
            node = node.parent_id
        return False

    def _node_from_sources(self):
        # The request's Branch / Site only when it lies where the box is: an old
        # request issued from another warehouse (e.g. Head Office) must not move
        # a Hyderabad box out of Hyderabad. Otherwise the box's Zone, else City.
        node = super()._node_from_sources()
        place = self._node_place()
        if place and (not node or not self._node_within(node, place)):
            return place
        return node
