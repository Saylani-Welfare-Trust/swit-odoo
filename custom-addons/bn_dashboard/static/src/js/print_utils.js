/** @odoo-module **/

/**
 * Print a dashboard element using a temporary print portal under <body>.
 * This keeps normal document flow so multi-page pagination works in all
 * Chromium / Firefox browsers (no position:absolute clipping).
 *
 * @param {HTMLElement} element - Root element of the dashboard to print.
 * @param {string} [title="Dashboard Report"] - Document title during print.
 * @param {Function} [onAfterPrint] - Optional callback called after dialog closes.
 */
export function printDashboardElement(element, title = "Dashboard Report", onAfterPrint = null) {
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

    // Clone so we never mutate the live Owl DOM
    const clone = element.cloneNode(true);
    // Remove interactive buttons / filter bars from the clone
    clone.querySelectorAll(
        ".o_mgmt_filters, .o_mgmt_page_header button, .o_mgmt_card_header button, .o_mgmt_no_print"
    ).forEach((el) => el.remove());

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
            }
            /* Hide the entire Odoo app; show only our portal */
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
            }
            #bn-dashboard-print-portal .container-fluid {
                padding: 0 !important;
            }

            /* Header (print-friendly, no buttons) */
            #bn-dashboard-print-portal .o_mgmt_page_header {
                display: flex !important;
                justify-content: space-between !important;
                align-items: baseline !important;
                border-bottom: 2px solid #0d6efd !important;
                padding-bottom: 4px !important;
                margin-bottom: 8px !important;
            }
            #bn-dashboard-print-portal .o_mgmt_page_header h2 {
                font-size: 16px !important;
                margin: 0 !important;
                color: #0d6efd !important;
            }
            #bn-dashboard-print-portal .o_mgmt_page_header p {
                display: none !important;
            }
            #bn-dashboard-print-portal .o_mgmt_page_header button {
                display: none !important;
            }

            /* Groups */
            #bn-dashboard-print-portal .o_mgmt_group {
                border: 1px solid #d0d7de !important;
                border-radius: 6px !important;
                margin-bottom: 10px !important;
                break-inside: auto !important;
                page-break-inside: auto !important;
                box-shadow: none !important;
            }
            #bn-dashboard-print-portal .o_mgmt_group_toggle {
                display: flex !important;
                align-items: center !important;
                justify-content: space-between !important;
                width: 100% !important;
                background: #eef3fb !important;
                border: none !important;
                border-bottom: 1px solid #d0d7de !important;
                padding: 5px 8px !important;
                font-size: 11px !important;
                font-weight: 700 !important;
                color: #1f2a44 !important;
                cursor: default !important;
                pointer-events: none !important;
            }
            #bn-dashboard-print-portal .o_mgmt_group_toggle i.fa {
                font-size: 11px !important;
                width: 14px !important;
                height: 14px !important;
                line-height: 14px !important;
                margin-right: 4px !important;
            }
            #bn-dashboard-print-portal .o_mgmt_group_toggle .fa-chevron-up,
            #bn-dashboard-print-portal .o_mgmt_group_toggle .fa-chevron-down {
                display: none !important;
            }

            /* Cards grid: 2 cards per row on A4 landscape */
            #bn-dashboard-print-portal .o_mgmt_cards_grid {
                display: grid !important;
                grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
                gap: 8px !important;
                padding: 8px !important;
            }
            #bn-dashboard-print-portal .o_mgmt_cards_grid > div {
                width: 100% !important;
                max-width: none !important;
                min-width: 0 !important;
            }

            /* Card */
            #bn-dashboard-print-portal .o_mgmt_card {
                border: 1px solid #d0d7de !important;
                border-radius: 6px !important;
                box-shadow: none !important;
                break-inside: avoid !important;
                page-break-inside: avoid !important;
                margin: 0 !important;
                background: #fff !important;
            }
            #bn-dashboard-print-portal .o_mgmt_card_header {
                display: flex !important;
                align-items: center !important;
                justify-content: space-between !important;
                background: #f6f8fa !important;
                border-bottom: 1px solid #d0d7de !important;
                padding: 4px 8px !important;
            }
            #bn-dashboard-print-portal .o_mgmt_card_header h4 {
                font-size: 11px !important;
                font-weight: 700 !important;
                margin: 0 !important;
                color: #1f2a44 !important;
            }
            #bn-dashboard-print-portal .o_mgmt_card_header i.fa {
                font-size: 11px !important;
                width: 14px !important;
                height: 14px !important;
                line-height: 14px !important;
            }
            #bn-dashboard-print-portal .o_mgmt_card_header button,
            #bn-dashboard-print-portal .o_mgmt_card_header .btn {
                display: none !important;
            }

            /* Metric tiles */
            #bn-dashboard-print-portal .o_mgmt_metrics_grid {
                display: grid !important;
                grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
                gap: 5px !important;
                padding: 6px !important;
            }
            #bn-dashboard-print-portal .o_mgmt_metric {
                border: 1px solid #e5e7eb !important;
                border-radius: 5px !important;
                background: #fafbfc !important;
                padding: 5px 6px !important;
                min-width: 0 !important;
                display: flex !important;
                flex-direction: column !important;
                justify-content: space-between !important;
                text-align: left !important;
                box-shadow: none !important;
            }
            #bn-dashboard-print-portal .o_mgmt_metric_label {
                font-size: 8.5px !important;
                color: #57606a !important;
                text-transform: uppercase !important;
                letter-spacing: 0.02em !important;
                white-space: normal !important;
                word-break: break-word !important;
            }
            #bn-dashboard-print-portal .o_mgmt_metric_value {
                font-size: 11px !important;
                font-weight: 700 !important;
                color: #1f2a44 !important;
                margin-top: 2px !important;
                white-space: normal !important;
                word-break: break-all !important;
                overflow-wrap: anywhere !important;
            }
            #bn-dashboard-print-portal .o_mgmt_metric_amount {
                font-size: 8.5px !important;
                color: #0d6efd !important;
                margin-top: 2px !important;
                white-space: normal !important;
                word-break: break-all !important;
            }
            #bn-dashboard-print-portal .o_mgmt_metric_amount strong {
                font-size: 9px !important;
                color: #1f2a44 !important;
            }
            #bn-dashboard-print-portal .o_mgmt_metric_button {
                cursor: default !important;
            }
            #bn-dashboard-print-portal .o_mgmt_metric_button .small {
                font-size: 8px !important;
                color: #0d6efd !important;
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

    // Wait for two animation frames so fonts/layout settle before print dialog
    window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => {
            try {
                window.print();
            } catch (error) {
                cleanup();
                console.error("Dashboard print failed:", error);
            }
        });
    });
}