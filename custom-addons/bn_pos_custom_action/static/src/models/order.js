/** @odoo-module **/
import { Order, Orderline } from "@point_of_sale/app/store/models";
import { patch } from "@web/core/utils/patch";
import { floatIsZero } from "@web/core/utils/numbers";

/**
 * The extra_data keys of the POS Actions whose lines are tagged (program
 * lines): each program module registers its own. An order with one of these
 * keys must carry the program's lines, else the key is stale.
 */
export const programKeys = new Set();

export function registerProgram(key) {
    programKeys.add(key);
}

/**
 * Options for add_product of a program line: tagged with the program's
 * extra_data key, never merged with another line. ``edit``: the cashier may
 * change its price (Microfinance installment); ``part``: it may be removed
 * on its own (else removing it removes the whole program from the order).
 */
export function programLine(key, options = {}, { edit = false, part = false } = {}) {
    return {
        ...options,
        merge: false,
        extras: {
            ...(options.extras || {}),
            bn_program: key,
            bn_program_edit: edit,
            bn_program_part: part || edit,
        },
    };
}

/**
 * True (and the cashier is told) when ``order`` already carries a request of
 * the program ``key``: one request per program per order, so the amounts
 * applied on the server are those of that request only.
 */
export function programLoaded(component, order, key) {
    if (!order?.extra_data?.[key] || !order.bnProgramLines(key).length) {
        return false;
    }
    component.notification.add(
        "A request of this program is already on this order. Pay it first, or delete its lines to serve another person.",
        { type: "warning" });
    return true;
}

patch(Orderline.prototype, {
    init_from_JSON(json) {
        super.init_from_JSON(...arguments);
        this.bn_program = json.bn_program || false;
        this.bn_program_edit = json.bn_program_edit || false;
        this.bn_program_part = json.bn_program_part || false;
    },

    export_as_JSON() {
        const json = super.export_as_JSON(...arguments);
        json.bn_program = this.bn_program || false;
        json.bn_program_edit = this.bn_program_edit || false;
        json.bn_program_part = this.bn_program_part || false;
        return json;
    },

    /** A program line is added as its own line, never merged into another. */
    can_be_merged_with(orderline) {
        if (this.bn_program || orderline.bn_program) {
            return false;
        }
        return super.can_be_merged_with(...arguments);
    },

    /** Price, quantity and discount set by the program: the cashier cannot change them. */
    get bnProgramLocked() {
        return Boolean(this.bn_program && !this.bn_program_edit);
    },
});

// The order data shared by every program action: the program record it
// settles (source_document), a receipt voucher, the receipt number and the
// programs' own data (extra_data, one key per program module).
patch(Order.prototype, {
    /**
     * Orders loaded back from the server (reprint) or from the browser (page
     * refreshed) keep their receipt number and their programs' data
     */
    init_from_JSON(json) {
        super.init_from_JSON(...arguments);
        this.pos_order_seq = json.pos_order_seq || this.pos_order_seq || false;
        if (json.extra_data && typeof json.extra_data === "object") {
            this.extra_data = json.extra_data;
        }
    },

    export_as_JSON() {
        const json = super.export_as_JSON(...arguments);
        json.source_document = this.source_document || false;
        json.receive_voucher = this.receive_voucher || false;
        json.pos_order_seq = this.pos_order_seq || false;
        json.extra_data = this.extra_data || false;
        return json;
    },

    set_source_document(source_document) {
        this.source_document = source_document;
    },

    set_receive_voucher(receive_voucher) {
        this.receive_voucher = receive_voucher;
    },

    set_pos_order_seq(pos_order_seq) {
        this.pos_order_seq = pos_order_seq;
    },

    /** Lines of the program ``key``. */
    bnProgramLines(key) {
        return this.get_orderlines().filter((line) => line.bn_program === key);
    },

    /**
     * Removing a program line sets the person aside: all the lines of their
     * program go (unless the line may be removed on its own: an installment,
     * a Welfare HOD line) and, once none
     * is left, the program's data too, so the next person served on this
     * order never pays the first one's request.
     */
    removeOrderline(line) {
        const key = line && line.bn_program;
        const result = super.removeOrderline(...arguments);
        if (!key) {
            return result;
        }
        if (!line.bn_program_part) {
            for (const other of this.bnProgramLines(key)) {
                super.removeOrderline(other);
            }
        }
        if (this.extra_data && !this.bnProgramLines(key).length) {
            delete this.extra_data[key];
            if (!Object.keys(this.extra_data).length) {
                this.set_source_document(false);
                this.set_receive_voucher(false);
            }
        }
        return result;
    },

    /**
     * Why the order cannot be paid as it is, or null: a program whose lines
     * are gone (loaded before the lines were tagged) or are for 0.
     */
    bnProgramError() {
        for (const key of Object.keys(this.extra_data || {})) {
            if (!programKeys.has(key) || !this.extra_data[key]) {
                continue;
            }
            const lines = this.bnProgramLines(key);
            if (!lines.length) {
                return `The ${key.replace(/_/g, " ")} request on this order has no line any more. `
                    + "Delete the order and load the request again from the Actions button.";
            }
            // locked lines are the request's own amounts (a 0% deposit request is
            // settled for 0); amounts the cashier types must not come to 0
            const total = lines.reduce((sum, l) => sum + l.get_price_with_tax(), 0);
            if (lines.some((l) => l.bn_program_edit) && floatIsZero(total, this.pos.currency.decimal_places)) {
                return `The ${key.replace(/_/g, " ")} amount is 0: nothing can be paid for it.`;
            }
        }
        return null;
    },
});
