from odoo import models, api, fields


class ResPartner(models.Model):
    _inherit = 'res.partner'


    categories = fields.Char('Categories', compute="_compute_category_names", store=True, tracking=True)
    pos_offline_ref = fields.Char('POS Offline Reference', index='btree_not_null', copy=False, readonly=True,
                                  help="Given by the POS to a donor created while offline: the orders of that "
                                       "donor find the contact by it when they reach the server.")


    @api.depends('category_id')
    def _compute_category_names(self):
        for partner in self:
            partner.categories = ""

            if partner.category_id:
                partner.categories = ", ".join(partner.category_id.mapped("name"))

    @api.model
    def _bn_country_from_phone_code(self, code, current=False):
        """The country of a phone code sent by the POS donor form (it offers
        phone codes, not countries): the donor's own when it has that code, else
        the company's, else the one most contacts have, else the first one. Before, the code was taken as the id
        of a country (92: Guinea-Bissau instead of Pakistan)."""
        if isinstance(code, (list, tuple)):          # a (id, name) pair: already a country
            return self.env['res.country'].browse(code[0]).exists() if code else self.env['res.country']
        code = str(code or '').strip().lstrip('+')
        if not code.isdigit():
            return self.env['res.country']
        countries = self.env['res.country'].search([('phone_code', '=', int(code))])
        for preferred in (current, self.env.company.country_id):
            if preferred and preferred in countries:
                return preferred
        if len(countries) > 1:
            # a code of several countries (44, 1, 7 ...): the one most contacts have
            used = dict(self.sudo()._read_group([('country_code_id', 'in', countries.ids)],
                                                ['country_code_id'], ['__count']))
            if used:
                return max(countries, key=lambda country: (used.get(country, 0), -country.id))
        return countries[:1]

    @api.model
    def create_from_ui(self, partner):
        partner_id = partner.get('id') or False
        existing = self.browse(partner_id).exists() if partner_id else self.browse()
        if 'country_code_id' in partner:
            current = existing.country_code_id if existing and 'country_code_id' in existing._fields else False
            country = self._bn_country_from_phone_code(partner.get('country_code_id'), current)
            if country:
                partner['country_code_id'] = country.id
                partner['country_id'] = country.id
            else:
                # nothing chosen: a new donor gets the default (Pakistan), an existing one keeps its own
                partner.pop('country_code_id')

        # NOTE: bn_profile_management already depends on bn_pos_customization, so this
        # module cannot declare a dependency back on it (that would be circular). The
        # categories below are only assigned if bn_profile_management happens to be
        # installed; look them up defensively instead of a hard env.ref().
        donor_type = partner.pop('donor_type', None)
        donor_category = self.env.ref('bn_profile_management.donor_partner_category', raise_if_not_found=False)
        if donor_category:
            individual = self.env.ref('bn_profile_management.individual_partner_category', raise_if_not_found=False)
            corporate = self.env.ref('bn_profile_management.coorporate_institute_partner_category', raise_if_not_found=False)
            chosen = individual if donor_type == 'individual' else corporate if donor_type == 'coorporate' else False
            if existing:
                # an existing contact keeps its other tags (Donee, Microfinance ...); only
                # the donor type chosen on the form replaces the other donor type
                commands = [(4, donor_category.id)]
                if chosen:
                    commands.append((4, chosen.id))
                    other = corporate if chosen == individual else individual
                    if other and other in existing.category_id:
                        commands.append((3, other.id))
                partner['category_id'] = commands
            else:
                partner['category_id'] = [(6, 0, [donor_category.id] + ([chosen.id] if chosen else []))]

        return super(ResPartner, self).create_from_ui(partner)
