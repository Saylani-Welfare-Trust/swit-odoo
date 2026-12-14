/** @odoo-module **/

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";
import { _t } from '@web/core/l10n/translation';
import { useService } from "@web/core/utils/hooks";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { getConfiguredProduct } from "@bn_pos_custom_action/app/utils/configured_product";
import { programLine, programLoaded, registerProgram } from "@bn_pos_custom_action/models/order";

registerProgram("donation_box");

export class DonationBoxPopup extends AbstractAwaitablePopup {
    static template = "bn_rider_shift.DonationBoxPopup";

    setup() {
        this.pos = usePos();
        this.orm = useService("orm");
        this.popup = useService("popup");
        this.report = useService("report");
        this.notification = useService("notification");

        // Props passed from python/rpc
        this.rider_ids = this.props.rider_ids || [];
        this.collection_ids = this.props.collection_ids || [];

        // Filtered collections
        this.rider_collections = [];
    }

    canCancel() {
        return true;
    }

    async cancel() {
        if (this.canCancel()) {
            super.cancel();
        }
    }

    onSelection(ev) {
        const rider_id = parseInt(ev.target.value);
        this.rider_collections = this.collection_ids.filter(
            (col) => col.rider_id === rider_id
        );
        this.render(); // refresh template
    }

    async onClick(collection) {
        // 🔹 Add product line to current order
        const current_order = this.pos.get_order();
        if (programLoaded(this, current_order, "donation_box")) {
            return;
        }

        // the shop's Branch, as on the receipt DN #
        const cityCode = this.pos.config.branch_code || this.pos.get_cashier()?.branch_code || 'UNK';
        const counter = current_order.counter || this.pos.config.counter || '0';
        const currentYear = new Date().getFullYear();
        const posOrderSeq = current_order.pos_order_seq || '0000';

        const orderReference = `${cityCode}-C${counter}-${currentYear}-${posOrderSeq}`;

        const payload = { 
            collection_id: collection.id,
            lot_id: collection.lot_id,
            box_no: collection.box_no,
            amount: collection.amount,
            shop_name: collection.shop_name,
            contact_person: collection.contact_person,
            contact_number: collection.contact_number,
            box_location: collection.box_location,
            date: collection.date,
            check_validation: true,
            receipt_number: orderReference
        };
        
        
        // checked on the server, else (offline) on the copy kept on this POS
        const data = await this.pos.bnBoxCheck(payload);

        if (data.status === 'error') {
            this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: data.body,
            });
            return;
        }

        if (data.status === 'success') {
            // the Donation Box product, among the products loaded with the POS (offline too)
            const product = await getConfiguredProduct(this, this.pos.company.donation_box_product);
            if (!product) {
                return;
            }

            payload.check_validation = false

            if (!current_order.extra_data) {
                current_order.extra_data = {};
            }

            current_order.extra_data.donation_box = payload

            if (current_order) {
                current_order.add_product(product, programLine("donation_box", {
                    quantity: 1,
                    price_extra: collection.amount,
                }));
            }

            await this.processPartner(data, current_order)

            // 🔹 Close popup
            this.cancel();
        }
    }

    /**
     * Process partner assignment
     */
    async processPartner(record, selectedOrder) {
        if (!record.donor_id) {
            return;
        }

        const partnerId = record.donor_id;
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
}
