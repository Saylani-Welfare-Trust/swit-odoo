/** @odoo-module **/

// Process products (Donation Home Service charges, Microfinance Installment,
// security deposits, Welfare, Donation Box): set in the company settings and
// added only by their program's POS Action, from its document. The server
// marks them (product.bn_pos_process: the action's name); here they are kept
// off the product list and search, and a click or barcode scan is refused.
// The POS Actions add them with order.add_product, which is not affected.

import { PosStore } from "@point_of_sale/app/store/pos_store";
import { ProductsWidget } from "@point_of_sale/app/screens/product_screen/product_list/product_list";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

export function refuseProcessProduct(popup, product) {
    if (!product?.bn_pos_process) {
        return false;
    }
    popup.add(ErrorPopup, {
        title: _t("Not sold directly"),
        body: _t(
            "%s is added only through the Actions button (%s), from its document.",
            product.display_name,
            product.bn_pos_process
        ),
    });
    return true;
}

patch(ProductsWidget.prototype, {
    getProductListToNotDisplay() {
        return [...super.getProductListToNotDisplay(...arguments), ...(this.pos.bnProcessProductIds || [])];
    },
});

patch(PosStore.prototype, {
    // collected as products load (at start, in the background, from a search)
    _loadProductProduct(products) {
        const result = super._loadProductProduct(...arguments);
        const ids = new Set(this.bnProcessProductIds || []);
        for (const product of products || []) {
            if (product.bn_pos_process) {
                ids.add(product.id);
            }
        }
        this.bnProcessProductIds = [...ids];
        return result;
    },
    async addProductToCurrentOrder(product, options = {}) {
        const record = Number.isInteger(product) ? this.db.get_product_by_id(product) : product;
        if (refuseProcessProduct(this.popup, record)) {
            return false;
        }
        return super.addProductToCurrentOrder(...arguments);
    },
});

patch(ProductScreen.prototype, {
    async _barcodeProductAction(code) {
        const product = await this._getProductByBarcode(code);
        if (refuseProcessProduct(this.popup, product)) {
            return;
        }
        return super._barcodeProductAction(...arguments);
    },
});
