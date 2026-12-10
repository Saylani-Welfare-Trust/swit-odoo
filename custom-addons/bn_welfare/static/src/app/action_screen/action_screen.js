/** @odoo-module */

import { ActionScreen } from "@bn_pos_custom_action/app/action_screen/action_screen";
import { ReceivingPopup } from "@bn_pos_custom_action/app/receiving_popup/receiving_popup";
import { SelectionPopup } from "@point_of_sale/app/utils/input_popups/selection_popup";
import { getConfiguredProduct } from "@bn_pos_custom_action/app/utils/configured_product";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

patch(ActionScreen.prototype, {
    get checkWelfareAccess() {
        return this.pos._welfare || false;
    },

    async clickRecordWF() {
        // First, ask if user wants to PAY or RETURN
        const { confirmed, payload: actionType } = await this.popup.add(
            SelectionPopup,
            {
                title: _t("Welfare Action"),
                list: [
                    { id: "pay", label: _t("💰 Pay (Disbursement)"), item: "pay" },
                    { id: "return", label: _t("🔄 Return (Money Back)"), item: "return" },
                ],
            },
        );

        if (!confirmed) return;

        if (actionType === 'pay') {
            // PAY LOGIC - One Time or Recurring
            await this.handleWelfarePay();
        } 
        else if (actionType === 'return') {
            // RETURN LOGIC - One Time or Recurring
            await this.handleWelfareReturn();
        }
    },

    async handleWelfarePay() {
        const { confirmed, payload: selectedOption } = await this.popup.add(
            SelectionPopup,
            {
                title: _t("Select Disbursement Type"),
                list: [
                    { id: "0", label: _t("One Time"), item: "one_time" },
                    { id: "1", label: _t("Recurring"), item: "recurring" },
                ],
            },
        );

        if (confirmed) {
            if (selectedOption === 'one_time') {
                await this.openActionPopup(ReceivingPopup, {
                    title: "Disbursement Number",
                    placeholder: "WF/XX/XXXXX",
                    action_type: "wf",
                    wf_request_type: "one_time"
                });
            } else {
                await this.openActionPopup(ReceivingPopup, {
                    title: "Disbursement Number",
                    placeholder: "WF/XX/XXXXX",
                    action_type: "wf",
                    wf_request_type: "recurring"
                });
            }
        }
    },

    async handleWelfareReturn() {
        // First, ask for Return Type (One Time or Recurring)
        const { confirmed, payload: returnType } = await this.popup.add(
            SelectionPopup,
            {
                title: _t("Select Return Type"),
                list: [
                    { id: "one_time", label: _t("One Time Return"), item: "one_time" },
                    { id: "recurring", label: _t("Recurring Return"), item: "recurring" },
                ],
            },
        );

        if (!confirmed) return;

        // Ask for Welfare Form Number
        const { confirmed: confirmedNumber, payload: welfareNumber } = await this.popup.add(
            ReceivingPopup,
            {
                title: _t("Welfare Return"),
                placeholder: "Enter Welfare Form Number (e.g., WF-2024-001)",
                action_type: "wf_return",
            }
        );

        if (confirmedNumber && welfareNumber) {
            if (returnType === 'one_time') {
                await this.processOneTimeReturn(welfareNumber);
            } else {
                await this.processRecurringReturn(welfareNumber);
            }
        }
    },

    processOneTimeReturn(welfareNumber) {
        return this.processWelfareReturn(welfareNumber, 'one_time');
    },

    processRecurringReturn(welfareNumber) {
        return this.processWelfareReturn(welfareNumber, 'recurring');
    },

    /**
     * The pending Marfat lines of the request, taken back on the order. The
     * request comes from the server, or offline from the copy kept on this
     * POS; the server records the return when it receives the order.
     */
    async processWelfareReturn(welfareNumber, returnType) {
        const recurring = returnType === 'recurring';
        const message = async (title, label) => {
            await this.popup.add(SelectionPopup, { title, list: [{ id: "ok", label, item: "ok" }] });
        };
        try {
            const order = this.pos.get_order();
            const hasLoadedReturn = (
                order.extra_data &&
                order.extra_data.welfare_return &&
                order.extra_data.welfare_return.status === 'pending'
            ) || order.get_orderlines().some((line) => {
                const extras = line.get_extras ? line.get_extras() : {};
                return extras.is_welfare_return === true && extras.welfare_number === welfareNumber;
            });
            if (hasLoadedReturn) {
                this.env.services.notification.add(`A welfare return is already loaded on this order.`, { type: 'warning' });
                return;
            }

            const { request, offline } = await this.pos.bnWfFindRequest(welfareNumber);
            const lines = request && request.order_type === returnType
                ? (recurring ? request.recurring_lines : request.lines).filter(
                    (l) => l.state === 'pending' && l.payment_type === 'assigned_officer')
                : [];
            if (!lines.length) {
                await message(_t("No Eligible Lines"), offline && !request
                    ? _t(`${welfareNumber} is not on this POS (offline): it can be returned once the connection is back.`)
                    : _t(`No pending ${recurring ? 'recurring ' : ''}Marfat lines found for ${welfareNumber}`));
                return;
            }

            // each line's own product when it is loaded on this POS, else the
            // configured Welfare product named after it
            const fallback = lines.some((l) => !this.pos.db.get_product_by_id(l.product_id))
                ? await getConfiguredProduct(this, this.pos.company.welfare_product)
                : null;
            if (lines.some((l) => !this.pos.db.get_product_by_id(l.product_id)) && !fallback) {
                return;
            }

            const partner = request.donee_id && this.pos.db.get_partner_by_id(request.donee_id);
            if (partner) {
                order.set_partner(partner);
                this.env.services.notification.add(`Customer set to: ${partner.name}`, { type: 'info' });
            }

            if (!order.extra_data) {
                order.extra_data = {};
            }
            order.extra_data.welfare_return = {
                record_number: request.name,
                return_type: returnType,
                status: 'pending',
                line_model: recurring ? 'welfare.recurring.line' : 'welfare.line',
                line_ids: lines.map((line) => ({ id: line.id, amount: line.amount || 0 })),
            };

            for (const line of lines) {
                const own = this.pos.db.get_product_by_id(line.product_id);
                const product = own || fallback;
                const quantity = line.quantity || 1;
                await order.add_product(product, {
                    quantity,
                    price: (line.amount || 0) / quantity,
                    merge: false,
                    extras: {
                        is_welfare_return: true,
                        welfare_number: request.name,
                        welfare_line_id: line.id,
                        return_type: returnType,
                        ...(recurring ? { is_recurring_return: true } : {}),
                    },
                });
                if (!own) {
                    order.get_selected_orderline().full_product_name = `${fallback.display_name} - ${line.product_name}`;
                }
            }

            const totalAmount = lines.reduce((sum, l) => sum + (l.amount || 0), 0);
            await message(
                recurring ? _t("Recurring Return Lines Added") : _t("One Time Return Lines Added"),
                _t(`Added ${lines.length} ${recurring ? 'recurring ' : ''}line(s). Total Return Amount: ${totalAmount}`));
        } catch (error) {
            console.error("Welfare Return Error:", error);
            await message(_t("Error"), _t(`Error: ${error.message}`));
        }
    },
});
