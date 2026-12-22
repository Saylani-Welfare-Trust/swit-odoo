from odoo import models


class ProgramLocationMixin(models.AbstractModel):
    """Where a program document (Welfare, Sadqa e Jariya, Medical Equipment,
    Direct Deposit, Donation Home Service...) delivers its goods from.

    The document never chooses a warehouse or a location: its delivery is made
    with the program's operation type of the branch warehouse holding the
    goods, from that type's default source. The storekeeper may change the
    Source Location on the transfer itself (the reservation follows it).

    The inheriting model sets ``_bn_location_program`` (the program of its
    operation type) and gives its branch, user and goods."""
    _name = 'bn.program.location.mixin'
    _description = 'Program delivery locations'

    _bn_location_program = None

    # --- what the inheriting model gives -------------------------------------
    def _bn_location_depends(self):
        """Fields the On Hand follows (branch, products, quantities)."""
        return []

    def _bn_location_branch(self):
        """The Branch / Site whose warehouses the goods come from."""
        self.ensure_one()
        return self.env['account.analytic.account']

    def _bn_location_user(self):
        self.ensure_one()
        return self.env.user

    def _bn_location_needs(self):
        """[(product, quantity)] the document delivers."""
        self.ensure_one()
        return []

    # --- use -------------------------------------------------------------------
    def _bn_route(self, needs=None):
        """(operation type, source, destination) of the delivery: the program's
        type of the branch warehouse holding the goods, its default locations."""
        self.ensure_one()
        return self.env['stock.warehouse']._program_route(
            self._bn_location_program, self._bn_location_needs() if needs is None else needs,
            branch=self._bn_location_branch(), user=self._bn_location_user())

    def _bn_on_hand(self, product):
        """On hand of ``product`` in all the branch's warehouses: the delivery
        leaves from the one holding it (the storekeeper may change the source)."""
        self.ensure_one()
        product = product.sudo()
        if not product or product.type != 'product':
            return 0.0
        branch = self._bn_location_branch()
        warehouses = self.env['stock.warehouse'].sudo()._branch_warehouses(branch) if branch else False
        if warehouses:
            return product.with_context(warehouse=warehouses.ids).qty_available
        return self.env['stock.warehouse']._on_hand_for_branch(product, branch)
