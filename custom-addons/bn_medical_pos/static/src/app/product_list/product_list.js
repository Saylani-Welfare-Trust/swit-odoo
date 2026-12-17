/** @odoo-module */

import { ProductsWidget } from "@point_of_sale/app/screens/product_screen/product_list/product_list";
import { patch } from "@web/core/utils/patch";

patch(ProductsWidget.prototype, {
    /**
     * A medical counter shows every product of the selected category: also when the category
     * has sub-categories (bn_pos_customization lists products only in categories without any),
     * and past the first 100 (Odoo's limit, a new product often being after them).
     */
    get productsToDisplay() {
        const { db } = this.pos;
        const selectedId = this.pos.selectedCategoryId;
        if (!this.pos.config.is_medical_pos || this.searchWord !== "" || selectedId === db.root_category_id) {
            return super.productsToDisplay;
        }
        const hidden = new Set(this.getProductListToNotDisplay());
        const seen = new Set();
        const list = [];
        for (const id of db.product_by_category_id[selectedId] || []) {
            const product = db.product_by_id[id];
            if (
                !product ||
                seen.has(id) ||
                hidden.has(id) ||
                !product.active ||
                !product.available_in_pos ||
                db.product_ids_to_not_display.includes(id)
            ) {
                continue;
            }
            seen.add(id);
            list.push(product);
        }
        return list.sort((a, b) => a.display_name.localeCompare(b.display_name));
    },

    // A medical counter opens on a category: show the other categories next to it, so a category
    // switched on in Medical & Health > Configuration > Categories appears right away.
    getCategories() {
        const categories = super.getCategories(...arguments);
        const db = this.pos.db;
        const selectedId = this.pos.selectedCategoryId;
        if (
            !this.pos.config.is_medical_pos ||
            selectedId === db.root_category_id ||
            db.get_category_childs_ids(selectedId).length
        ) {
            return categories;
        }
        const shown = new Set(categories.map((category) => category.id));
        const siblings = db
            .get_category_childs_ids(db.get_category_parent_id(selectedId))
            .filter((id) => !shown.has(id))
            .map((id) => db.category_by_id[id])
            .filter(Boolean)
            .map((category) => ({
                id: category.id,
                name: category.name,
                icon: "",
                separator: "fa-caret-right",
                showSeparator: false,
                imageUrl:
                    category.has_image &&
                    `/web/image?model=pos.category&field=image_128&id=${category.id}&unique=${category.write_date}`,
            }));
        return [...categories, ...siblings];
    },
});
