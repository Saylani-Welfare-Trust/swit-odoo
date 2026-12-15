from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestNewFormLocationChoices(TransactionCase):
    """A new form gets its location choices (the dropdown was empty: the
    choices were never sent to a new form)."""

    def _choices(self, model, field, location_field):
        # as the form asks: with its location field (the choices depend on it)
        spec = {field: {}, location_field: {}}
        commands = self.env[model].onchange({}, [], spec)['value'].get(field) or []
        return [command[1] for command in commands if command[0] == 4] or [
            id_ for command in commands if command[0] == 6 for id_ in command[2]]

    def test_donation_in_kind(self):
        self.env['stock.warehouse'].create({'name': 'DIN Choice WH', 'code': 'DCW'})
        choices = self._choices('donation.in.kind', 'allowed_location_ids', 'location_id')
        self.assertTrue(choices, 'sent to the new form')
        stocks = self.env['stock.warehouse'].search([]).lot_stock_id
        self.assertTrue(set(stocks.ids) & set(choices))

    def test_microfinance(self):
        if 'microfinance' not in self.env:
            return
        self.env['stock.warehouse'].create({'name': 'MF Choice WH', 'code': 'MCW'})
        self.assertTrue(self._choices('microfinance', 'allowed_warehouse_location_ids', 'warehouse_location_id'))
