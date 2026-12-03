from odoo import api, models


class RiderShiftNode(models.Model):
    _name = 'rider.shift'
    _inherit = ['rider.shift', 'node.document.mixin']

    @api.model
    def _node_sources(self):
        return super()._node_sources() + ['rider_id']


class RiderScheduleDayNode(models.Model):
    _name = 'rider.schedule.day'
    _inherit = ['rider.schedule.day', 'node.document.mixin']

    @api.model
    def _node_sources(self):
        # the Branch / Site of its shift (its rider) before a Zone / City
        return super()._node_sources() + ['rider_shift_id', 'zone_id', 'city_id']


class RiderCollectionNode(models.Model):
    """A collection belongs to its box: the Branch / Site of the box's
    registration, before the POS it was paid at."""
    _inherit = 'rider.collection'
    # its rider is filtered in the picker but not checked on save: collections are
    # made at the POS from the key issuance, whose rider was checked when issued

    @api.model
    def _node_sources(self):
        return ['donation_box_registration_installation_id'] + super()._node_sources()


BOX_SOURCES = ['donation_box_registration_installation_id', 'donation_box_request_id', 'key_id']


class KeyIssuanceBoxNode(models.Model):
    """The POS added here (key issued / returned at a POS) comes after the box:
    an issuance belongs to the Branch / Site of the box its key opens."""
    _inherit = 'key.issuance'

    @api.model
    def _node_sources(self):
        return BOX_SOURCES + [path for path in super()._node_sources() if path not in BOX_SOURCES]
