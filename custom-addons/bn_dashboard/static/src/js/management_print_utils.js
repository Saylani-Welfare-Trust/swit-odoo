/** @odoo-module **/

/**
 * Print the Management Dashboard using a temporary print portal under <body>.
 * Normal document flow is preserved so multi-page pagination works correctly.
 *
 * @param {HTMLElement} element - Root element of the Management Dashboard.
 * @param {string} [title="Management Dashboard Report"]
 * @param {Function} [onAfterPrint] - Called after the print dialog closes.
 */
export function printManagementDashboard(
    element,
    title = "Management Dashboard Report",
    onAfterPrint = null
) {
    if (!element || !element.isConnected) {
        console.warn("Management print: target element is not available.");
        return;
    }
    if (document.body.classList.contains("bn-mgmt-printing")) {
        return;
    }

    const previousTitle = document.title;
    const portal = document.createElement("div");
    portal.id = "bn-mgmt-print-portal";
    portal.className = "bn-mgmt-print-portal";

    // ---- Clone and clean the dashboard ----
    const clone = element.cloneNode(true);

    // Remove filter card and all interactive buttons except metric buttons
    clone
        .querySelectorAll(
            ".o_mgmt_filters, .o_mgmt_page_header button, .o_mgmt_no_print, .o_mgmt_card_header button"
        )
        .forEach((el) => el.remove());

    // Remove inline <style> tags from the clone (runtime styles are injected below)
    clone.querySelectorAll("style").forEach((el) => el.remove());

    // Remove chevron icons so cards/groups look static in print
    clone
        .querySelectorAll(
            ".o_mgmt_group_toggle i.fa-chevron-up, .o_mgmt_group_toggle i.fa-chevron-down, " +
                ".o_mgmt_card_title i.fa-chevron-up, .o_mgmt_card_title i.fa-chevron-down"
        )
        .forEach((el) => el.remove());

    portal.appendChild(clone);
    document.body.appendChild(portal);

    // ---- Runtime print CSS ----
    const style = document.createElement("style");
    style.id = "bn-mgmt-print-runtime-style";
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

            /* Hide entire Odoo app; show only our portal */
            body.bn-mgmt-printing > *:not(#bn-mgmt-print-portal) {
                display: none !important;
            }

            #bn-mgmt-print-portal {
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

            #bn-mgmt-print-portal .container-fluid {
                padding: 0 !important;
                margin: 0 !important;
            }

            /* Page header */
            #bn-mgmt-print-portal .o_mgmt_page_header {
                display: flex !important;
                justify-content: space-between !important;
                align-items: baseline !important;
                border-bottom: 2px solid #0d6efd !important;
                padding-bottom: 4px !important;
                margin-bottom: 8px !important;
            }
            #bn-mgmt-print-portal .o_mgmt_page_header h2 {
                font-size: 16px !important;
                margin: 0 !important;
                color: #0d6efd !important;
                font-weight: 700 !important;
            }
            #bn-mgmt-print-portal .o_mgmt_page_header p {
                display: none !important;
            }
            #bn-mgmt-print-portal .o_mgmt_page_header button {
                display: none !important;
            }

            /* Group sections */
            #bn-mgmt-print-portal .o_mgmt_group {
                border: 1px solid #d0d7de !important;
                border-radius: 6px !important;
                margin-bottom: 10px !important;
                break-inside: auto !important;
                page-break-inside: auto !important;
                box-shadow: none !important;
                background: #fff !important;
            }
            #bn-mgmt-print-portal .o_mgmt_group_toggle {
                display: flex !important;
                align-items: center !important;
                justify-content: flex-start !important;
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
                text-align: left !important;
            }
            #bn-mgmt-print-portal .o_mgmt_group_toggle i.fa {
                font-size: 11px !important;
                width: 14px !important;
                height: 14px !important;
                line-height: 14px !important;
                margin-right: 4px !important;
            }
            #bn-mgmt-print-portal .o_mgmt_group_toggle .fa-chevron-up,
            #bn-mgmt-print-portal .o_mgmt_group_toggle .fa-chevron-down {
                display: none !important;
            }

            /* Cards grid: 2 cards per row */
            #bn-mgmt-print-portal .o_mgmt_cards_grid {
                display: grid !important;
                grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
                gap: 8px !important;
                padding: 8px !important;
                margin: 0 !important;
                width: 100% !important;
            }
            #bn-mgmt-print-portal .o_mgmt_cards_grid > div {
                width: 100% !important;
                max-width: none !important;
                flex: none !important;
                padding: 0 !important;
                margin: 0 !important;
            }

            /* Card */
            #bn-mgmt-print-portal .o_mgmt_card {
                border: 1px solid #d0d7de !important;
                border-radius: 6px !important;
                box-shadow: none !important;
                break-inside: avoid !important;
                page-break-inside: avoid !important;
                margin: 0 !important;
                background: #fff !important;
            }
            #bn-mgmt-print-portal .o_mgmt_card_header {
                display: flex !important;
                align-items: center !important;
                justify-content: space-between !important;
                background: #f6f8fa !important;
                border-bottom: 1px solid #d0d7de !important;
                padding: 4px 8px !important;
            }
            #bn-mgmt-print-portal .o_mgmt_card_header h4.o_mgmt_card_title {
                font-size: 11px !important;
                font-weight: 700 !important;
                margin: 0 !important;
                color: #1f2a44 !important;
                display: flex !important;
                align-items: center !important;
                gap: 4px !important;
            }
            #bn-mgmt-print-portal .o_mgmt_card_header i.fa {
                font-size: 11px !important;
                width: 14px !important;
                height: 14px !important;
                line-height: 14px !important;
            }
            #bn-mgmt-print-portal .o_mgmt_card_header .o_mgmt_no_print,
            #bn-mgmt-print-portal .o_mgmt_card_header button {
                display: none !important;
            }

            /* Metric tiles */
            #bn-mgmt-print-portal .o_mgmt_metrics_grid {
                display: grid !important;
                grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
                gap: 5px !important;
                padding: 6px !important;
            }
            #bn-mgmt-print-portal .o_mgmt_metric {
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
                break-inside: avoid !important;
                page-break-inside: avoid !important;
            }
            #bn-mgmt-print-portal .o_mgmt_metric_label {
                font-size: 8.5px !important;
                color: #57606a !important;
                text-transform: uppercase !important;
                letter-spacing: 0.02em !important;
                white-space: normal !important;
                word-break: break-word !important;
                font-weight: 600 !important;
            }
            #bn-mgmt-print-portal .o_mgmt_metric_value {
                font-size: 11px !important;
                font-weight: 700 !important;
                color: #1f2a44 !important;
                margin-top: 2px !important;
                white-space: normal !important;
                word-break: break-all !important;
                overflow-wrap: anywhere !important;
            }
            #bn-mgmt-print-portal .o_mgmt_metric_amount {
                font-size: 8.5px !important;
                color: #0d6efd !important;
                margin-top: 2px !important;
                white-space: normal !important;
                word-break: break-all !important;
            }
            #bn-mgmt-print-portal .o_mgmt_metric_amount strong {
                font-size: 9px !important;
                color: #1f2a44 !important;
            }
            #bn-mgmt-print-portal .o_mgmt_metric_button {
                cursor: default !important;
            }
            #bn-mgmt-print-portal .o_mgmt_metric_button .small {
                font-size: 8px !important;
                color: #0d6efd !important;
            }
        }
    `;

    document.head.appendChild(style);
    document.body.classList.add("bn-mgmt-printing");
    document.title = title;

    let cleaned = false;
    const cleanup = () => {
        if (cleaned) return;
        cleaned = true;
        portal.remove();
        style.remove();
        document.body.classList.remove("bn-mgmt-printing");
        document.title = previousTitle;
        window.removeEventListener("afterprint", cleanup);
        if (typeof onAfterPrint === "function") {
            try {
                onAfterPrint();
            } catch (e) {
                console.error("Management print cleanup callback failed:", e);
            }
        }
    };

    window.addEventListener("afterprint", cleanup, { once: true });

    // Let layout/fonts settle before opening the print dialog
    window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => {
            try {
                window.print();
            } catch (e) {
                cleanup();
                console.error("Management print failed:", e);
            }
        });
    });
}