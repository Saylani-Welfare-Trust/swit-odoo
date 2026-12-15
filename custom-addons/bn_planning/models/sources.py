"""The programs that plan themselves.

Each program line keeps its plan line up to date when it is created, changed
or deleted, and when its document changes (approved, rejected...). Planning
holds these adapters, so the programs do not depend on Planning. The values
of a plan line come from the program line's _planning_values(): a list of
dicts (one per role), empty when the program line is not planned at all.
"""
from odoo import api, fields, models

# document fields whose change moves the plan lines of its program lines
PARENT_KEYS = {'state', 'order_type', 'delivery_date', 'donee_id', 'donor_id', 'product_id', 'product_amount',
               'warehouse_location_id', 'recovered_location_id', 'pos_config_id', 'pos_session_id',
               'microfinance_scheme_line_id', 'name', 'approved_date', 'node_id', 'warehouse_id'}


def _relevant(vals):
    """A write worth a sync: not only chatter / activity bookkeeping."""
    return any(not key.startswith(('message_', 'activity_', 'website_message')) for key in vals)


def _kind(env, product, cash_category=False):
    return 'cash' if cash_category else env['planning.line']._kind_of(product)


def _channel(kind, collection_point=None, payment_type=None):
    if payment_type == 'assigned_officer':
        return 'officer'
    if collection_point == 'bank':
        return 'bank'
    return 'branch' if kind == 'cash' else 'delivery'


def _existing_date(record, role='main'):
    """The date a plan line already has (programs that have no date of their own:
    the day they were approved)."""
    line = record.env['planning.line'].sudo().with_context(active_test=False).search(
        [('source_model', '=', record._name), ('source_id', '=', record.id), ('source_role', '=', role)], limit=1)
    return line.date


# ── statuses ──────────────────────────────────────────────────────────────
# applications of Welfare / Sadqa e Jariya: not planned in draft; tentative
# until approved; cancelled once rejected
APPLICATION_APPROVED = ('approve', 'recurring', 'disbursed')


def _application_line_status(app_state, line_state):
    if line_state in ('disbursed', 'collected'):
        return 'done'
    if line_state == 'return':
        return 'returned'
    if line_state == 'cancel' or app_state == 'reject':
        return 'cancelled'
    if app_state in APPLICATION_APPROVED:
        return 'planned'
    return 'tentative'


class PlanningSourceHooks(models.AbstractModel):
    """Helpers of the hooks below."""
    _name = 'planning.source.hooks'
    _description = 'Planning: program hooks'

    @api.model
    def _after_create(self, records):
        self.env['planning.line']._planning_sync(records)

    @api.model
    def _after_write(self, records, vals):
        if _relevant(vals):
            self.env['planning.line']._planning_sync(records)

    @api.model
    def _parent_after_write(self, records, vals):
        if set(vals) & PARENT_KEYS:
            self.env['planning.line']._planning_sync_parents(records)


# ── Welfare ───────────────────────────────────────────────────────────────
class WelfareLinePlanning(models.Model):
    _inherit = 'welfare.line'

    def _planning_values(self):
        self.ensure_one()
        app = self.welfare_id
        # recurring applications are planned from their recurring lines only
        if not app or app.state == 'draft' or app.order_type == 'recurring' or not self.collection_date:
            return []
        kind = _kind(self.env, self.product_id, self.disbursement_category_id.name == 'Cash')
        return [{
            'program': 'welfare', 'date': self.collection_date, 'source_node_id': self.node_id or app.node_id,
            'product_id': self.product_id, 'quantity': self.quantity, 'amount': self.total_amount,
            'kind': kind, 'status': _application_line_status(app.state, self.state),
            'payment_channel': _channel(kind, self.collection_point, self.payment_type),
            'partner_id': app.donee_id, 'source_name': '%s · %s' % (app.name, self.product_id.display_name or ''),
        }]

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['planning.source.hooks']._after_create(records)
        return records

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop(self._name, self.ids)
        return super().unlink()


class WelfareRecurringLinePlanning(models.Model):
    _inherit = 'welfare.recurring.line'

    def _planning_values(self):
        self.ensure_one()
        app = self.welfare_id
        if not app or not self.collection_date:
            return []
        kind = _kind(self.env, self.product_id, self.disbursement_category_id.name == 'Cash')
        return [{
            'program': 'welfare', 'date': self.collection_date, 'source_node_id': self.node_id or app.node_id,
            'product_id': self.product_id, 'quantity': self.quantity, 'amount': self.amount,
            'kind': kind, 'status': _application_line_status(app.state if app.state == 'reject' else 'recurring',
                                                             self.state),
            'payment_channel': _channel(kind, self.collection_point, self.payment_type),
            'partner_id': app.donee_id,
            'source_name': '%s · %s' % (app.name, self.collection_date.strftime('%b %Y')),
        }]

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['planning.source.hooks']._after_create(records)
        return records

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop(self._name, self.ids)
        return super().unlink()


class WelfarePlanning(models.Model):
    _inherit = 'welfare'

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._parent_after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop_parents(self)
        return super().unlink()


# ── Advance Donation ──────────────────────────────────────────────────────
class AdvanceDonationLinePlanning(models.Model):
    _inherit = 'advance.donation.lines'

    def _planning_values(self):
        self.ensure_one()
        donation = self.advance_donation_id
        if not donation or donation.state == 'draft':
            return []
        date = (self.date or self.disbursement_date
                or (donation.approved_date and donation.approved_date.date())
                or _existing_date(self) or fields.Date.context_today(self))
        if self.is_disbursed:
            status = 'done'
        elif donation.state == 'rejected':
            status = 'cancelled'
        elif donation.state == 'approved':
            status = 'planned'
        else:
            status = 'tentative'
        kind = _kind(self.env, self.product_id)
        return [{
            'program': 'advance_donation', 'date': date, 'source_node_id': donation.node_id,
            'product_id': self.product_id, 'quantity': self.quantity, 'amount': self.amount,
            'kind': kind, 'status': status, 'payment_channel': _channel(kind),
            'partner_id': donation.donor_id, 'source_name': '%s · %s' % (donation.name,
                                                                         self.product_id.display_name or ''),
        }]

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['planning.source.hooks']._after_create(records)
        return records

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop(self._name, self.ids)
        return super().unlink()


class AdvanceDonationPlanning(models.Model):
    _inherit = 'advance.donation'

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._parent_after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop_parents(self)
        return super().unlink()


# ── Sadqa e Jariya ────────────────────────────────────────────────────────
class SadqaJariyaLinePlanning(models.Model):
    _inherit = 'sadqa.jariya.line'

    def _planning_values(self):
        self.ensure_one()
        app = self.application_id
        if not app or app.state == 'draft' or app.order_type == 'recurring' or not self.collection_date:
            return []
        kind = _kind(self.env, self.product_id, self.disbursement_category_id.name == 'Cash')
        return [{
            'program': 'sadqa_jariya', 'date': self.collection_date, 'source_node_id': self.node_id or app.node_id,
            'product_id': self.product_id, 'quantity': self.quantity, 'amount': self.total_amount,
            'kind': kind, 'status': _application_line_status(app.state, self.state),
            'payment_channel': _channel(kind, self.collection_point),
            'partner_id': app.donee_id, 'source_name': '%s · %s' % (app.name, self.product_id.display_name or ''),
        }]

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['planning.source.hooks']._after_create(records)
        return records

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop(self._name, self.ids)
        return super().unlink()


class SadqaJariyaRecurringLinePlanning(models.Model):
    _inherit = 'sadqa.jariya.recurring.line'

    def _planning_values(self):
        self.ensure_one()
        app = self.application_id
        if not app or not self.collection_date:
            return []
        kind = _kind(self.env, self.product_id, self.disbursement_category_id.name == 'Cash')
        return [{
            'program': 'sadqa_jariya', 'date': self.collection_date, 'source_node_id': self.node_id or app.node_id,
            'product_id': self.product_id, 'quantity': self.quantity, 'amount': self.amount,
            'kind': kind, 'status': _application_line_status(app.state if app.state == 'reject' else 'recurring',
                                                             self.state),
            'payment_channel': _channel(kind, self.collection_point),
            'partner_id': app.donee_id,
            'source_name': '%s · %s' % (app.name, self.collection_date.strftime('%b %Y')),
        }]

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['planning.source.hooks']._after_create(records)
        return records

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop(self._name, self.ids)
        return super().unlink()


class SadqaJariyaPlanning(models.Model):
    _inherit = 'sadqa.jariya'

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._parent_after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop_parents(self)
        return super().unlink()


# ── Medical Equipment ─────────────────────────────────────────────────────
MEDICAL_TENTATIVE = ('completed', 'send_for_inquiry', 'inquiry', 'ceo_approval', 'cfo_approval')
MEDICAL_PLANNED = ('approved', 'sd_received', 'payment_received')
# deposit received from these on
MEDICAL_DEPOSIT_PLANNED = ('approved',)


class MedicalEquipmentLinePlanning(models.Model):
    _inherit = 'medical.equipment.line'

    def _planning_values(self):
        self.ensure_one()
        request = self.medical_equipment_id
        if not request or request.state == 'draft':
            return []
        state = request.state
        goods = ('tentative' if state in MEDICAL_TENTATIVE else 'planned' if state in MEDICAL_PLANNED else 'done')
        common = {'program': 'medical_equipment', 'source_node_id': request.node_id, 'partner_id': request.donee_id,
                  # the request's Ship From warehouse (its branch may run several)
                  'source_warehouse_id': request.warehouse_id,
                  'source_name': '%s · %s' % (request.name, self.product_id.display_name or '')}
        # no date of its own: the day the request is approved (kept afterwards)
        values = [dict(common, source_role='main', date=_existing_date(self) or fields.Date.context_today(self),
                       product_id=self.product_id, quantity=self.quantity,
                       amount=self.quantity * self.product_id.standard_price, kind='goods', status=goods,
                       payment_channel='delivery')]
        if self.security_deposit:
            deposit = ('tentative' if state in MEDICAL_TENTATIVE else 'planned' if state in MEDICAL_DEPOSIT_PLANNED
                       else 'done')
            values.append(dict(common, source_role='deposit', direction='in', kind='cash', status=deposit,
                               date=_existing_date(self, 'deposit') or fields.Date.context_today(self),
                               product_id=False, quantity=0.0, amount=self.security_deposit,
                               payment_channel='branch'))
        return values

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['planning.source.hooks']._after_create(records)
        return records

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop(self._name, self.ids)
        return super().unlink()


class MedicalEquipmentPlanning(models.Model):
    _inherit = 'medical.equipment'

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._parent_after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop_parents(self)
        return super().unlink()


# ── Microfinance ──────────────────────────────────────────────────────────
# Microfinance: approved, then waiting for delivery (asset) or for its bill to
# be paid (Treasury, cash); Done = delivered, instalments computed: the loan
# is being repaid (then In Recovery, Temp Recovered... while it is overdue)
MF_TENTATIVE = ('hod_approve', 'mem_approve')
MF_PLANNED = ('approve', 'wfd', 'treasury')
# nothing more will be received: rejected, asset taken back for good, written
# off, closed
MF_ENDED = ('reject', 'fully_recover', 'right_granted', 'close')


class MicrofinancePlanning(models.Model):
    _inherit = 'microfinance'

    def _planning_values(self):
        """The assets given, one plan line per product (the first keeps the
        'main' role it always had); a cash loan: its amount."""
        self.ensure_one()
        lines = self.product_line_ids.sorted(lambda l: (l.sequence, l.id))
        if self.state == 'draft' or not lines:
            return []
        state = self.state
        status = ('tentative' if state in MF_TENTATIVE else 'planned' if state in MF_PLANNED
                  else 'cancelled' if state == 'reject' else 'done')
        date = self.delivery_date or _existing_date(self) or fields.Date.context_today(self)
        common = {'program': 'microfinance', 'date': date, 'source_node_id': self.node_id, 'status': status,
                  'partner_id': self.donee_id}
        if self.asset_type == 'cash':
            return [dict(common, source_role='main', product_id=self.product_id, quantity=1.0,
                         amount=self.product_amount, kind='cash', payment_channel=_channel('cash'),
                         source_name='%s · %s' % (self.name, self.product_id.display_name or ''))]
        values = []
        for index, line in enumerate(lines):
            kind = _kind(self.env, line.product_id)
            values.append(dict(common, source_role='main' if index == 0 else 'product_%s' % line.id,
                               product_id=line.product_id, quantity=line.quantity, amount=line.subtotal,
                               kind=kind, payment_channel=_channel(kind),
                               source_name='%s · %s' % (self.name, line.product_id.display_name or '')))
        return values

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['planning.source.hooks']._after_create(records)
        return records

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._parent_after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop_parents(self)
        return super().unlink()


class MicrofinanceProductLinePlanning(models.Model):
    """The products of an application changed (added, quantity...): its plan
    lines follow."""
    _inherit = 'microfinance.product.line'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        self.env['planning.line']._planning_sync(lines.microfinance_id)
        return lines

    def write(self, vals):
        res = super().write(vals)
        if {'product_id', 'quantity', 'sequence'} & set(vals):
            self.env['planning.line']._planning_sync(self.microfinance_id)
        return res

    def unlink(self):
        applications = self.microfinance_id
        res = super().unlink()
        self.env['planning.line']._planning_sync(applications.exists())
        return res


class MicrofinanceLinePlanning(models.Model):
    _inherit = 'microfinance.line'

    def _planning_values(self):
        """An instalment (or security deposit) to receive: cash in."""
        self.ensure_one()
        loan = self.microfinance_id
        if not loan or loan.state == 'draft' or not self.due_date:
            return []
        if self.state == 'paid':
            status = 'done'
        elif loan.state in MF_ENDED:
            status = 'cancelled'
        elif loan.state in MF_TENTATIVE:
            status = 'tentative'
        else:
            status = 'planned'
        label = dict(self._fields['payment_type'].selection).get(self.payment_type) or 'Instalment'
        return [{
            'program': 'microfinance', 'date': self.due_date, 'source_node_id': loan.node_id,
            'direction': 'in', 'kind': 'cash', 'quantity': 0.0, 'amount': self.amount, 'status': status,
            'payment_channel': 'branch', 'partner_id': self.donee_id or loan.donee_id,
            'source_name': '%s · %s %s' % (loan.name, label, self.due_date.strftime('%d %b %Y')),
        }]

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['planning.source.hooks']._after_create(records)
        return records

    def write(self, vals):
        res = super().write(vals)
        self.env['planning.source.hooks']._after_write(self, vals)
        return res

    def unlink(self):
        self.env['planning.line']._planning_drop(self._name, self.ids)
        return super().unlink()
