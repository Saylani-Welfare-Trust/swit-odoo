# -*- coding: utf-8 -*-
from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools.safe_eval import safe_eval


class _Names(dict):
    def __missing__(self, key):
        return False


def visible_buttons(record, user):
    """Labels of the header buttons ``user`` sees on the bill's form (groups
    and invisible applied, as the web client does)."""
    record = record.with_user(user)
    arch = record.get_views([(False, 'form')])['views']['form']['arch']
    header = etree.fromstring(arch).find('.//header')
    names = _Names()
    for name, field in record._fields.items():
        value = record.sudo()[name]
        names[name] = value.id if field.type == 'many2one' else (
            value.ids if field.type in ('one2many', 'many2many') else value)
    names.update({'context': {}, 'uid': user.id, 'parent': _Names()})
    return {button.get('string') for button in header.iter('button')
            if button.get('string') and not (button.get('invisible') and safe_eval(button.get('invisible'), names))}


@tagged('post_install', '-at_install')
class TestBillStates(TransactionCase):
    """A vendor bill of a Purchase Order is posted by Finance Confirm & Post
    only; its form shows the buttons of its state, no more, no less; a draft
    bill is deleted by a Purchase Administrator, nothing else is deleted."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendor = cls.env['res.partner'].create({'name': 'State Vendor'})
        cls.product = cls.env['product.product'].create({'name': 'State Product', 'detailed_type': 'consu',
                                                          'standard_price': 100})
        cls.order = cls.env['purchase.order'].create({
            'partner_id': cls.vendor.id,
            'order_line': [(0, 0, {'product_id': cls.product.id, 'product_qty': 2, 'price_unit': 100})],
        })
        cls.finance = new_test_user(cls.env, 'state_finance',
                                    groups='base.group_user,account.group_account_manager,'
                                           'bn_procurement_finance.group_finance')
        cls.purchase_admin = new_test_user(cls.env, 'state_purchase_admin',
                                           groups='base.group_user,purchase.group_purchase_manager')
        cls.purchase_user = new_test_user(cls.env, 'state_purchase_user',
                                          groups='base.group_user,purchase.group_purchase_user')
        # the product rule of bn_stock_location: users see their categories' products
        if 'allowed_product_category_ids' in cls.env['res.users']._fields:
            (cls.finance | cls.purchase_admin | cls.purchase_user).allowed_product_category_ids = cls.product.categ_id

    def _bill(self, purchase=True):
        line = {'product_id': self.product.id, 'quantity': 2, 'price_unit': 100, 'tax_ids': [(6, 0, [])]}
        if purchase:
            line['purchase_line_id'] = self.order.order_line.id
        return self.env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': self.vendor.id,
            'invoice_date': '2026-11-01', 'invoice_line_ids': [(0, 0, line)],
        })

    def _pay(self, bill):
        # a Purchase Order bill is paid in full (its amount cannot be changed)
        self.env['account.payment.register'].with_user(self.finance).with_context(
            active_model='account.move', active_ids=bill.ids).create({})._create_payments()

    # ── posting ───────────────────────────────────────────────────────────
    def test_po_bill_posted_only_by_finance(self):
        bill = self._bill()
        with self.assertRaisesRegex(UserError, 'Finance Confirm & Post'):
            bill.action_post()
        # "Post Entries" of the list (Odoo's wizard) as well
        wizard = self.env['validate.account.move'].with_context(
            active_model='account.move', active_ids=bill.ids).create({'force_post': True})
        with self.assertRaises(UserError):
            wizard.validate_move()
        self.assertEqual(bill.state, 'draft')
        bill.with_user(self.finance).action_finance_confirm_and_post()
        self.assertEqual(bill.state, 'posted')
        self.assertTrue(bill.forwarded_to_treasury)

    # ── several bills selected in the list ────────────────────────────────
    def test_confirm_entries_on_several_bills_posts_nothing(self):
        """The list's Action › Confirm Entries on several bills (how BILL/2026/12/0005
        was posted): refused while a Purchase Order bill is among them."""
        po_bills = self._bill() | self._bill()
        other = self._bill(purchase=False)
        wizard = self.env['validate.account.move'].with_context(
            active_model='account.move', active_ids=(po_bills | other).ids).create({'force_post': True})
        with self.assertRaisesRegex(UserError, 'Finance Confirm & Post'):
            wizard.validate_move()
        self.assertEqual(set((po_bills | other).mapped('state')), {'draft'})
        self.assertFalse(any(po_bills.mapped('finance_confirmed')))

    def test_finance_confirms_several_bills_from_the_list(self):
        bills = self._bill() | self._bill()
        done = self._bill()
        done.with_user(self.finance).action_finance_confirm_and_post()
        program = self._bill(purchase=False)  # posted by its program (Welfare, Sadqa e Jariya)
        program.action_post()
        result = (bills | done | program).with_user(self.finance).action_finance_confirm_and_post_selected()
        self.assertFalse(program.finance_confirmed, 'a program bill is not confirmed by Finance')
        self.assertEqual(set(bills.mapped('state')), {'posted'})
        self.assertTrue(all(bills.mapped('finance_confirmed')) and all(bills.mapped('forwarded_to_treasury')))
        self.assertIn('2 bill(s) confirmed', result['params']['message'])
        self.assertIn('2 selected bill(s) left', result['params']['message'])

    def test_posted_program_bill_is_not_finance_confirmed(self):
        bill = self._bill(purchase=False)
        bill.action_post()
        with self.assertRaisesRegex(UserError, 'nothing to confirm'):
            bill.with_user(self.finance).action_finance_confirm_and_post()

    def test_several_bills_one_cannot_be_posted(self):
        good, bad = self._bill(), self._bill()
        bad.invoice_date = False
        with self.assertRaisesRegex(UserError, 'No bill was confirmed'):
            (good | bad).with_user(self.finance).action_finance_confirm_and_post_selected()

    def test_several_bills_finance_only(self):
        bills = self._bill() | self._bill()
        with self.assertRaises(Exception):
            bills.with_user(self.purchase_admin).action_finance_confirm_and_post_selected()
        self.assertEqual(set(bills.mapped('state')), {'draft'})

    def test_other_vendor_bills_post_as_before(self):
        bill = self._bill(purchase=False)
        bill.action_post()
        self.assertEqual(bill.state, 'posted')

    def test_reset_to_draft_withdraws_the_confirmation(self):
        bill = self._bill()
        bill.with_user(self.finance).action_finance_confirm_and_post()
        bill.button_draft()
        self.assertFalse(bill.finance_confirmed or bill.forwarded_to_treasury)
        self.assertIn('Finance Confirm & Post', visible_buttons(bill, self.finance))
        bill.with_user(self.finance).action_finance_confirm_and_post()
        self.assertEqual(bill.state, 'posted')

    def test_paid_bill_is_not_reset(self):
        bill = self._bill()
        bill.with_user(self.finance).action_finance_confirm_and_post()
        self._pay(bill)
        self.assertIn(bill.payment_state, ('in_payment', 'paid'))
        with self.assertRaisesRegex(UserError, 'paid'):
            bill.button_draft()

    # ── buttons per state ─────────────────────────────────────────────────
    def test_buttons_of_each_state(self):
        bill = self._bill()
        draft = visible_buttons(bill, self.finance)
        self.assertIn('Finance Confirm & Post', draft)
        self.assertNotIn('Finance Confirm', draft)
        self.assertNotIn('Confirm', draft, "Odoo's Confirm would post without Finance")
        self.assertFalse({'Register Payment', 'Credit Note', 'Reset to Draft'} & draft)

        bill.with_user(self.finance).action_finance_confirm_and_post()
        posted = visible_buttons(bill, self.finance)
        self.assertTrue({'Register Payment', 'Credit Note', 'Reset to Draft'} <= posted)
        self.assertFalse({'Finance Confirm & Post', 'Finance Confirm', 'Confirm', 'Cancel'} & posted)

        self._pay(bill)
        paid = visible_buttons(bill, self.finance)
        self.assertFalse({'Register Payment', 'Reset to Draft', 'Finance Confirm & Post', 'Finance Confirm'} & paid)

    def test_buttons_of_a_bill_posted_without_finance(self):
        """A Purchase Order bill posted before this rule (as BILL/2026/12/0005):
        Finance Confirm, not Finance Confirm & Post; no Register Payment yet."""
        bill = self._bill()
        bill.finance_confirmed = True
        bill.action_post()
        bill.finance_confirmed = False
        buttons = visible_buttons(bill, self.finance)
        self.assertIn('Finance Confirm', buttons)
        self.assertFalse({'Finance Confirm & Post', 'Register Payment'} & buttons)
        bill.with_user(self.finance).action_finance_confirm_and_post()
        buttons = visible_buttons(bill, self.finance)
        self.assertIn('Register Payment', buttons)
        self.assertNotIn('Finance Confirm', buttons)

    def test_cancelled_bill(self):
        bill = self._bill()
        bill.button_cancel()
        buttons = visible_buttons(bill, self.finance)
        self.assertIn('Reset to Draft', buttons)
        self.assertFalse({'Finance Confirm & Post', 'Finance Confirm', 'Register Payment', 'Credit Note'} & buttons)

    def test_posted_program_bill_has_no_finance_button(self):
        """A bill posted by a program (Welfare, Sadqa e Jariya), not a Purchase Order bill."""
        bill = self._bill(purchase=False)
        bill.action_post()
        buttons = visible_buttons(bill, self.finance)
        self.assertFalse({'Finance Confirm & Post', 'Finance Confirm'} & buttons)
        self.assertIn('Register Payment', buttons)

    # ── delete ────────────────────────────────────────────────────────────
    def test_purchase_admin_deletes_a_draft_bill(self):
        bill = self._bill()
        bill.with_user(self.purchase_admin).unlink()
        self.assertFalse(bill.exists())

    def test_purchase_user_cannot_delete(self):
        bill = self._bill()
        with self.assertRaisesRegex(UserError, 'Purchase Administrator'):
            bill.with_user(self.purchase_user).unlink()
        self.assertTrue(bill.exists())

    def test_only_a_draft_bill_is_deleted(self):
        bill = self._bill()
        bill.with_user(self.finance).action_finance_confirm_and_post()
        with self.assertRaisesRegex(UserError, 'Only a draft vendor bill'):
            bill.with_user(self.purchase_admin).unlink()
        cancelled = self._bill()
        cancelled.button_cancel()
        with self.assertRaisesRegex(UserError, 'Only a draft vendor bill'):
            cancelled.with_user(self.purchase_admin).unlink()
