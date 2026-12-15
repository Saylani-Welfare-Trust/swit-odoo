/** @odoo-module **/

import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { _t } from "@web/core/l10n/translation";
import { ConnectionLostError } from "@web/core/network/rpc_service";

/**
 * The POS product named in a company setting (e.g. the Donation Home Service
 * charges product, the Medical Equipment security deposit product), or null
 * after an error popup. ``component``: a popup with pos, orm and popup.
 * Looked up first among the products loaded with the POS, so it works offline.
 */
export async function getConfiguredProduct(component, productName) {
    // loaded with the POS (hidden from its product list): found offline too
    const loaded = productName && Object.values(component.pos.db.product_by_id || {}).find(
        (p) => p.display_name === productName || p.name === productName
    );
    if (loaded) {
        return loaded;
    }
    let found = [];
    if (productName) {
        try {
            found = await component.orm.searchRead(
                "product.product",
                [["name", "=", productName], ["detailed_type", "=", "service"], ["available_in_pos", "=", true]],
                ["id"],
                { limit: 1 }
            );
        } catch (error) {
            // offline: not among the loaded products, so not found
            if (!(error instanceof ConnectionLostError || error?.name === "ConnectionLostError")) {
                throw error;
            }
        }
    }
    const product = found.length ? component.pos.db.get_product_by_id(found[0].id) : null;
    if (!product) {
        component.popup.add(ErrorPopup, {
            title: _t("Error"),
            body: found.length
                ? _t("%s product not loaded in POS session.", productName)
                : _t("%s not found or not available in POS.", productName || _t("The configured product")),
        });
    }
    return product;
}
