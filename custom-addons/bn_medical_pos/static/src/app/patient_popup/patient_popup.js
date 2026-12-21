/** @odoo-module */

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { useService } from "@web/core/utils/hooks";
import { sprintf } from "@web/core/utils/strings";
import { debounce } from "@web/core/utils/timing";
import { _t } from "@web/core/l10n/translation";
import { onMounted, useRef, useState } from "@odoo/owl";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";
import { isMedicalPatient } from "@bn_medical_pos/app/utils";

// patients shown by a search
const SEARCH_LIMIT = 20;

/**
 * Search the registered patients (donees tagged Medical) or register a new one.
 * Resolves with { partner, selected } or { partner, existing } (partner in POS loader format).
 *
 * @props mode - "register" opens straight on the registration form (default: search)
 * @props term - search term to start with, also used to prefill the registration form
 */
export class PatientPopup extends AbstractAwaitablePopup {
    static template = "bn_medical_pos.PatientPopup";
    // Enter runs the search / submits the form instead of closing the popup
    static defaultProps = { confirmKey: false, cancelKey: "Escape" };

    setup() {
        super.setup();
        this.pos = usePos();
        this.orm = useService("orm");
        // Own the numpad buffer while open, so stray keystrokes can't edit the order line underneath
        useService("number_buffer").use();

        this.title = this.props.title || _t("Register Patient");
        // Odoo 17 exposes luxon as a global, not as an importable module
        this.today = luxon.DateTime.local().toISODate();
        this.searchInput = useRef("searchInput");
        this.formFirstInput = useRef("formFirstInput");
        this.searched = false;
        this.searchRequest = 0;
        this.debouncedSearch = debounce(() => this.searchPatients(), 300);

        this.state = useState({
            mode: "search", // "search" | "register"
            term: this.props.term || "",
            patients: [],
            searching: false,
            saving: false,
            error: "",
            offline: false,
            form: { name: "", mobile: "", cnic_no: "", date_of_birth: "" },
        });

        if (this.props.mode === "register") {
            this.showRegisterForm();
        }

        onMounted(() => {
            if (this.state.mode === "search") {
                this.searchInput.el?.focus();
                this.searchPatients();
            } else {
                this.formFirstInput.el?.focus();
            }
        });
    }

    async searchPatients() {
        this.searched = true;
        const request = ++this.searchRequest;
        this.state.searching = true;
        this.state.error = "";
        try {
            const patients = await this.orm.silent.call(
                "pos.session",
                "mh_search_patients",
                [[this.pos.pos_session.id], this.state.term, SEARCH_LIMIT]
            );
            if (request === this.searchRequest) {
                this.state.patients = patients;
                this.state.offline = false;
            }
        } catch (error) {
            if (isConnectionLost(error)) {
                // offline: the patients kept on this counter
                if (request === this.searchRequest) {
                    this.state.patients = this.localPatients(this.state.term);
                    this.state.offline = true;
                }
            } else if (request === this.searchRequest) {
                this.state.patients = [];
                this.state.error = this.errorMessage(error);
            }
        } finally {
            if (request === this.searchRequest) {
                this.state.searching = false;
            }
        }
    }

    /** Patients kept on this counter matching the term (name, mobile, CNIC, registration ID). */
    localPatients(term) {
        const db = this.pos.db;
        term = (term || "").trim();
        return (term ? db.search_partner(term) : db.get_partners_sorted(1000))
            .filter(isMedicalPatient)
            .slice(0, SEARCH_LIMIT);
    }

    onSearchKeydown(ev) {
        if (ev.key === "Enter") {
            this.searchPatients();
        }
    }

    selectPatient(patient) {
        this.props.close({ confirmed: true, payload: { partner: patient, selected: true } });
    }

    showRegisterForm() {
        // Carry over what was searched for
        const term = this.state.term.trim();
        const digits = term.replace(/\D/g, "");
        const form = this.state.form;
        if (digits.length === 13) {
            form.cnic_no = this.formatCnic(digits);
        } else if (digits.length === 10 || digits.length === 11) {
            form.mobile = this.cleanMobile(digits);
        } else if (term && !digits) {
            form.name = term;
        }
        this.state.error = "";
        this.state.mode = "register";
    }

    showSearch() {
        this.state.error = "";
        this.state.mode = "search";
        if (!this.searched) {
            this.searchPatients();
        }
    }

    onMobileInput(ev) {
        this.state.form.mobile = ev.target.value = this.cleanMobile(ev.target.value);
    }

    onCnicInput(ev) {
        this.state.form.cnic_no = ev.target.value = this.formatCnic(ev.target.value);
    }

    /** 10 digits, dropping the leading 0 of a number typed as 03XXXXXXXXX */
    cleanMobile(value) {
        let digits = value.replace(/\D/g, "");
        if (digits.length > 10 && digits.startsWith("0")) {
            digits = digits.slice(1);
        }
        return digits.slice(0, 10);
    }

    /** XXXXX-XXXXXXX-X, built up as it is typed */
    formatCnic(value) {
        const digits = value.replace(/\D/g, "").slice(0, 13);
        if (digits.length > 12) {
            return `${digits.slice(0, 5)}-${digits.slice(5, 12)}-${digits.slice(12)}`;
        }
        if (digits.length > 5) {
            return `${digits.slice(0, 5)}-${digits.slice(5)}`;
        }
        return digits;
    }

    validateForm(form) {
        if (!form.name.trim()) {
            return _t("Please enter the patient's name.");
        }
        // one of the two is enough
        if (!form.mobile && !form.cnic_no) {
            return _t("Please enter the contact number or the CNIC.");
        }
        if (form.mobile && !/^\d{10}$/.test(form.mobile)) {
            return _t("Contact number must contain exactly 10 digits.");
        }
        if (form.cnic_no && !/^\d{5}-\d{7}-\d$/.test(form.cnic_no)) {
            return _t("CNIC must be in the format XXXXX-XXXXXXX-X.");
        }
        if (!form.date_of_birth) {
            return _t("Please enter the date of birth.");
        }
        if (form.date_of_birth > this.today) {
            return _t("Date of birth cannot be in the future.");
        }
        return "";
    }

    async register() {
        if (this.state.saving) {
            return;
        }
        const form = this.state.form;
        const error = this.validateForm(form);
        if (error) {
            this.state.error = error;
            return;
        }
        this.state.saving = true;
        this.state.error = "";
        const vals = { ...form, name: form.name.trim() };
        try {
            const result = await this.orm.silent.call(
                "pos.session",
                "mh_register_patient",
                [[this.pos.pos_session.id], vals]
            );
            this.props.close({ confirmed: true, payload: result });
        } catch (error) {
            if (isConnectionLost(error)) {
                const payload = this.registerOffline(vals);
                if (!payload.error) {
                    this.props.close({ confirmed: true, payload });
                    return;
                }
                this.state.error = payload.error;
            } else {
                this.state.error = this.errorMessage(error);
            }
            this.state.saving = false;
        }
    }

    /**
     * Offline: the patient with this CNIC (or this mobile, when no CNIC is given)
     * kept on this counter, else a patient kept here until the server registers
     * it with its first order.
     */
    registerOffline(vals) {
        const patients = Object.values(this.pos.db.partner_by_id || {}).filter(isMedicalPatient);
        const known = patients.find((partner) =>
            vals.cnic_no ? partner.cnic_no === vals.cnic_no : partner.mobile === vals.mobile
        );
        if (known) {
            return { partner: known, existing: true, offline: true };
        }
        // the number of a patient with another CNIC: the server would refuse it
        const other = vals.mobile && patients.find((partner) => partner.mobile === vals.mobile && partner.cnic_no);
        if (other) {
            return {
                error: sprintf(
                    _t("Contact number %s belongs to %s, who has another CNIC. Correct it, or leave it empty to register with the CNIC only."),
                    vals.mobile,
                    other.name
                ),
            };
        }
        const partner = this.pos.bnSaveOfflinePartner(vals, {
            kind: "patient",
            categories: "Donee, Individual, Medical",
            extra: { date_of_birth: vals.date_of_birth, primary_registration_id: false },
        });
        return { partner, offline: true };
    }

    errorMessage(error) {
        return error?.data?.message || error?.message || _t("Something went wrong, please try again.");
    }
}
