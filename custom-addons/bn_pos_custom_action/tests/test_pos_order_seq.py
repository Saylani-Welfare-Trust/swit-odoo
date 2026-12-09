from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPosOrderSeq(TransactionCase):
    """Receipt numbers (pos_order_seq) are given by the server: one sequence
    per Branch and counter, never twice the same number, restarting every year."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        plan = cls.env['account.analytic.plan'].create({'name': 'Seq Locations'})
        cls.branch = cls.env['account.analytic.account'].create(
            {'name': 'Seq Branch', 'code': 'SQB', 'plan_id': plan.id})

    def _session(self, name, counter):
        config = self.env['pos.config'].create(
            {'name': name, 'counter': counter, 'analytic_account_id': self.branch.id})
        return self.env['pos.session'].create({'config_id': config.id, 'user_id': self.env.uid})

    def _order(self, session, date, seq=False):
        return self.env['pos.order'].create({
            'session_id': session.id, 'date_order': date, 'pos_order_seq': seq,
            'amount_tax': 0, 'amount_total': 0, 'amount_paid': 0, 'amount_return': 0})

    def _numbers(self, orders):
        orders._assign_pos_order_seq()
        return [o.pos_order_seq for o in orders]

    def test_counter_numbers_are_unique(self):
        # two POS screens of the same Branch and counter share one sequence
        screen_1, screen_2 = self._session('Seq C1 A', 1), self._session('Seq C1 B', 1)
        orders = (self._order(screen_1, '2026-03-01 08:00:00') | self._order(screen_2, '2026-03-01 08:00:00')
                  | self._order(screen_1, '2026-03-02 08:00:00'))
        self.assertEqual(self._numbers(orders), ['1', '2', '3'])
        # a number once given is kept
        self.assertEqual(self._numbers(orders), ['1', '2', '3'])

    def test_each_counter_has_its_own_numbers(self):
        c1, c2 = self._session('Seq C1', 1), self._session('Seq C2', 2)
        orders = self._order(c1, '2026-03-01 08:00:00') | self._order(c2, '2026-03-01 08:00:00')
        self.assertEqual(self._numbers(orders), ['1', '1'])

    def test_new_year_restarts_at_one(self):
        session = self._session('Seq Year', 3)
        orders = (self._order(session, '2026-12-30 08:00:00') | self._order(session, '2026-12-30 09:00:00')
                  | self._order(session, '2027-01-02 08:00:00'))
        self.assertEqual(self._numbers(orders), ['1', '2', '1'])

    def test_continues_after_numbers_already_printed(self):
        """The year the server starts numbering, it goes on after the numbers
        the POS screens already printed that year."""
        session = self._session('Seq Old', 4)
        self._order(session, '2026-02-01 08:00:00', seq='40')
        self._order(session, '2025-06-01 08:00:00', seq='90')  # another year: not counted
        self.assertEqual(self._numbers(self._order(session, '2026-03-01 08:00:00')), ['41'])

    def test_paid_order_made_or_written_without_number(self):
        """However an order becomes paid or posted (an import, a direct write),
        it gets its number: no Source Document ending in 0000."""
        session = self._session('Seq Import', 1)
        imported = self.env['pos.order'].create({
            'session_id': session.id, 'date_order': '2026-01-05 09:00:00', 'state': 'done',
            'source_document': 'SQB-C1-2026-0000',
            'amount_tax': 0, 'amount_total': 0, 'amount_paid': 0, 'amount_return': 0})
        self.assertTrue(imported.pos_order_seq)
        self.assertEqual(imported.source_document, 'SQB-C1-2026-%s' % imported.pos_order_seq)
        order = self._order(session, '2026-01-06 09:00:00')
        self.assertFalse(order.pos_order_seq)
        order.write({'state': 'paid'})
        self.assertTrue(order.pos_order_seq)

    def test_daily_job_numbers_orders_written_in_the_database(self):
        """Orders put straight into the database, paid, without a number and with
        a 0000 DN # (also one made with another branch code or counter): the daily
        job and the upgrade number them, oldest first, and correct their DN #."""
        session = self._session('Seq SQL', 1)
        first, second = self._order(session, '2026-02-01 09:00:00'), self._order(session, '2026-02-02 09:00:00')
        self.env.cr.execute("UPDATE pos_order SET state = 'done', source_document = %s WHERE id = %s",
                            ['ZMC-C1-2026-0000', first.id])
        self.env.cr.execute("UPDATE pos_order SET state = 'done', source_document = %s WHERE id = %s",
                            ['SQB-C1-2026-0000', second.id])
        # a program order keeps the request it was made for
        program = self._order(session, '2026-02-03 09:00:00')
        self.env.cr.execute("UPDATE pos_order SET state = 'done', source_document = 'WEL/0007' WHERE id = %s",
                            [program.id])
        self.env['pos.order'].invalidate_model()
        self.env['pos.order']._cron_number_paid_orders()
        self.assertEqual([first.pos_order_seq, second.pos_order_seq], ['1', '2'])
        self.assertEqual(first.source_document, 'SQB-C1-2026-1')
        self.assertEqual(second.source_document, 'SQB-C1-2026-2')
        self.assertEqual((program.pos_order_seq, program.source_document), ('3', 'WEL/0007'))
        # nothing left to do the next day
        self.assertFalse(self.env['pos.order']._fill_missing_pos_order_seq())
        self.assertFalse(self.env['pos.order']._repair_dn_placeholders())
