/** @odoo-module **/

import { onMounted, useRef, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";

import {_t} from "@web/core/l10n/translation";


export class ChequePopup extends AbstractAwaitablePopup {
    static template = "bn_pos_cheque.ChequePopup";

    async get_pos_cheque() {
        const offset = (this.state.currentPage - 1) * this.state.limit;
        // from the server, else (offline) the cheques kept on this POS
        const result = await this.pos.bnChequeList(offset, this.state.limit);
        this.state.chequeorder = result.orders;
        this.state.totalRecords = result.total_count;
        this.state.offline = result.offline;
    }

    setup() {
        this.pos = usePos();
        this.orm = useService("orm");
        this.searchInput = useRef("search-input");
        this.notification = useService("notification");
        
        this.title = this.props.title || "POS Cheque";
        
        this.state = useState({
            chequeorder: [],
            currentPage: 1,
            totalRecords: 0,
            limit: 10,
            offline: false,
            isFilterVisible: false
        });

        onMounted(() => {
            this.get_pos_cheque();
            this.state.isFilterVisible = false
        });
    }

    next = () => {
        if (this.state.currentPage * this.state.limit < this.state.totalRecords) {
            this.state.currentPage += 1;
            
            this.get_pos_cheque();
        }
    }

    previous = () => {
        if (this.state.currentPage > 1) {
            this.state.currentPage -= 1;
            
            this.get_pos_cheque();
        }
    }

    async searchChequeNumber(){
        const text = this.searchInput.el.value

        this.state.currentPage = 1;
        const result = await this.pos.bnChequeList(0, this.state.limit, text);
        this.state.chequeorder = result.orders;
        this.state.totalRecords = result.total_count;
        this.state.offline = result.offline;
    }

    async reDeposite(orderID){
        const result = await this.pos.bnChequeRedeposit(orderID);
        if (result.status !== "success") {
            this.notification.add(result.body, { type: 'warning' });
        } else if (result.offline) {
            this.notification.add(
                _t("No connection: the re-deposit (%s) is saved on this POS and applied when the connection is back.", result.ref),
                { type: 'warning', sticky: true });
        } else {
            this.notification.add(_t("Cheque re-deposited"), { type: 'success' });
        }
        await this.get_pos_cheque(); // Refresh the data
    }
    
    async settleOrder(orderID){
        const selectedOrder = this.pos.get_order();
        // only a bounced cheque, settled once (checked again when the return is saved)
        const refusal = await this.pos.bnChequeSettleRefusal(orderID);
        if (refusal) {
            this.notification.add(refusal, { type: 'danger', sticky: true });
            return;
        }
        if (selectedOrder.get_orderlines().length) {
            this.notification.add(_t("Settle a cheque in an empty order."), { type: 'warning' });
            return;
        }
        
        await this.processPOSOrderRecord(selectedOrder, orderID);
        
        if (this.success) {
            selectedOrder.set_pos_cheque_order_id(orderID);
            selectedOrder.set_return_cheque(this.returnCheque);
            this.addSettlePayments(selectedOrder);
        }
    }

    /**
     * The cheque is given back by the payment method(s) that took it, never
     * by cash: those payment lines are added, the cashier only validates.
     */
    addSettlePayments(selectedOrder) {
        const payments = (this.settlePayments || []).filter((p) => p.payment_method_id && p.amount);
        selectedOrder.bn_settle_payments = payments;
        for (const payment of payments) {
            const method = this.pos.payment_methods_by_id[payment.payment_method_id];
            if (!method) {
                continue;
            }
            const line = selectedOrder.add_paymentline(method);
            if (line) {
                line.set_amount(-payment.amount);
            }
        }
    }

    /**
     * Process pos order record (from the server, else the copy kept on this POS)
     */
    async processPOSOrderRecord(selectedOrder, orderID) {
        try {
            const record = await this.pos.bnChequeOrderRecord(orderID);
            if (record) {
                this.settlePayments = record.payments || [];
                this.returnCheque = {
                    bank_name: record.bank_name,
                    cheque_number: record.cheque_number,
                    cheque_date: record.cheque_date,
                };
                await this.handleRecordFound(record, selectedOrder);
            } else {
                this.handleRecordNotFound();
            }
        } catch (error) {
            this.handleProcessingError(error);
        }
    }

    /**
     * Handle record not found scenario
     */
    handleRecordNotFound() {
        this.notification.add(
            "Order record not found",
            { type: 'warning' }
        );
        return null;
    }

    /**
     * Handle processing errors
     */
    handleProcessingError(error) {
        console.error("Error processing pos order record:", error);
        this.notification.add(
            "Error processing order record",
            { type: 'danger' }
        );
        return null;
    }

    /**
     * Handle found pos order record
     */
    async handleRecordFound(orderRecord, selectedOrder) {
        // Process all record components
        if (!orderRecord.lines.length) {
            this.notification.add("No products configured for this order", { type: 'warning' });
        } else {
            let addedProductsCount = 0;
            for (const line of orderRecord.lines) {
                if (await this.addProductLine(line, selectedOrder)) {
                    addedProductsCount++;
                }
            }
            this.notifyProductAdditionResult(addedProductsCount);
        }
        await this.processPartner(orderRecord, selectedOrder);
        super.confirm();
    }

    /**
     * Add individual product line to order
     */
    async addProductLine(line, selectedOrder) {
        const productId = line.product_id;
        if (!productId) {
            return false;
        }
        const product = this.pos.db.get_product_by_id(productId);
        
        if (!product) {
            console.error("Product not found in POS database:", productId);
            return false;
        }
        
        // give back exactly what was paid for the line
        const qty = line.qty || 1;
        selectedOrder.add_product(product, {
            quantity: -qty,
            price: line.price_subtotal_incl / qty,
            merge: false,
            // kept when the donor (and their pricelist) is set afterwards
            extras: { price_type: "manual" },
        });
        
        return true;
    }

    /**
     * Notify user about product addition result
     */
    notifyProductAdditionResult(addedProductsCount) {
        if (addedProductsCount > 0) {
            this.success = true

            this.notification.add(
                `Added ${addedProductsCount} products from order record`,
                { type: 'success' }
            );
        } else {
            console.error("No products could be added from order lines");
            this.notification.add(
                "No products found in order record",
                { type: 'warning' }
            );
        }
    }

    /**
     * Process partner assignment
     */
    async processPartner(orderRecord, selectedOrder) {
        const partnerId = orderRecord.partner_id;
        if (!partnerId) {
            return;
        }
        let partner = await this.getOrLoadPartner(partnerId);
        
        if (partner) {
            this.assignPartnerToOrder(partner, selectedOrder);
        } else {
            console.warn("Partner not found in POS database:", partnerId);
        }
    }

    /**
     * Get partner from POS DB or load from server
     */
    async getOrLoadPartner(partnerId) {
        let partner = this.pos.db.get_partner_by_id(partnerId);
        
        if (!partner) {
            try {
                partner = await this.loadPartnerFromServer(partnerId);
            } catch {
                // offline and not kept on this POS: the cashier chooses the donor
                partner = null;
            }
        }
        
        return partner;
    }

    /**
     * Load partner data from server
     */
    async loadPartnerFromServer(partnerId) {
        const partnerData = await this.orm.searchRead(
            'res.partner',
            [['id', '=', partnerId]],
            ['name', 'email', 'phone', 'street', 'city'],
            { limit: 1 }
        );
        
        if (partnerData && partnerData.length > 0) {
            this.pos.db.add_partners([partnerData[0]]);
            const partner = this.pos.db.get_partner_by_id(partnerId);
            
            return partner;
        }
        
        return null;
    }

    /**
     * Assign partner to order
     */
    assignPartnerToOrder(partner, selectedOrder) {
        selectedOrder.set_partner(partner);
        
        this.notification.add(
            `Customer set to: ${partner.name}`,
            { type: 'info' }
        );
    }

    canCancel() {
        return true;
    }

    async cancel() {
        if (this.canCancel()) {
            super.cancel();
        }
    }
}