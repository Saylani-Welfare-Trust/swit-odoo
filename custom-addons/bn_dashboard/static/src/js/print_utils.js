/** @odoo-module **/

/**
 * Auto-discover the currently visible dashboard root element.
 * Fallback used when the caller passes an invalid element — Owl 2 does not
 * populate `this.el` automatically, so several dashboards still pass `undefined`.
 */
function findDashboardRoot() {
    // 1. Known root classes (most specific first)
    const knownSelectors = [
        ".o_management_dashboard",
        ".o_bn_balance_sheet",
        ".o_bn_purchase_dashboard",
        ".o_treasury_dashboard",
        ".o_treasury_dash",
        ".o_donation_box_dashboard",
        ".o_donation_dash",
        ".o_donation_in_kind_dashboard",
        ".o_donation_inflow_dashboard",
        ".o_pos_dashboard",
        ".o_pos_order_dashboard",
        ".o_profit_loss_dashboard",
        ".o_livestock_dashboard",
        ".o_shariah_dashboard",
        ".o_balance_sheet_dashboard",
        ".o_profile_management_dashboard",
        ".o_server_status_dashboard",
    ];
    for (const sel of knownSelectors) {
        const el = document.querySelector(sel);
        if (el && el.isConnected) return el;
    }

    // 2. Any connected element whose class contains "dashboard"
    const candidates = document.querySelectorAll('[class*="dashboard"]');
    for (const el of candidates) {
        if (!el.isConnected || el.childElementCount === 0) continue;
        // Prefer classes that start with "o_" (Odoo convention)
        const hasOdooClass = Array.from(el.classList).some((c) =>
            /^o_.*dashboard/i.test(c)
        );
        if (hasOdooClass) return el;
    }

    // 3. Final fallback: the Odoo action container (guaranteed to exist)
    return (
        document.querySelector(".o_action_manager > .o_action") ||
        document.querySelector(".o_action_manager") ||
        null
    );
}

/**
 * Print a dashboard element using a temporary print portal under <body>.
 * Normal document flow is preserved so multi-page pagination works correctly.
 *
 * @param {HTMLElement} [element] - Dashboard root. If null/undefined, auto-discovered.
 * @param {string} [title="Dashboard Report"] - Document title during print.
 * @param {Function} [onAfterPrint] - Optional callback after the print dialog closes.
 */
export function printDashboardElement(
    element,
    title = "Dashboard Report",
    onAfterPrint = null
) {
    // Auto-discover if the caller passed nothing usable
    if (!element || !element.isConnected) {
        element = findDashboardRoot();
    }
    if (!element || !element.isConnected) {
        console.warn("Dashboard print: target element is not available.");
        return;
    }
    if (document.body.classList.contains("bn-dashboard-printing")) {
        return;
    }

    const previousTitle = document.title;
    const portal = document.createElement("div");
    portal.id = "bn-dashboard-print-portal";
    portal.className = "bn-dashboard-print-portal";

    // Clone the dashboard, strip interactive chrome
    const clone = element.cloneNode(true);
    clone
        .querySelectorAll(
            "button, .btn, .d-print-none, .o_bn_dashboard_print_button, " +
                "input, select, textarea, .o_mgmt_filters, .o_mgmt_no_print"
        )
        .forEach((el) => el.remove());
    // Remove inline <style> tags (runtime CSS is injected below)
    clone.querySelectorAll("style").forEach((el) => el.remove());

    portal.appendChild(clone);
    document.body.appendChild(portal);

    const style = document.createElement("style");
    style.id = "bn-dashboard-print-runtime-style";
    style.textContent = `
        @page {
            size: A4 landscape;
            margin: 10mm;
        }
        @media print {
            html, body {
                background: #fff !important;
                -webkit-print-color-adjust: exact !important;
                print-color-adjust: exact !important;
                height: auto !important;
                overflow: visible !important;
            }
            body.bn-dashboard-printing > *:not(#bn-dashboard-print-portal) {
                display: none !important;
            }
            #bn-dashboard-print-portal {
                display: block !important;
                position: static !important;
                width: 100% !important;
                margin: 0 !important;
                padding: 0 !important;
                color: #111 !important;
                font-size: 10px !important;
                line-height: 1.3 !important;
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
                    "Helvetica Neue", Arial, sans-serif !important;
            }
            #bn-dashboard-print-portal .container-fluid {
                padding: 0 !important;
                margin: 0 !important;
            }
            /* Hide controls that should never print */
            #bn-dashboard-print-portal button,
            #bn-dashboard-print-portal .btn,
            #bn-dashboard-print-portal .d-print-none,
            #bn-dashboard-print-portal .o_bn_dashboard_print_button,
            #bn-dashboard-print-portal input,
            #bn-dashboard-print-portal select,
            #bn-dashboard-print-portal textarea {
                display: none !important;
            }
            /* Avoid cards/tables breaking across pages */
            #bn-dashboard-print-portal .card,
            #bn-dashboard-print-portal .o_dashboard_card,
            #bn-dashboard-print-portal tr {
                break-inside: avoid !important;
                page-break-inside: avoid !important;
                box-shadow: none !important;
            }
            /* Fit charts / images */
            #bn-dashboard-print-portal canvas,
            #bn-dashboard-print-portal svg,
            #bn-dashboard-print-portal img {
                max-width: 100% !important;
                height: auto !important;
            }
            /* Rows become 2-column grid in print */
            #bn-dashboard-print-portal .row {
                display: grid !important;
                grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
                gap: 8px !important;
                margin: 0 !important;
            }
            /* Tidy large headings/numbers */
            #bn-dashboard-print-portal h1,
            #bn-dashboard-print-portal h2 {
                font-size: 16px !important;
                margin: 0 0 6px 0 !important;
            }
            #bn-dashboard-print-portal h3,
            #bn-dashboard-print-portal h4 {
                font-size: 12px !important;
                margin: 0 0 4px 0 !important;
            }
            #bn-dashboard-print-portal .display-1,
            #bn-dashboard-print-portal .display-2,
            #bn-dashboard-print-portal .display-3,
            #bn-dashboard-print-portal .display-4 {
                font-size: 18px !important;
            }
            /* Long currency values wrap */
            #bn-dashboard-print-portal td,
            #bn-dashboard-print-portal th,
            #bn-dashboard-print-portal .card-body {
                word-break: break-word !important;
                overflow-wrap: anywhere !important;
            }
        }
    `;

    document.head.appendChild(style);
    document.body.classList.add("bn-dashboard-printing");
    document.title = title;

    let cleaned = false;
    const cleanup = () => {
        if (cleaned) return;
        cleaned = true;
        portal.remove();
        style.remove();
        document.body.classList.remove("bn-dashboard-printing");
        document.title = previousTitle;
        window.removeEventListener("afterprint", cleanup);
        if (typeof onAfterPrint === "function") {
            try {
                onAfterPrint();
            } catch (e) {
                console.error("Dashboard print cleanup callback failed:", e);
            }
        }
    };

    window.addEventListener("afterprint", cleanup, { once: true });
    window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => {
            try {
                window.print();
            } catch (e) {
                cleanup();
                console.error("Dashboard print failed:", e);
            }
        });
    });
}