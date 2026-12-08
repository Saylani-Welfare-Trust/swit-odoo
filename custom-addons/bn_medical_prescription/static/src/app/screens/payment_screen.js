/** @odoo-module */

import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { RPCError } from "@web/core/network/rpc_service";
import { isConnectionLost } from "@bn_pos_customization/offline/offline_partner";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

patch(PaymentScreen.prototype, {
    async validateOrder(isForceValidate) {
        const order = this.currentOrder;
        if (order?.medical_prescription_id) {
            try {
                // billed meanwhile at another counter, or cancelled?
                await this.env.services.orm.silent.call("pos.session", "pos_check_medical_prescription", [
                    [this.pos.pos_session.id],
                    order.medical_prescription_id,
                    order.get_partner()?.id || false,
                ]);
            } catch (error) {
                // offline, the order is billed when it syncs
                if (!isConnectionLost(error)) {
                    await this.popup.add(ErrorPopup, {
                        title: _t("Prescription can't be billed"),
                        body: error instanceof RPCError ? error.data.message : String(error),
                    });
                    return;
                }
            }
        }
        const result = await super.validateOrder(...arguments);
        if (order?.medical_prescription_id && order.finalized) {
            this.pos.bnMedicalBilledHere(order.medical_prescription_id);
        }
        return result;
    },

    /** The paid till made its draft prescription on the server: print its number */
    async afterOrderValidation() {
        const order = this.currentOrder;
        if (order?.medical_doctor_id && !order.medical_prescription_id && order.server_id) {
            try {
                order.medical_till_name = await this.env.services.orm.silent.call(
                    "pos.session",
                    "pos_get_till_prescription",
                    [[this.pos.pos_session.id], order.server_id]
                );
            } catch (error) {
                // the till is paid: it prints without the number
                console.warn("Medical & Health: prescription number not loaded", error);
            }
        }
        return super.afterOrderValidation(...arguments);
    },
});
