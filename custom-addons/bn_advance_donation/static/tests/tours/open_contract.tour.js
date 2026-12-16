/** @odoo-module */

import { registry } from "@web/core/registry";

// Open Contract in the POS, like Donation In Kind: donor, Actions >
// Advance Donation opens the Open Contract form; pick two products, a
// Register Name, Save; the order gets the locked lines, the payment screen
// adds the Advance Donation line, validate, the receipt names the contract.
function pos() {
    return odoo.__WOWL_DEBUG__.root.env.services.pos;
}

function pickProduct(index, name) {
    return [
        {
            content: `line ${index}: search ${name}`,
            trigger: `.bn-oc-form .bn-oc-line:eq(${index}) .bn-oc-product-search`,
            run: `text ${name}`,
        },
        {
            content: `line ${index}: choose ${name}`,
            trigger: `.bn-oc-form .bn-oc-line:eq(${index}) .bn-oc-result:contains('${name}')`,
            run: function () {
                this.$anchor[0].dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
            },
        },
    ];
}

registry.category("web_tour.tours").add("bn_advance_donation_open_contract", {
    test: true,
    url: "/pos/ui",
    steps: () => [
        {
            content: "donor on the order; the products are loaded on this POS",
            trigger: ".product-screen",
            run: async () => {
                const service = pos();
                const donor = Object.values(service.db.partner_by_id).find((p) => p.name === "OCT Donor");
                service.get_order().set_partner(donor);
                for (const name of ["OCT Rice", "OCT Oil"]) {
                    const [id] = await service.orm.search("product.product", [["name", "=", name]]);
                    if (!service.db.get_product_by_id(id)) {
                        await service._addProducts([id], false);
                    }
                }
            },
        },
        { content: "open Actions", trigger: "button.control-button:contains('Actions')" },
        { content: "Advance Donation", trigger: ".popup button:contains('Advance Donation')" },
        {
            content: "the form shows the donor's contract",
            trigger: ".bn-oc-form .bn-oc-contract option:contains('Balance')",
            isCheck: true,
        },
        { content: "register name", trigger: ".bn-oc-form .bn-oc-favor", run: "text Ali Khan" },
        ...pickProduct(0, "OCT Rice"),
        { content: "remarks", trigger: ".bn-oc-form .bn-oc-line:eq(0) .bn-oc-remarks", run: "text Ward 3" },
        { content: "add a line", trigger: ".bn-oc-form .bn-oc-add" },
        ...pickProduct(1, "OCT Oil"),
        {
            content: "total from the contract",
            trigger: ".bn-oc-form .bn-oc-totals:contains('1,000.00')",
            isCheck: true,
        },
        { content: "save", trigger: ".bn-oc-form .bn-oc-save" },
        {
            content: "Advance Donation payment line added",
            trigger: ".payment-screen .paymentline:contains('Advance Donation')",
            run: () => {
                const order = pos().get_order();
                const lines = order.get_orderlines();
                if (lines.length !== 2 || lines.some((l) => l.bn_program !== "advance_donation_oc")) {
                    throw new Error("the form's lines are not on the order");
                }
                if ((order.extra_data.advance_donation_oc || {}).register_name !== "Ali Khan") {
                    throw new Error("the register name was not kept on the order");
                }
            },
        },
        { content: "validate", trigger: ".payment-screen .button.next.highlight" },
        {
            content: "receipt names the contract and the register name",
            trigger: ".receipt-screen .pos-receipt:contains('Open Contract'):contains('Ali Khan')",
            isCheck: true,
        },
    ],
});
