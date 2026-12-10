from odoo.tests import TransactionCase, tagged

from odoo.addons.bn_medical_equipment.models.medical_equipment import _equipment_donee_domain


@tagged('post_install', '-at_install')
class TestEquipmentDoneeDomain(TransactionCase):
    """The Donee picker of Medical Equipment offers registered donees tagged
    Medical Equipment only (not the "Medical" patients of the Medical POS)."""

    def test_existing_donee_gets_medical_equipment_tag(self):
        Partner = self.env['res.partner']
        donee_tag = self.env.ref('bn_profile_management.donee_partner_category')
        existing = Partner.create({
            'name': 'Existing ME Donee',
            'category_id': [(6, 0, donee_tag.ids)],
        })
        request = self.env['medical.equipment'].create({'donee_id': existing.id})
        medical_tag = self.env.ref('bn_profile_management.medical_partner_category')
        self.assertIn(medical_tag, existing.category_id)
        self.assertEqual(request.donee_id, existing)

    def test_tag_added_by_equipment_user_on_registered_donee(self):
        """An equipment user who cannot edit contacts picks a Registered donee (from the
        record search): the request saves and the donee gets the Medical Equipment tag,
        keeping its other tags."""
        ref = self.env.ref
        donee_tag = ref('bn_profile_management.donee_partner_category')
        welfare_tag = ref('bn_profile_management.welfare_partner_category')
        medical_tag = ref('bn_profile_management.medical_partner_category')
        donee = self.env['res.partner'].create({
            'name': 'Registered Welfare Donee', 'category_id': [(6, 0, (donee_tag | welfare_tag).ids)]})
        donee.sudo()._profile_write({'state': 'register'})
        user = self.env['res.users'].create({
            'name': 'ME Clerk', 'login': 'me_clerk_tag', 'all_nodes': True,
            'groups_id': [(6, 0, [ref('base.group_user').id,
                                  ref('bn_medical_equipment.medical_equipment_user_group').id])]})
        request = self.env['medical.equipment'].with_user(user).create({'donee_id': donee.id})
        self.assertEqual(request.donee_id, donee)
        self.assertEqual(donee.category_id, donee_tag | welfare_tag | medical_tag)
        self.assertEqual(donee.state, 'register')
        # choosing another donee later tags that one too
        other = self.env['res.partner'].create({'name': 'Second Donee', 'category_id': [(6, 0, donee_tag.ids)]})
        request.with_user(user).write({'donee_id': other.id})
        self.assertIn(medical_tag, other.category_id)

    def test_only_medical_equipment_donees(self):
        ref = lambda name: self.env.ref('bn_profile_management.%s_partner_category' % name)
        Partner = self.env['res.partner']

        def partner(name, *tags):
            return Partner.create({'name': name, 'category_id': [(6, 0, [ref(t).id for t in tags])]})
        equipment = partner('ME Donee', 'donee', 'medical')
        patient = partner('ME Patient', 'donee', 'medical_patient')
        welfare = partner('ME Welfare', 'donee', 'welfare')
        domain = _equipment_donee_domain(self.env['medical.equipment'])
        self.assertIn(('state', '=', 'register'), domain)
        # the tag part (registration is tested by bn_profile_management)
        tags = [leaf for leaf in domain if leaf[0] != 'state']
        found = Partner.search(tags + [('id', 'in', (equipment | patient | welfare).ids)])
        self.assertEqual(found, equipment)


@tagged('post_install', '-at_install')
class TestEquipmentLotsOnHand(TransactionCase):
    """A Medical Equipment line offers the serials on hand in the location the
    equipment is shipped from, not those of other locations."""

    def test_lots_of_the_source_location_only(self):
        product = self.env['product.product'].create({
            'name': 'ME Wheelchair', 'detailed_type': 'product', 'tracking': 'serial'})
        Location = self.env['stock.location']
        source = Location.create({'name': 'ME Source', 'usage': 'internal'})
        other = Location.create({'name': 'ME Other', 'usage': 'internal'})
        Lot = self.env['stock.lot']
        here = Lot.create({'name': 'ME-001', 'product_id': product.id, 'company_id': self.env.company.id})
        there = Lot.create({'name': 'ME-002', 'product_id': product.id, 'company_id': self.env.company.id})
        Quant = self.env['stock.quant']
        Quant._update_available_quantity(product, source, 1, lot_id=here)
        Quant._update_available_quantity(product, other, 1, lot_id=there)
        domain = self.env['medical.equipment.line']._lots_on_hand_domain(product, source)
        self.assertEqual(Lot.search(domain), here)
        here.lot_consume = True
        self.assertFalse(Lot.search(domain), 'a serial taken by another application is not offered')


@tagged('post_install', '-at_install')
class TestApproverReadsLines(TransactionCase):
    """The Approval 1 / Approval 2 groups (Medical Equipment, no Inventory rights) open a
    request: its lines show the serials and the quantity on hand."""

    def test_approver_reads_lines(self):
        ref = self.env.ref
        product = self.env['product.product'].create({
            'name': 'ME Bed', 'detailed_type': 'product', 'tracking': 'serial', 'is_medical_equipment': True})
        lot = self.env['stock.lot'].create({'name': 'ME-B1', 'product_id': product.id, 'company_id': self.env.company.id})
        category = self.env['medical.equipment.category'].create(
            {'name': 'ME Bed', 'product_id': product.id, 'security_deposit': 1000})
        donee = self.env['res.partner'].create({'name': 'ME Patient T'})
        request = self.env['medical.equipment'].create({'donee_id': donee.id, 'actual_amount': 1000, 'medical_equipment_line_ids': [
            (0, 0, {'medical_equipment_category_id': category.id, 'lot_ids': [(6, 0, lot.ids)]})]})
        for group in ('ceo_approval', 'cfo_approval', 'audit'):
            user = self.env['res.users'].create({'name': group, 'login': 'me_t_%s' % group, 'all_nodes': True, 'groups_id': [
                (6, 0, [ref('base.group_user').id, ref('bn_medical_equipment.medical_equipment_%s_group' % group).id])]})
            self.assertFalse(user.has_group('stock.group_stock_user'))
            self.env.invalidate_all()
            line = self.env['medical.equipment'].with_user(user).browse(request.id).web_read({
                'medical_equipment_line_ids': {'fields': {'on_hand_qty': {}, 'lot_ids': {'fields': {'display_name': {}}},
                                                         'allowed_lot_ids': {'fields': {'display_name': {}}}}}})[0]
            self.assertEqual(line['medical_equipment_line_ids'][0]['lot_ids'][0]['display_name'], 'ME-B1')


@tagged('post_install', '-at_install')
class TestApprovals(TransactionCase):
    """All medical equipment cases require Approval 1 and Approval 2."""

    def test_all_cases_require_double_approval(self):
        ref = self.env.ref
        product = self.env['product.product'].create({
            'name': 'ME Chair', 'detailed_type': 'product', 'tracking': 'serial', 'is_medical_equipment': True})
        category = self.env['medical.equipment.category'].create(
            {'name': 'ME Chair', 'product_id': product.id, 'security_deposit': 1000})
        donee = self.env['res.partner'].create({'name': 'ME Patient A'})

        def user(group):
            return self.env['res.users'].create({'name': group, 'login': 'me_a_%s' % group, 'all_nodes': True, 'groups_id': [
                (6, 0, [ref('base.group_user').id, ref('bn_medical_equipment.medical_equipment_%s_group' % group).id])]})
        ceo, cfo = user('ceo_approval'), user('cfo_approval')

        def request(amount):
            rec = self.env['medical.equipment'].create({'donee_id': donee.id, 'actual_amount': amount,
                'medical_equipment_line_ids': [(0, 0, {'medical_equipment_category_id': category.id})]})
            rec.write({'state': 'completed'})
            return rec
        full = request(1000)
        self.assertEqual(full.case_type, '100_percent')
        full.with_user(ceo).action_approval()
        self.assertEqual(full.state, 'ceo_approval', '100% waits for Approval 2')
        full.with_user(cfo).action_approval()
        self.assertEqual(full.state, 'cfo_approval', '100% waits for final approval')

        half = request(500)
        self.assertEqual(half.case_type, '50_percent')
        half.remarks_approval1 = half.remarks_approval2 = 'ok'
        half.with_user(ceo).action_approval()
        self.assertEqual(half.state, 'ceo_approval', 'waits for Approval 2')
        half.with_user(cfo).action_approval()
        self.assertEqual(half.state, 'cfo_approval')
