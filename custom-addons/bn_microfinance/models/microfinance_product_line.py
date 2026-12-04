from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

# the application's products can be changed while the officer prepares it, and
# by the HOD during approval; after that they are locked
EDITABLE_STATES = {'draft': 'bn_microfinance.microfinance_user_group',
                   'hod_approve': 'bn_microfinance.microfinance_hod_group'}


class MicrofinanceProductLine(models.Model):
    """A product given on a Microfinance application, with its quantity. Its
    Security Deposit and installment come from the scheme's product setup
    (loan.product.line) x the quantity; a donor's advance donation can fund it."""
    _name = 'microfinance.product.line'
    _description = 'Microfinance Product Line'
    _order = 'microfinance_id, sequence, id'

    microfinance_id = fields.Many2one('microfinance', string='Microfinance', required=True, index=True,
                                      ondelete='cascade')
    sequence = fields.Integer(default=10)
    state = fields.Selection(related='microfinance_id.state')
    currency_id = fields.Many2one(related='microfinance_id.currency_id')
    product_id = fields.Many2one('product.product', string='Product', required=True,
                                 domain="[('is_microfinance', '=', True), ('id', 'in', parent.product_domain)]")
    quantity = fields.Float('Quantity', default=1.0, required=True, digits='Product Unit of Measure')
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    combo_id = fields.Many2one('microfinance.combo', string='Combo', readonly=True,
                               help="The combo this line was filled from (it can be changed afterwards).")
    loan_product_line_id = fields.Many2one(
        'loan.product.line', string='Scheme Setup', compute='_compute_amounts', store=True,
        help="The product's setup on the application's scheme: its Security Deposit, installment and "
             "No. of Installments.")
    price_unit = fields.Monetary('Unit Price', compute='_compute_amounts', store=True)
    subtotal = fields.Monetary('Subtotal', compute='_compute_amounts', store=True)
    sd_amount = fields.Monetary('Security Deposit', compute='_compute_amounts', store=True)
    inst_amount = fields.Monetary('Installment', compute='_compute_amounts', store=True)
    on_hand_qty = fields.Float('On Hand', compute='_compute_on_hand_qty', digits='Product Unit of Measure',
                               help="On hand at the application's warehouse location (company-wide without one).")

    # a donor's advance donation funding this line (each line its own donor)
    advance_donation_id = fields.Many2one('advance.donation', string='Advance Donation', readonly=True, copy=False)
    advance_donation_amount = fields.Monetary('Contribution by Donor', readonly=True, copy=False)

    _sql_constraints = [
        ('quantity_positive', 'CHECK(quantity > 0)', 'The quantity of a product must be more than zero.'),
    ]

    @api.depends('product_id', 'quantity', 'product_id.lst_price', 'microfinance_id.microfinance_scheme_line_id',
                 'microfinance_id.microfinance_scheme_line_id.loan_product_line_ids.sd_amount',
                 'microfinance_id.microfinance_scheme_line_id.loan_product_line_ids.inst_amount')
    def _compute_amounts(self):
        for line in self:
            if line._amounts_locked():
                # approved past the HOD: a later change of the scheme setup or of the
                # product's price does not change the loan (its installments are set)
                for name in ('loan_product_line_id', 'price_unit', 'subtotal', 'sd_amount', 'inst_amount'):
                    line[name] = line[name]
                continue
            setup = line._scheme_setup()
            line.loan_product_line_id = setup
            line.price_unit = line.product_id.lst_price
            line.subtotal = line.price_unit * line.quantity
            line.sd_amount = setup.sd_amount * line.quantity
            line.inst_amount = setup.inst_amount * line.quantity

    def _amounts_locked(self):
        """Whether the line's amounts are kept as they are: its application is past
        the states its products are changed in."""
        self.ensure_one()
        return bool(self._origin.id) and bool(self.microfinance_id.state) \
            and self.microfinance_id.state not in EDITABLE_STATES

    def _scheme_setup(self):
        self.ensure_one()
        scheme_line = self.microfinance_id.microfinance_scheme_line_id
        if not scheme_line or not self.product_id:
            return self.env['loan.product.line']
        return scheme_line.loan_product_line_ids.filtered(lambda s: s.product_id == self.product_id)[:1]

    @api.depends('product_id', 'microfinance_id.warehouse_location_id')
    def _compute_on_hand_qty(self):
        for line in self:
            product = line.product_id.sudo()
            location = line.microfinance_id.warehouse_location_id
            if location:
                product = product.with_context(location=location.id)
            line.on_hand_qty = product.qty_available if line.product_id else 0.0

    # ------------------------------------------------------------------
    # Who changes the products, and when
    # ------------------------------------------------------------------
    def _check_editable(self, applications):
        if self.env.su:
            return
        for application in applications:
            group = EDITABLE_STATES.get(application.state)
            if not group:
                raise UserError(_('The products of %s can only be changed while it is in Draft (officer) or '
                                  'in HOD Approval (HOD).') % application.display_name)
            if not self.env.user.has_group(group):
                raise UserError(_('Only %(who)s can change the products of %(loan)s now.') % {
                    'who': _('the officer') if application.state == 'draft' else _('the HOD'),
                    'loan': application.display_name})

    @api.model_create_multi
    def create(self, vals_list):
        applications = self.env['microfinance'].browse([v['microfinance_id'] for v in vals_list if v.get('microfinance_id')])
        self._check_editable(applications)
        lines = super().create(vals_list)
        lines.microfinance_id._message_product_change(_('added'), lines)
        return lines

    def write(self, vals):
        if set(vals) - {'advance_donation_id', 'advance_donation_line_id', 'advance_donation_amount', 'sequence'}:
            self._check_editable(self.microfinance_id)
            if 'product_id' in vals or 'quantity' in vals:
                for line in self.filtered('advance_donation_id'):
                    if 'product_id' in vals and vals['product_id'] != line.product_id.id:
                        raise UserError(_('%s is funded by an advance donation: remove the donation first.')
                                        % line.product_id.display_name)
        old = {line: (line.product_id.display_name, line.quantity) for line in self}
        res = super().write(vals)
        if ('product_id' in vals or 'quantity' in vals) and not self.env.context.get('mf_migration'):
            for line, (product, quantity) in old.items():
                if line.state == 'draft':
                    continue   # prepared by the officer: logged once approval has started
                line.microfinance_id.message_post(body=_('Product line changed: %(old)s x %(oq)s → %(new)s x %(nq)s.') % {
                    'old': product, 'oq': quantity, 'new': line.product_id.display_name, 'nq': line.quantity})
        return res

    def unlink(self):
        self._check_editable(self.microfinance_id)
        funded = self.filtered('advance_donation_id')
        if funded:
            raise UserError(_('%s is funded by an advance donation: remove the donation first.')
                            % ', '.join(funded.mapped('product_id.display_name')))
        for application in self.microfinance_id:
            application._message_product_change(_('removed'), self.filtered(lambda l: l.microfinance_id == application))
        return super().unlink()

    @api.constrains('product_id', 'microfinance_id')
    def _check_unique_product(self):
        for line in self:
            twins = line.microfinance_id.product_line_ids.filtered(
                lambda l: l != line and l.product_id == line.product_id)
            if twins:
                raise ValidationError(_('%(product)s is already on %(loan)s: change the quantity of its line instead.') % {
                    'product': line.product_id.display_name, 'loan': line.microfinance_id.display_name})


class MicrofinanceCombo(models.Model):
    """A set of products given together under a scheme (e.g. Solar Kit: 2 plates,
    1 battery, 1 inverter). Choosing it on an application fills its product
    lines, which can then be varied; its price is always the sum of its items."""
    _name = 'microfinance.combo'
    _description = 'Microfinance Combo'
    _order = 'name'

    name = fields.Char('Combo', required=True)
    active = fields.Boolean(default=True)
    microfinance_scheme_line_id = fields.Many2one('microfinance.scheme.line', string='Scheme Line', required=True,
                                                  ondelete='cascade', index=True)
    line_ids = fields.One2many('microfinance.combo.line', 'combo_id', string='Products', copy=True)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    total_amount = fields.Monetary('Price (sum of its items)', compute='_compute_total_amount')
    # shown in the list of combos: the lines themselves are edited in the combo's form
    # (the same one2many as tags in the list and as a list in the form breaks the
    # scheme line dialog: "Missing token")
    product_summary = fields.Char('Products', compute='_compute_product_summary')

    @api.depends('line_ids.product_id', 'line_ids.quantity')
    def _compute_product_summary(self):
        for combo in self:
            combo.product_summary = ', '.join('%g × %s' % (line.quantity, line.product_id.display_name)
                                              for line in combo.line_ids if line.product_id)

    @api.depends('line_ids.product_id.lst_price', 'line_ids.quantity')
    def _compute_total_amount(self):
        for combo in self:
            combo.total_amount = sum(line.product_id.lst_price * line.quantity for line in combo.line_ids)

    @api.constrains('line_ids', 'microfinance_scheme_line_id')
    def _check_products_in_scheme(self):
        for combo in self:
            setup = combo.microfinance_scheme_line_id.loan_product_line_ids.mapped('product_id')
            missing = combo.line_ids.mapped('product_id') - setup
            if missing:
                raise ValidationError(_('%(combo)s: %(products)s are not set up on %(line)s (Security Deposit, '
                                        'installment). Add them to its products first.') % {
                    'combo': combo.name, 'products': ', '.join(missing.mapped('display_name')),
                    'line': combo.microfinance_scheme_line_id.display_name})

    def _line_vals(self):
        self.ensure_one()
        return [(0, 0, {'product_id': line.product_id.id, 'quantity': line.quantity, 'combo_id': self.id,
                        'sequence': line.sequence}) for line in self.line_ids]


class MicrofinanceComboLine(models.Model):
    _name = 'microfinance.combo.line'
    _description = 'Microfinance Combo Product'
    _order = 'combo_id, sequence, id'

    combo_id = fields.Many2one('microfinance.combo', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one('product.product', string='Product', required=True,
                                 domain=[('is_microfinance', '=', True)])
    quantity = fields.Float('Quantity', default=1.0, required=True, digits='Product Unit of Measure')

    _sql_constraints = [
        ('quantity_positive', 'CHECK(quantity > 0)', 'The quantity of a product must be more than zero.'),
    ]
