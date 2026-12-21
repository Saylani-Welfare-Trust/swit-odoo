from odoo import _, api, fields, models


class MedicalPrescriptionRefer(models.TransientModel):
    """A popup, not fields of the prescription form: once referred, the user can't open the prescription
    anymore, and a form is read again when it is saved"""
    _name = 'medical.prescription.refer'
    _description = 'Refer Prescription'

    prescription_id = fields.Many2one('medical.prescription', 'Prescription', required=True, ondelete='cascade')
    partner_id = fields.Many2one(related='prescription_id.partner_id')
    company_id = fields.Many2one(related='prescription_id.company_id')
    current_doctor_id = fields.Many2one(related='prescription_id.doctor_id', string='Current Doctor')
    doctor_id = fields.Many2one(
        'medical.doctor', 'Refer To', required=True, ondelete='cascade',
        domain="[('id', '!=', current_doctor_id), '|', ('company_id', '=', False), ('company_id', '=', company_id)]")
    # as superuser: the user may not read the products of another doctor
    category_ids = fields.Many2many(
        'product.product', string="Doctor's Categories", compute='_compute_category_ids', compute_sudo=True)
    category_id = fields.Many2one(
        'product.product', 'Category', required=True, ondelete='cascade',
        compute='_compute_category_id', store=True, readonly=False, precompute=True, compute_sudo=True,
        domain="[('id', 'in', category_ids)]",
        help="What the patient is referred for: one of the products listed on the doctor in Master Setup > Doctors.")

    @api.depends('doctor_id')
    def _compute_category_ids(self):
        for wizard in self:
            wizard.category_ids = wizard.doctor_id.product_ids

    @api.depends('doctor_id')
    def _compute_category_id(self):
        """Chosen by the user, unless the doctor has only one"""
        for wizard in self:
            products = wizard.doctor_id.product_ids
            wizard.category_id = products if len(products) == 1 else False

    def action_refer(self):
        self.ensure_one()
        self.prescription_id._refer_to(self.doctor_id, self.category_id)
        # back to the list: the prescription isn't the user's anymore
        action = self.env['ir.actions.act_window']._for_xml_id('bn_medical_prescription.medical_prescription_action')
        action['target'] = 'main'
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'message': _("%(name)s was referred to %(doctor)s.",
                             name=self.prescription_id.sudo().name, doctor=self.doctor_id.name),
                'next': action,
            },
        }
