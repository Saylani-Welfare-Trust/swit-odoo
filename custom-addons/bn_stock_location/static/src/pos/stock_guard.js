/** @odoo-module */
/* Stop Negative Stock at the Point of Sale: each storable product shows what
 * its stock location can still give; a product with nothing left is greyed
 * out and cannot be added, and no line may ask for more than is left.
 * A line whose goods are moved by its program, not taken from this POS's
 * stock (bn_stock_elsewhere, e.g. Medical Equipment delivered from the
 * program's location), is not counted. */

import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { Orderline } from "@point_of_sale/app/store/models";
import { ProductCard } from "@point_of_sale/app/generic_components/product_card/product_card";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { formatFloat } from "@web/core/utils/numbers";

// the mark survives a reload of an unsent order
patch(Orderline.prototype, {
    export_as_JSON() {
        const json = super.export_as_JSON(...arguments);
        if (this.bn_stock_elsewhere) {
            json.bn_stock_elsewhere = true;
        }
        return json;
    },
    init_from_JSON(json) {
        super.init_from_JSON(...arguments);
        this.bn_stock_elsewhere = Boolean(json.bn_stock_elsewhere);
    },
});

patch(ProductCard, {
    props: { ...ProductCard.props, bnStock: { type: Object, optional: true } },
});

patch(PosStore.prototype, {
    async setup() {
        // quantities of the orders finished (and removed) on this terminal
        // since the products were loaded: no longer in the order list
        this.bnConsumed = {};
        return await super.setup(...arguments);
    },
    bnStopNegativeStock() {
        return Boolean(this.company && this.company.stop_negative_stock);
    },
    bnTracksStock(product) {
        return Boolean(product && product.bn_tracks_stock);
    },
    /** Quantity of ``product`` in the orders of this terminal, except ``exceptLine``. */
    bnQtyInOrders(product, exceptLine = null) {
        let qty = 0;
        for (const order of this.get_order_list()) {
            for (const line of order.get_orderlines()) {
                if (line !== exceptLine && line.product.id === product.id && !line.bn_stock_elsewhere) {
                    qty += line.get_quantity();
                }
            }
        }
        return qty;
    },
    /** What is left of ``product`` for this terminal, ``exceptLine`` not counted. */
    bnAvailable(product, exceptLine = null) {
        return (
            (product.bn_available_qty || 0) -
            (this.bnConsumed[product.id] || 0) -
            this.bnQtyInOrders(product, exceptLine)
        );
    },
    bnStockInfo(product) {
        if (!this.bnTracksStock(product)) {
            return undefined;
        }
        const left = this.bnAvailable(product);
        const unit = product.get_unit();
        return {
            text: `${formatFloat(left)} ${unit ? unit.name : ""}`,
            disabled: this.bnStopNegativeStock() && left <= 0,
        };
    },
    /** True when ``quantity`` more of ``product`` can be sold (no popup). */
    bnCanTake(product, quantity, exceptLine = null) {
        if (!this.bnStopNegativeStock() || !this.bnTracksStock(product) || quantity <= 0) {
            return true;
        }
        const unit = product.get_unit();
        const rounding = (unit && unit.rounding) || 0.0001;
        return quantity - this.bnAvailable(product, exceptLine) < rounding / 2;
    },
    bnRefuse(product, exceptLine = null) {
        const left = Math.max(this.bnAvailable(product, exceptLine), 0);
        const unit = product.get_unit();
        this.popup.add(ErrorPopup, {
            title: _t("Not enough stock"),
            body: _t(
                "%(product)s: only %(left)s %(unit)s left at this point of sale (Stop Negative Stock is on).",
                {
                    product: product.display_name,
                    left: formatFloat(left),
                    unit: unit ? unit.name : "",
                }
            ),
        });
    },
    async addProductFromUi(product, options) {
        const quantity = options && options.quantity !== undefined ? options.quantity : 1;
        if (!this.bnCanTake(product, quantity)) {
            this.bnRefuse(product);
            return false;
        }
        return super.addProductFromUi(...arguments);
    },
    removeOrder(order) {
        if (order && order.finalized) {
            for (const line of order.get_orderlines()) {
                if (line.bn_stock_elsewhere) {
                    continue;
                }
                this.bnConsumed[line.product.id] =
                    (this.bnConsumed[line.product.id] || 0) + line.get_quantity();
            }
        }
        return super.removeOrder(...arguments);
    },
});

patch(ProductScreen.prototype, {
    _setValue(val) {
        let line = this.currentOrder.get_selected_orderline();
        if (line && line.comboParent) {
            line = line.comboParent;
        }
        if (line && this.pos.numpadMode === "quantity" && val !== "remove" && val !== "") {
            const quantity = parseFloat(val);
            if (!isNaN(quantity) && !this.pos.bnCanTake(line.product, quantity, line)) {
                this.pos.bnRefuse(line.product, line);
                this.numberBuffer.reset();
                return;
            }
        }
        return super._setValue(...arguments);
    },
});

patch(PaymentScreen.prototype, {
    async _isOrderValid(isForceValidate) {
        const order = this.currentOrder;
        const wanted = new Map();
        for (const line of order.get_orderlines()) {
            if (line.bn_stock_elsewhere) {
                continue;
            }
            wanted.set(line.product, (wanted.get(line.product) || 0) + line.get_quantity());
        }
        for (const [product, quantity] of wanted) {
            // what the other orders leave for this one
            const others =
                (product.bn_available_qty || 0) -
                (this.pos.bnConsumed[product.id] || 0) -
                (this.pos.bnQtyInOrders(product) - quantity);
            const unit = product.get_unit();
            const rounding = (unit && unit.rounding) || 0.0001;
            if (
                this.pos.bnStopNegativeStock() &&
                this.pos.bnTracksStock(product) &&
                quantity > 0 &&
                quantity - others >= rounding / 2
            ) {
                this.popup.add(ErrorPopup, {
                    title: _t("Not enough stock"),
                    body: _t(
                        "%(product)s: %(quantity)s %(unit)s in this order, only %(left)s left at this point of sale (Stop Negative Stock is on).",
                        {
                            product: product.display_name,
                            quantity: formatFloat(quantity),
                            left: formatFloat(Math.max(others, 0)),
                            unit: unit ? unit.name : "",
                        }
                    ),
                });
                return false;
            }
        }
        return super._isOrderValid(...arguments);
    },
});
