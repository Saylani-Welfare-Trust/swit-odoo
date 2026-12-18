from odoo.tests import TransactionCase, tagged

from ..models.special_records import special_record


@tagged('post_install', '-at_install')
class TestSpecialRecords(TransactionCase):
    """Counterfeit / Foreign Currency donors and riders: found by name once,
    then kept under an xml id (a rename no longer loses them)."""

    def test_donor_found_once_then_by_xml_id(self):
        self.env['ir.model.data'].search([('module', '=', 'bn_rider_shift'), ('name', '=', 'counterfeit_donor')]).unlink()
        donor = self.env['res.partner'].create({'name': 'Counterfeit Donor RT'})
        Partner = self.env['res.partner']
        found = special_record(self.env, 'counterfeit_donor')
        expected = Partner.search([('name', 'ilike', 'Counterfeit')], order='id', limit=1)
        self.assertEqual(found, expected)
        found.name = 'Fake notes donor'
        self.assertEqual(special_record(self.env, 'counterfeit_donor'), found, 'kept after a rename')
        self.assertTrue(donor.exists())

    def test_rider_created_when_missing(self):
        self.env['ir.model.data'].search([('module', '=', 'bn_rider_shift'), ('name', '=', 'foreign_currency_rider')]).unlink()
        self.env['hr.employee'].search([('name', '=', 'Foreign Currency')]).write({'name': 'Old FC rider'})
        rider = special_record(self.env, 'foreign_currency_rider')
        self.assertEqual(rider.name, 'Foreign Currency')
        self.assertEqual(special_record(self.env, 'foreign_currency_rider'), rider, 'not created twice')
        data = self.env['ir.model.data'].search([('module', '=', 'bn_rider_shift'), ('name', '=', 'foreign_currency_rider')])
        self.assertTrue(data.noupdate, 'kept by module updates')

    def test_missing_donor_stays_empty(self):
        self.env['ir.model.data'].search([('module', '=', 'bn_rider_shift'), ('name', '=', 'foreign_currency_donor')]).unlink()
        self.env['res.partner'].search([('name', 'ilike', 'Foreign Currency Donor')]).write({'name': 'FX donor old'})
        self.assertFalse(special_record(self.env, 'foreign_currency_donor'))

    def test_created_again_after_a_rollback(self):
        """create() writes resource_id into the values it gets: the shared
        defaults must stay untouched, or a later create reuses a dead id."""
        from ..models.special_records import SPECIAL
        Data = self.env['ir.model.data']
        for _round in range(2):
            with self.env.cr.savepoint(flush=False) as sp:
                Data.search([('module', '=', 'bn_rider_shift'), ('name', '=', 'counterfeit_rider')]).unlink()
                self.env['hr.employee'].search([('name', '=', 'Counterfeit')]).write({'name': 'Old CF rider'})
                rider = special_record(self.env, 'counterfeit_rider')
                self.assertEqual(rider.name, 'Counterfeit')
                sp.rollback()
            self.env.invalidate_all()
        self.assertEqual(SPECIAL['counterfeit_rider'][2], {'name': 'Counterfeit'})
