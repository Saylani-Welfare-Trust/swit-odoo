/** @odoo-module */

// POS Action Donation In Kind: the Donation In Kind form, in Draft, filled at
// the counter (donor, Register Name, the products given) and saved as one
// record. The products are the POS's Donation In Kind products, which are not
// sold through the cart.

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { useService } from "@web/core/utils/hooks";
import { onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";
import { dinPayload } from "../offline/offline_din";
import { DonationInKindReceipt, dinReceiptData } from "../din_receipt/din_receipt";

let nextLineKey = 1;

export class DonationInKindFormPopup extends AbstractAwaitablePopup {
    static template = "bn_donation_in_kind.DonationInKindFormPopup";
    static defaultProps = { confirmText: _t("Save"), cancelText: _t("Discard") };

    setup() {
        super.setup();
        this.pos = usePos();
        this.orm = useService("orm");
        this.popup = useService("popup");
        this.report = useService("report");
        this.printer = useService("printer");
        this.notification = useService("notification");
        // keystrokes go to the form, not to the order line underneath
        useService("number_buffer").use();
        const order = this.pos.get_order();
        this.donor = order.get_partner();
        this.state = useState({
            favor: order.favor || "",
            lines: [this.newLine()],
            products: [],
            saving: false,
        });
        onWillStart(() => this.loadProducts());
    }

    newLine() {
        return { key: nextLineKey++, product_id: "", query: "", open: false, active: 0, quantity: 1, remarks: "" };
    }

    async loadProducts() {
        // loaded with the POS (they are hidden from its product list)
        let products = Object.values(this.pos.db.product_by_id || {})
            .filter((p) => p.is_donation_in_kind)
            .map((p) => ({ id: p.id, name: p.display_name, uom: this.unitName(p.uom_id) }));
        if (!products.length) {
            try {
                const records = await this.orm.searchRead(
                    "product.product", [["is_donation_in_kind", "=", true]], ["display_name", "uom_id"]);
                products = records.map((p) => ({ id: p.id, name: p.display_name, uom: this.unitName(p.uom_id) }));
            } catch {
                products = [];
            }
        }
        products.sort((a, b) => a.name.localeCompare(b.name));
        this.state.products = products;
    }

    unitName(uom) {
        if (!uom) {
            return "";
        }
        const id = Array.isArray(uom) ? uom[0] : uom;
        return this.pos.units_by_id?.[id]?.name || (Array.isArray(uom) ? uom[1] : "") || "";
    }

    productOf(line) {
        return this.state.products.find((p) => p.id === Number(line.product_id));
    }

    // ---- product search on a line -------------------------------------
    matches(line) {
        const words = (line.query || "").toLowerCase().split(/\s+/).filter(Boolean);
        const taken = new Set(this.state.lines.filter((l) => l !== line && l.product_id).map((l) => Number(l.product_id)));
        return this.state.products
            .filter((p) => !taken.has(p.id))
            .filter((p) => words.every((w) => p.name.toLowerCase().includes(w)))
            .slice(0, 50);
    }

    onSearchInput(line, ev) {
        line.query = ev.target.value;
        line.product_id = "";
        line.open = true;
        line.active = 0;
    }

    onSearchFocus(line) {
        line.open = true;
        line.active = 0;
    }

    onSearchBlur(line) {
        // let a click on a result land first
        setTimeout(() => {
            line.open = false;
            const product = this.productOf(line);
            line.query = product ? product.name : "";
        }, 200);
    }

    onSearchKeydown(line, ev) {
        const results = this.matches(line);
        if (ev.key === "ArrowDown") {
            line.open = true;
            line.active = Math.min(line.active + 1, results.length - 1);
            ev.preventDefault();
        } else if (ev.key === "ArrowUp") {
            line.active = Math.max(line.active - 1, 0);
            ev.preventDefault();
        } else if (ev.key === "Enter") {
            if (line.open && results[line.active]) {
                this.selectProduct(line, results[line.active]);
            }
            ev.preventDefault();
        } else if (ev.key === "Escape") {
            line.open = false;
            ev.stopPropagation();
        }
    }

    selectProduct(line, product) {
        line.product_id = product.id;
        line.query = product.name;
        line.open = false;
    }

    addLine() {
        this.state.lines.push(this.newLine());
    }

    removeLine(line) {
        this.state.lines = this.state.lines.filter((l) => l.key !== line.key);
        if (!this.state.lines.length) {
            this.addLine();
        }
    }

    get filledLines() {
        return this.state.lines.filter((l) => l.product_id);
    }

    get totalQuantity() {
        return this.filledLines.reduce((sum, l) => sum + (parseFloat(l.quantity) || 0), 0);
    }

    showError(body) {
        this.popup.add(ErrorPopup, { title: _t("Donation In Kind"), body });
    }

    validate() {
        if (!this.donor) {
            return _t("Select the donor first (Customer button).");
        }
        const lines = this.filledLines;
        if (!lines.length) {
            return _t("Add at least one product.");
        }
        const seen = new Set();
        for (const line of lines) {
            const product = this.productOf(line);
            if (!((parseFloat(line.quantity) || 0) > 0)) {
                return _t("The quantity of %s must be more than zero.", product?.name || "");
            }
            if (seen.has(line.product_id)) {
                return _t("%s is on two lines: put its whole quantity on one line.", product?.name || "");
            }
            seen.add(line.product_id);
        }
        return false;
    }

    async confirm() {
        if (this.state.saving) {
            return;
        }
        const error = this.validate();
        if (error) {
            return this.showError(error);
        }
        this.state.saving = true;
        const payload = dinPayload(
            this.pos,
            this.donor,
            (this.state.favor || "").trim() || false,
            this.filledLines.map((l) => ({
                product_id: Number(l.product_id),
                quantity: parseFloat(l.quantity),
                remarks: (l.remarks || "").trim(),
            }))
        );
        try {
            let data;
            try {
                data = await this.orm.silent.call("donation.in.kind", "create_din_record", [payload]);
            } catch (error) {
                if (!isConnectionLost(error)) {
                    throw error;
                }
                // offline: kept on this POS and recorded when the connection is back
                this.pos.bnQueueOfflineDin(payload, this.donor.name);
                this.notification.add(
                    _t("You are offline: the donation in kind is saved on this POS and will be recorded when the connection is back."),
                    { type: "warning" }
                );
                // the donor's receipt, printed by the POS: the server is not needed
                const receipt = dinReceiptData(this.pos, this.donor, payload, this.state.products);
                this.done();
                await this.printer.print(DonationInKindReceipt, { data: receipt }, { webPrintFallback: true });
                return;
            }
            if (data.status !== "success") {
                // nothing was recorded: the form stays open to be corrected
                return this.showError(data.body);
            }
            const notification = data.notification;
            this.notification.add(
                notification && notification.status !== "success"
                    ? notification.message
                    : _t("%s saved", data.origin),
                { type: !notification || notification.status === "success" ? "info" : "warning" }
            );
            this.done();
            this.report.doAction("bn_donation_in_kind.action_report_donation_in_kind_combined", data.ids || [data.id]);
        } catch (error) {
            this.showError(error?.data?.message || error?.message || _t("The donation could not be saved. Check the connection and save again."));
        } finally {
            this.state.saving = false;
        }
    }

    /** The order is replaced by a new one and the form closes. */
    done() {
        const order = this.pos.get_order();
        this.pos.removeOrder(order);
        this.pos.add_new_order();
        super.confirm();
    }

    getPayload() {
        return true;
    }
}
