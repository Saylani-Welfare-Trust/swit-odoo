/** @odoo-module **/
import { Order } from "@point_of_sale/app/store/models";
import { patch } from "@web/core/utils/patch";

// The order data shared by every program action: the program record it
// settles (source_document), a receipt voucher, the receipt number and the
// programs' own data (extra_data, one key per program module).
patch(Order.prototype, {
    /**
     * Orders loaded back from the server (reprint) or from the browser keep
     * their receipt number
     */
    init_from_JSON(json) {
        super.init_from_JSON(...arguments);
        this.pos_order_seq = json.pos_order_seq || this.pos_order_seq || false;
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
});
