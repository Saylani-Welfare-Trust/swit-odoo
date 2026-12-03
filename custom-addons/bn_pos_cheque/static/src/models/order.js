/** @odoo-module **/

import { Order } from "@point_of_sale/app/store/models";
import { patch } from "@web/core/utils/patch";

patch(Order.prototype, {
    // This sends data to the backend when order is validated
    export_as_JSON() {
        const json = super.export_as_JSON(...arguments);
        
        json.bank_name = this.bank_name || false;
        json.cheque_number = this.cheque_number || false;
        json.cheque_date = this.cheque_date || false;
        json.qr_code = this.qr_code || false;
        // bounced cheque order a "Settle Order" return reverses: the backend
        // creates no pos.cheque for a return (pos.order._order_fields)
        json.pos_cheque_order_id = this.pos_cheque_order_id || false;

        return json;
    },
    // This is for printing receipts
    export_for_printing() {
        return {
            ...super.export_for_printing(),
            
            bank_name: this.bank_name,
            cheque_number: this.cheque_number,
            cheque_date: this.cheque_date,
            qr_code: this.qr_code,
            // Same rule the backend uses to create the pos.cheque record: the slip
            // stays provisional until treasury clears that cheque
            is_provisional: Boolean(this.cheque_number && !this.qr_code && !this.pos_cheque_order_id),
        };
    },

    // Bounced cheque a "Settle Order" return gives back (bank_name,
    // cheque_number, cheque_date), for the cheque payment popup
    set_return_cheque(return_cheque){
        this.return_cheque = return_cheque
    },

    get_return_cheque(){
        return this.return_cheque
    },

    set_bank_name(bank_name){
        this.bank_name = bank_name
    },

    set_cheque_number(cheque_number){
        this.cheque_number = cheque_number
    },
    
    set_cheque_date(cheque_date){
        this.cheque_date = cheque_date
    },
    
    set_qr_code(qr_code){
        this.qr_code = qr_code
    },

    get_bank_name(){
        return this.bank_name
    },
    
    get_cheque_number(){
        return this.cheque_number
    },
    
    get_cheque_date(){
        return this.cheque_date
    },
    
    get_qr_code(){
        return this.qr_code
    },

    set_pos_cheque_order_id(pos_cheque_order_id) {
        this.pos_cheque_order_id = pos_cheque_order_id;
    },

    get_pos_cheque_order_id() {
        return this.pos_cheque_order_id;
    },
});
