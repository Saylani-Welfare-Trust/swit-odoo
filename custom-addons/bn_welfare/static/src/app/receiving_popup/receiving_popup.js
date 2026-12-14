/** @odoo-module */

import { ReceivingPopup } from "@bn_pos_custom_action/app/receiving_popup/receiving_popup";
import { getConfiguredProduct } from "@bn_pos_custom_action/app/utils/configured_product";
import { programLine, registerProgram } from "@bn_pos_custom_action/models/order";
import { patch } from "@web/core/utils/patch";

registerProgram("welfare");
registerProgram("welfare_return");

// Welfare disbursement (action_type 'wf') and return ('wf_return').
patch(ReceivingPopup.prototype, {
    setup() {
        super.setup(...arguments);
        this.wf_request_type = this.props.wf_request_type;
    },

    async confirmProgram(selectedOrder) {
        if (this.action_type === 'wf_return') {
            // Return the welfare number and close the popup
            this.props.resolve({ confirmed: true, payload: this.state.record_number });
            this.cancel();
            return true;
        }
        if (this.action_type === 'wf') {
            selectedOrder.set_receive_voucher(true);
            await this.processWelfareRecord(selectedOrder);
            return true;
        }
        return super.confirmProgram(...arguments);
    },

    /**
     * Process Welfare record
     */
    async processWelfareRecord(selectedOrder) {
        try {
            // wf_request_type: 'one_time' or 'recurring'
            const isRecurring = this.wf_request_type === 'recurring';

            if (
                selectedOrder.extra_data &&
                selectedOrder.extra_data.welfare &&
                selectedOrder.extra_data.welfare.disbursement_status === "pending"
            ) {
                this.notification.add("A welfare payment is already loaded on this order.", { type: "warning" });
                return false;
            }

            // from the server, or offline from the copy kept on this POS
            const { request: welfareRecord, offline } = await this.pos.bnWfFindRequest(this.state.record_number);
            if (!welfareRecord) {
                if (offline) {
                    this.notification.add(
                        "Record not found on this POS (offline): it can be paid once the connection is back.",
                        { type: "warning" });
                    return;
                }
                return this.handleRecordNotFound();
            }

            // Validate state based on request type
            if (!isRecurring) {
                // One-time: state must be 'approve', or 'mem_approve' to disburse only the HOD lines
                if (!['approve', 'mem_approve'].includes(welfareRecord.state)) {
                    this.notification.add(
                        `Unauthorized Request State: ${welfareRecord.state}. Expected 'approve' (or 'mem_approve' for HOD items) for one-time disbursement.`,
                        { type: 'warning' }
                    );
                    return;
                }
            } else {
                // Recurring: state must be 'recurring'
                if (welfareRecord.state !== 'recurring') {
                    this.notification.add(
                        `Unauthorized Request State: ${welfareRecord.state}. Expected 'recurring' for recurring disbursement.`,
                        { type: 'warning' }
                    );
                    return;
                }
            }

            // The company-configured welfare product (loaded with the POS: found offline too)
            const configuredProduct = await getConfiguredProduct(this, this.pos.company.welfare_product);
            if (!configuredProduct) {
                return;
            }

            // Get current month/year
            const now = new Date();
            const currentMonth = now.getMonth();
            const currentYear = now.getFullYear();

            let welfareLineIds = [];
            let recurringLineIds = [];

            // Helper to group lines by product and sum quantity/amount
            function groupLinesByProduct(lines, isRecurring) {
                const grouped = {};
                for (const line of lines) {
                    const productId = line.product_id;
                    if (!productId) continue;
                    if (!grouped[productId]) {
                        grouped[productId] = {
                            productId,
                            quantity: 0,
                            amount: 0,
                            ids: [],
                        };
                    }
                    grouped[productId].quantity += line.quantity || 1;
                    grouped[productId].amount += line.amount || 0;
                    grouped[productId].ids.push(line.id);
                }
                return Object.values(grouped);
            }

            if (!isRecurring) {
                // cash at the branch, not paid yet (the server sends only those, and the Marfat lines to take back)
                const lines = (welfareRecord.lines || []).filter((l) => l.state === 'draft');
                if (!lines.length) {
                    this.notification.add("No welfare lines found for this record", { type: 'warning' });
                    return;
                }
                // HOD lines can be paid from 'mem_approve' on, whatever the order type;
                // the other lines only once a one-time request is approved
                const filteredLines = lines.filter(l =>
                    l.is_hod || (welfareRecord.state === 'approve' && welfareRecord.order_type === 'one_time')
                );
                const dueThisMonth = filteredLines.filter(l => {
                    if (!l.collection_date) return false;
                    const [year, month, day] = l.collection_date.split("-").map(Number);
                    return month - 1 === currentMonth && year === currentYear && l.state === 'draft';
                });
                if (!dueThisMonth.length) {
                    const message = welfareRecord.state === 'mem_approve'
                        ? "No HOD welfare lines due this month"
                        : "No one-time welfare lines due this month";
                    this.notification.add(message, { type: 'warning' });
                    return;
                }
                // Group lines (kept for welfareLineIds tracking), add the configured product instead of per-line products
                const grouped = groupLinesByProduct(dueThisMonth.filter(l => !l.is_hod), false);
                for (const group of grouped) {
                    // Calculate per-unit price and price_extra
                    const perUnitPrice = group.quantity ? (group.amount / group.quantity) : 0;
                    const priceExtra = perUnitPrice - configuredProduct.lst_price;
                    selectedOrder.add_product(configuredProduct, programLine("welfare", {
                        quantity: -1 * group.quantity,
                        price_extra: priceExtra,
                    }));
                    for (const id of group.ids) {
                        welfareLineIds.push({ id, amount: group.amount });
                    }
                }
                // Each HOD line gets its own order line, named after its product, so the cashier can delete it
                const hodLines = dueThisMonth.filter(l => l.is_hod);
                for (const line of hodLines) {
                    const quantity = line.quantity || 1;
                    const amount = line.amount || 0;
                    // an HOD line can be deleted on its own (cancelled on the request)
                    await selectedOrder.add_product(configuredProduct, programLine("welfare", {
                        quantity: -1 * quantity,
                        price_extra: amount / quantity - configuredProduct.lst_price,
                        extras: { welfare_hod_line_id: line.id },
                    }, { part: true }));
                    selectedOrder.get_selected_orderline().full_product_name = `${configuredProduct.display_name} - ${line.product_name}`;
                    welfareLineIds.push({ id: line.id, amount, is_hod: true });
                }
                if (!welfareLineIds.length) {
                    this.notification.add("No products could be added from welfare lines", { type: 'warning' });
                    return;
                }
                this.notification.add(
                    `Added ${grouped.length + hodLines.length} one-time welfare item(s)`,
                    { type: "success" }
                );
            } else {
                const recurringLines = (welfareRecord.recurring_lines || []).filter((l) => l.state === 'draft');
                const dueThisMonth = recurringLines.filter(l => {
                    if (!l.collection_date) return false;
                    const [year, month, day] = l.collection_date.split("-").map(Number);
                    return month - 1 === currentMonth && year === currentYear && l.state === 'draft';
                });
                if (!dueThisMonth.length) {
                    this.notification.add("No recurring welfare lines due this month", { type: 'warning' });
                    return;
                }
                // Group lines (kept for recurringLineIds tracking), add the configured product instead of per-line products
                const grouped = groupLinesByProduct(dueThisMonth, true);
                for (const group of grouped) {
                    // Calculate per-unit price and price_extra
                    const perUnitPrice = group.quantity ? (group.amount / group.quantity) : 0;
                    const priceExtra = perUnitPrice - configuredProduct.lst_price;
                    selectedOrder.add_product(configuredProduct, programLine("welfare", {
                        quantity: -1 * group.quantity,
                        price_extra: priceExtra,
                    }));
                    for (const id of group.ids) {
                        recurringLineIds.push({ id, amount: group.amount });
                    }
                }
                if (!recurringLineIds.length) {
                    this.notification.add("No products could be added from recurring lines", { type: 'warning' });
                    return;
                }
                this.notification.add(
                    `Added ${grouped.length} recurring welfare item(s)`,
                    { type: "success" }
                );
            }

            // Add partner to order
            if (welfareRecord.donee_id) {
                const partner = this.pos.db.get_partner_by_id(welfareRecord.donee_id);
                if (partner) {
                    this.assignPartnerToOrder(partner, selectedOrder);
                }
            }

            // Add extra order data for payment_screen handling
            this.addWelfareExtraOrderData(selectedOrder, welfareRecord, isRecurring, welfareLineIds, recurringLineIds);

            this._closeConfirmed();
            return true;

        } catch (error) {
            this.handleProcessingError(error);
            return false;
        }
    },

    /**
     * Add welfare extra order data
     */
    addWelfareExtraOrderData(selectedOrder, record, isRecurring, welfareLineIds, recurringLineIds) {
        if (!selectedOrder.extra_data) {
            selectedOrder.extra_data = {};
        }
            
        selectedOrder.extra_data.welfare = {
            record_number: record.name,
            welfare_state: record.state,
            state : 'draft',
            welfare_id: record.id,
            is_recurring: isRecurring,
            welfare_line_ids: welfareLineIds,
            recurring_line_ids: recurringLineIds,
            scan_timestamp: new Date().toISOString(),
            
            // New fields for return and payment handling
            is_welfare_order: true,           // Marks this as a welfare order
            order_type: isRecurring ? 'recurring_welfare' : 'one_time_welfare',  // Type of welfare order
            disbursement_status: 'pending',   // pending, completed, failed
            return_status: 'none',            // none, pending, completed, failed
            payment_status: 'pending',        // pending, completed, partially_completed, failed
            
            // For tracking returns related to this welfare order
            return_order_ids: [],             // Store IDs of return orders
            original_disbursement_date: new Date().toISOString(),
            
            // For payment tracking
            total_disbursed_amount: 0,        // Total amount disbursed
            total_returned_amount: 0,         // Total amount returned
            net_amount: 0,                    // Net amount (disbursed - returned)
            
            // Line item tracking
            disbursed_line_ids: welfareLineIds.map(line => ({
                id: line.id,
                amount: line.amount || 0,
                disbursed_at: new Date().toISOString(),
                status: 'disbursed'
            })),
            
            recurring_details: isRecurring ? {
                recurring_id: record.id,
                recurring_line_ids: recurringLineIds,
                current_cycle: record.current_cycle || 1,
                next_cycle_date: record.next_cycle_date || null
            } : null
        };
    },
});
