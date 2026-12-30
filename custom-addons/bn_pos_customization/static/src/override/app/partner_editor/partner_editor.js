/** @odoo-module */

import { _t } from "@web/core/l10n/translation";
import { PartnerDetailsEdit } from "@point_of_sale/app/screens/partner_list/partner_editor/partner_editor";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { isConnectionLost, localDuplicates } from "@bn_pos_customization/offline/offline_partner";

patch(PartnerDetailsEdit.prototype, {
    async loadCountries() {
        // the POS loads the countries with their phone code: no server call (works offline)
        const loaded = (this.pos.countries || []).filter((country) => country.phone_code !== undefined);
        if (loaded.length) {
            this.countries.list = loaded;
            return;
        }
        try {
            this.countries.list = await this.orm.searchRead("res.country", [], ["id", "name", "phone_code"]);
        } catch (error) {
            this.countries.list = this.pos.countries || [];
        }
    },

    setup() {
        super.setup(...arguments);

        this.orm = useService("orm");

        // an existing donor starts with its own values (they were cleared on save:
        // the CNIC emptied, the donor type taken as Corporate, the phone code lost)
        const partner = this.props.partner || {};
        const tags = (partner.categories || "").split(",").map((tag) => tag.trim());
        this.changes.donor_type = !partner.id ? ""
            : tags.includes("Coorporate / Institute") ? "coorporate"
            : tags.includes("Individual") ? "individual" : "";
        this.changes.cnic_no = partner.cnic_no || "";
        // the phone code of the donor's country (the list offers phone codes)
        const code = partner.country_code_id
            ? (this.pos.countries || []).find((country) => country.id === partner.country_code_id[0])
            : false;
        this.changes.country_code_id = code && code.phone_code ? String(code.phone_code) : "";

        this.countries = useState({ list: [] });

        // Load countries from Odoo
        this.loadCountries();

        this.partnerDetailsFields = {
            'email': _t('Email'),
            'country_code_id': _t('Country Code'),
            'mobile': _t('Mobile'),
            'cnic_no': _t('CNIC'),
        };
    },

    updateDonorType(event) {
        this.changes.donor_type = event.target.value;

        const partnerDetailsFields = this.partnerDetailsFields;
        const selectedValue = event.target.value;

        const selected_array = [
            { 'individual': ['name', 'country_code_id', 'mobile', 'email', 'cnic_no'] },
            { 'coorporate': ['name', 'country_code_id', 'mobile', 'email', 'cnic_no'] },
        ];

        const selectedFields = selected_array.find(item => item[selectedValue]);
        const fieldsToDisplay = selectedFields ? selectedFields[selectedValue] : [];
        
        Object.keys(partnerDetailsFields).forEach(field => {
            const element = document.querySelector(`div[id=${field}]`);
            if (element) {
                element.style.display = 'none';
            }
        });
        
        fieldsToDisplay.forEach(field => {
            if (partnerDetailsFields[field]) {
                const element = document.querySelector(`div[id=${field}]`);
                if (element) {
                    element.style.display = 'block';
                }
            }
        });
    },

    async saveChanges() {
        const processedChanges = {};
        for (const [key, value] of Object.entries(this.changes)) {
            if (this.intFields.includes(key)) {
                processedChanges[key] = parseInt(value) || false;
            } else {
                processedChanges[key] = value;
            }
        }

        // Mobile number length validation
        const mobile_no = processedChanges.mobile ? processedChanges.mobile.toString() : '';
        if (mobile_no && mobile_no.length !== 10) {
            return this.popup.add(ErrorPopup, {
                title: _t("Validation Error"),
                body: _t("Mobile number must be exactly 10 digits."),
            });
        }
        if (
            processedChanges.state_id &&
            this.pos.states.find((state) => state.id === processedChanges.state_id)
                .country_id[0] !== processedChanges.country_id
        ) {
            processedChanges.state_id = false;
        }

        if ((!this.props.partner.name && !processedChanges.name) || processedChanges.name === "") {
            return this.popup.add(ErrorPopup, {
                title: _t("A Donor Name Is Required"),
            });
        }

        const partnerId = this.props.partner.id || false;
        // a new donor needs its type (an existing one keeps its tags)
        if (!partnerId && !processedChanges.donor_type) {
            return this.popup.add(ErrorPopup, {
                title: _t("Validation Error"),
                body: _t("Donor Type Is Required"),
            });
        }
        // A new donor needs a mobile number. An existing contact is saved as it is:
        // the Medical POS opens patients registered with their CNIC only in this form
        if (!partnerId && !mobile_no.trim()) {
            return this.popup.add(ErrorPopup, {
                title: _t("Validation Error"),
                body: _t("Mobile Number Is Required"),
            });
        }

        // a donor needs a Mobile No. or a CNIC (the server checks it too)
        const hasMobile = String(processedChanges.mobile || "").trim();
        const hasCnic = String(processedChanges.cnic_no || "").trim();
        if (!hasMobile && !hasCnic) {
            return this.popup.add(ErrorPopup, {
                title: _t("Validation Error"),
                body: _t("Please enter the donor's Mobile No. or CNIC."),
            });
        }

        const donor_type = processedChanges.donor_type;
        const mobile = processedChanges.mobile;
        const cnic_no = processedChanges.cnic_no;

        // Duplicate check on the values actually filled in, ignoring the
        // donor being edited (else an existing donor could never be saved)
        let domain = null;
        if (donor_type === 'individual' && mobile) {
            domain = [
                ['mobile', '=', mobile],
                ['category_id.name', 'in', ['Donor']],
                ['category_id.name', 'in', ['Individual']],
            ];
        } else if (donor_type === 'coorporate' && (mobile || cnic_no)) {
            const keys = [];
            if (mobile) keys.push(['mobile', '=', mobile]);
            if (cnic_no) keys.push(['cnic_no', '=', cnic_no]);
            domain = [
                ...(keys.length > 1 ? ['|'] : []), ...keys,
                ['category_id.name', 'in', ['Donor']],
                ['category_id.name', 'in', ['Coorporate / Institute']],
            ];
        }
        if (domain && partnerId) {
            domain.push(['id', '!=', partnerId]);
        }

        let res_partner = [];
        if (domain) {
            try {
                res_partner = await this.orm.call('res.partner', 'search', [domain]);
            } catch (error) {
                if (!isConnectionLost(error)) {
                    throw error;
                }
                // offline: check the donors loaded on this POS (the server checks again on sync)
                res_partner = localDuplicates(this.pos, { donor_type, mobile, cnic_no, partnerId });
            }
        }
        if (res_partner && res_partner.length > 0) {
            return this.popup.add(ErrorPopup, {
                title: _t(`Validation Error`),
                body: _t(`A Donor with the same ${donor_type === 'coorporate' ? 'CNIC / Mobile No.' : 'Mobile No.'} already exists in the System`),
            });
        }

        processedChanges.id = partnerId;
        this.props.saveChanges(processedChanges);
    }
})