/** @odoo-module */

import { registry } from "@web/core/registry";

// Open Contract paid in the POS: donor + two products, Actions > Advance
// Donation, pick the contract, the payment screen adds the Advance Donation
// line, validate, the receipt names the contract.
function pos() {
    return odoo.__WOWL_DEBUG__.root.env.services.pos;
}

registry.category("web_tour.tours").add("bn_advance_donation_open_contract", {
    test: true,
    url: "/pos/ui",
    steps: () => [
        {
            content: "donor and products on the order",
            trigger: ".product-screen",
            run: async () => {
                const service = pos();
                const donor = Object.values(service.db.partner_by_id).find((p) => p.name === "OCT Donor");
                const order = service.get_order();
                order.set_partner(donor);
                for (const name of ["OCT Rice", "OCT Oil"]) {
                    const [id] = await service.orm.search("product.product", [["name", "=", name]]);
                    if (!service.db.get_product_by_id(id)) {
                        // a shop that limits the products it loads: fetch it
                        await service._addProducts([id], false);
                    }
                    order.add_product(service.db.get_product_by_id(id), { quantity: 1, merge: false });
                }
            },
        },
        {
            content: "order has the donor and two lines",
            trigger: ".product-screen .orderline:contains('OCT Oil')",
            isCheck: true,
        },
        { content: "open Actions", trigger: "button.control-button:contains('Actions')" },
        { content: "Advance Donation", trigger: ".popup button:contains('Advance Donation')" },
        { content: "pick the contract", trigger: ".popup .selection-item:contains('Available')" },
        {
            content: "contract kept on the order",
            trigger: ".product-screen",
            run: () => {
                if (!(pos().get_order().extra_data || {}).advance_donation_oc) {
                    throw new Error("the contract was not kept on the order");
                }
            },
        },
        { content: "pay", trigger: ".pay-order-button" },
        {
            content: "Advance Donation payment line added",
            trigger: ".payment-screen .paymentline:contains('Advance Donation')",
            isCheck: true,
        },
        { content: "validate", trigger: ".payment-screen .button.next.highlight" },
        {
            content: "receipt names the contract",
            trigger: ".receipt-screen .pos-receipt:contains('Open Contract')",
            isCheck: true,
        },
    ],
});
