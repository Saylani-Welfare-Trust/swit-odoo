/** @odoo-module */
/* Sell in a packaging (e.g. Carton of 10): the "Unit" button sets the
 * selected line's packaging; the number pad then counts packs. The line keeps
 * its quantity in the product's unit, so stock, prices and Stop Negative Stock
 * work on units; the line and the receipt show packs. Loaded after
 * stock_guard.js: its quantity check sees the quantity in units. */

import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { Component } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { formatFloat } from "@web/core/utils/numbers";
import { Orderline } from "@point_of_sale/app/store/models";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { SelectionPopup } from "@point_of_sale/app/utils/input_popups/selection_popup";
import { usePos } from "@point_of_sale/app/store/pos_hook";

function packagingOf(product, id) {
    return (product && product.bn_packagings || []).find((p) => p.id === id) || null;
}

patch(Orderline.prototype, {
    setup() {
        super.setup(...arguments);
        this.bn_packaging = this.bn_packaging || null;
    },
    init_from_JSON(json) {
        super.init_from_JSON(...arguments);
        this.bn_packaging = packagingOf(this.product, json.bn_packaging_id);
    },
    export_as_JSON() {
        const json = super.export_as_JSON(...arguments);
        json.bn_packaging_id = this.bn_packaging ? this.bn_packaging.id : false;
        return json;
    },
    clone() {
        const line = super.clone(...arguments);
        line.bn_packaging = this.bn_packaging;
        return line;
    },
    can_be_merged_with(orderline) {
        if ((this.bn_packaging && this.bn_packaging.id) !== (orderline.bn_packaging && orderline.bn_packaging.id)) {
            return false;
        }
        return super.can_be_merged_with(...arguments);
    },
    getDisplayData() {
        const data = super.getDisplayData(...arguments);
        const pack = this.bn_packaging;
        if (pack && pack.qty) {
            data.qty = formatFloat(this.get_quantity() / pack.qty);
            data.unit = `${pack.name} (${formatFloat(pack.qty)} ${this.get_unit().name})`;
            data.unitPrice = this.env.utils.formatCurrency(this.get_unit_display_price() * pack.qty);
        }
        return data;
    },
});

patch(ProductScreen.prototype, {
    _setValue(val) {
        let line = this.currentOrder.get_selected_orderline();
        if (line && line.comboParent) {
            line = line.comboParent;
        }
        const pack = line && line.bn_packaging;
        if (pack && pack.qty && this.pos.numpadMode === "quantity" && val !== "remove" && val !== "") {
            const packs = parseFloat(val);
            if (!isNaN(packs)) {
                val = String(packs * pack.qty);
            }
        }
        return super._setValue(val);
    },
});

export class BnUnitButton extends Component {
    static template = "bn_stock_location.BnUnitButton";

    setup() {
        this.pos = usePos();
        this.popup = useService("popup");
    }
    get line() {
        return this.pos.get_order() && this.pos.get_order().get_selected_orderline();
    }
    async onClick() {
        const line = this.line;
        if (!line) {
            return;
        }
        const product = line.get_product();
        const unit = line.get_unit();
        const list = [{ id: 0, label: unit ? unit.name : _t("Unit"), item: null,
                        isSelected: !line.bn_packaging }].concat(
            (product.bn_packagings || []).map((pack) => ({
                id: pack.id, label: `${pack.name} (${formatFloat(pack.qty)} ${unit ? unit.name : ""})`,
                item: pack, isSelected: line.bn_packaging && line.bn_packaging.id === pack.id,
            }))
        );
        const { confirmed, payload } = await this.popup.add(SelectionPopup, {
            title: _t("Sell %s in", product.display_name), list,
        });
        if (!confirmed) {
            return;
        }
        const packs = line.bn_packaging ? line.get_quantity() / line.bn_packaging.qty : line.get_quantity();
        const quantity = (payload ? payload.qty : 1) * (packs || 1);
        // the quantity check (Stop Negative Stock) on the new quantity in units
        if (this.pos.bnCanTake && !this.pos.bnCanTake(product, quantity, line)) {
            this.pos.bnRefuse(product, line);
            return;
        }
        line.bn_packaging = payload || null;
        line.set_quantity(quantity);
    }
}

ProductScreen.addControlButton({
    component: BnUnitButton,
    condition: function () {
        const line = this.pos.get_order() && this.pos.get_order().get_selected_orderline();
        return Boolean(line && (line.get_product().bn_packagings || []).length);
    },
});
