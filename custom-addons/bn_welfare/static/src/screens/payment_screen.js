/** @odoo-module **/

import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";

// Welfare disbursements (money out) and returns (money back) at the POS.
// Online, the lines are checked on the server before the payment is validated
// (offline, the copy kept on this POS was checked when they were loaded). The
// server applies the payment / return to the request when it receives the
// order (pos.order._process_order), also for an order saved offline.
patch(PaymentScreen.prototype, {
    /**
     * HOD welfare lines the cashier deleted from the order are not disbursed:
     * drop them from the welfare data and keep their ids to cancel them on the request.
     */
    _dropDeletedWelfareHodLines(order, welfareData) {
        const keptIds = order.get_orderlines().map((line) => line.welfare_hod_line_id).filter(Boolean);
        const deletedIds = (welfareData.welfare_line_ids || [])
            .filter((line) => line.is_hod && !keptIds.includes(line.id))
            .map((line) => line.id);
        if (!deletedIds.length) {
            return;
        }
        welfareData.welfare_line_ids = welfareData.welfare_line_ids.filter((line) => !deletedIds.includes(line.id));
        welfareData.disbursed_line_ids = (welfareData.disbursed_line_ids || []).filter((line) => !deletedIds.includes(line.id));
        welfareData.removed_hod_line_ids = [...(welfareData.removed_hod_line_ids || []), ...deletedIds];
    },

    _welfarePayment(order) {
        const wf = order && order.extra_data && order.extra_data.welfare;
        if (!wf || wf.is_welfare_order !== true || wf.disbursement_status === 'completed') {
            return null;
        }
        if (!wf.is_recurring) {
            this._dropDeletedWelfareHodLines(order, wf);
        }
        const lines = (wf.is_recurring ? wf.recurring_line_ids : wf.welfare_line_ids) || [];
        return {
            data: wf,
            model: wf.is_recurring ? 'welfare.recurring.line' : 'welfare.line',
            ids: lines.map((l) => l.id).filter(Boolean),
        };
    },

    _welfareReturns(order) {
        const returns = [];
        const seen = new Set();
        const add = (model, id, number, type) => {
            const key = `${model}-${id}`;
            if (id && !seen.has(key)) {
                seen.add(key);
                returns.push({ model, id, number: number || '', type: type || 'one_time' });
            }
        };
        const data = order && order.extra_data && order.extra_data.welfare_return;
        if (data && data.status !== 'completed') {
            const model = data.line_model || (data.return_type === 'recurring' ? 'welfare.recurring.line' : 'welfare.line');
            for (const line of data.line_ids || []) {
                add(model, line.id, data.record_number, data.return_type);
            }
        }
        for (const line of order ? order.get_orderlines() : []) {
            const extras = line.get_extras ? line.get_extras() : {};
            if (extras && extras.is_welfare_return === true) {
                add(extras.return_type === 'recurring' ? 'welfare.recurring.line' : 'welfare.line',
                    extras.welfare_line_id, extras.welfare_number, extras.return_type);
            }
        }
        return returns;
    },

    async validateOrder(isForceValidate) {
        const order = this.currentOrder;
        const payment = this._welfarePayment(order);
        const returns = this._welfareReturns(order);

        if (payment && payment.ids.length) {
            try {
                await this.env.services.orm.call(payment.model, 'pos_check_payable', [payment.ids]);
            } catch (error) {
                if (!isConnectionLost(error)) {
                    await this.popup.add(ErrorPopup, {
                        title: _t("Welfare Payment Blocked"),
                        body: (error.data && error.data.message) || error.message || _t("This welfare payment cannot be processed."),
                    });
                    return;
                }
            }
            order.set_source_document(payment.data.record_number);
        }

        for (const ret of returns) {
            let line;
            try {
                [line] = await this.env.services.orm.read(ret.model, [ret.id], ['state', 'payment_type']);
            } catch (error) {
                if (!isConnectionLost(error)) {
                    throw error;
                }
                break; // offline: checked on the copy kept on this POS
            }
            if (!line || line.state !== 'pending' || line.payment_type !== 'assigned_officer') {
                await this.popup.add(ErrorPopup, {
                    title: _t("Welfare Return Blocked"),
                    body: `Welfare ${ret.number}: only pending Marfat lines can be returned.`,
                });
                return;
            }
        }

        const result = await super.validateOrder(...arguments);
        if (!order.finalized || (!(payment && payment.ids.length) && !returns.length)) {
            return result;
        }
        // applied by the server with the order; the copy kept here is updated now
        this.pos.bnWfPaidHere(order.extra_data || {});
        if (payment && payment.ids.length) {
            payment.data.disbursement_status = 'completed';
        }
        const returnData = order.extra_data && order.extra_data.welfare_return;
        if (returnData && returns.length) {
            returnData.status = 'completed';
        }
        return result;
    },
});
