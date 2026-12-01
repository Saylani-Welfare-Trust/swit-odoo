/** @odoo-module **/

import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { _t } from "@web/core/l10n/translation";

/**
 * The POS product named in a company setting (e.g. the Donation Home Service
 * charges product, the Medical Equipment security deposit product), or null
 * after an error popup. ``component``: a popup with pos, orm and popup.
 */
export async function getConfiguredProduct(component, productName) {
    const found = productName
        ? await component.orm.searchRead(
              "product.product",
              [["name", "=", productName], ["detailed_type", "=", "service"], ["available_in_pos", "=", true]],
              ["id"],
              { limit: 1 }
          )
        : [];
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
