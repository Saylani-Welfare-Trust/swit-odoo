/** @odoo-module **/

/**
 * Print a selected dashboard using the browser's native print engine.
 * This deliberately avoids hidden iframes/popups: browsers may block or
 * silently ignore print() from a zero-sized iframe in the Odoo backend.
 */
export function printDashboardElement(element, title = "Dashboard Report") {
    if (!element || !element.isConnected) {
        console.warn("Dashboard print: target element is not available.");
        return;
    }

    // Avoid stacking print sessions if the user clicks twice.
    if (document.body.classList.contains("bn-dashboard-printing")) {
        return;
    }

    const previousTitle = document.title;
    const style = document.createElement("style");
    style.id = "bn-dashboard-print-runtime-style";
    style.textContent = `
        @media print {
            @page { size: A4 landscape; margin: 12mm; }
            html, body { background: #fff !important; }
            body.bn-dashboard-printing * { visibility: hidden !important; }
            body.bn-dashboard-printing .bn-dashboard-print-target,
            body.bn-dashboard-printing .bn-dashboard-print-target * { visibility: visible !important; }
            body.bn-dashboard-printing .bn-dashboard-print-target {
                position: absolute !important;
                left: 0 !important; top: 0 !important;
                width: 100% !important; max-width: none !important;
                margin: 0 !important; padding: 0 !important;
                background: #fff !important;
            }
            .bn-dashboard-print-target .o_bn_dashboard_print_button,
            .bn-dashboard-print-target .d-print-none,
            .bn-dashboard-print-target .o_mgmt_filters,
            .bn-dashboard-print-target .o_mgmt_page_header button,
            .bn-dashboard-print-target .o_mgmt_card_header button,
            .bn-dashboard-print-target button:not(.o_mgmt_metric_button),
            .bn-dashboard-print-target input,
            .bn-dashboard-print-target select { display: none !important; }
            .bn-dashboard-print-target .o_mgmt_group_toggle { display: none !important; }
            .bn-dashboard-print-target .o_mgmt_metrics_grid {
                display: grid !important;
                grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
                gap: 8px !important;
            }
            .bn-dashboard-print-target .card,
            .bn-dashboard-print-target section,
            .bn-dashboard-print-target tr { break-inside: avoid; box-shadow: none !important; }
            .bn-dashboard-print-target canvas,
            .bn-dashboard-print-target svg,
            .bn-dashboard-print-target img { max-width: 100% !important; }
        }
    `;

    document.head.appendChild(style);
    element.classList.add("bn-dashboard-print-target");
    document.body.classList.add("bn-dashboard-printing");
    document.title = title;

    let cleaned = false;
    const cleanup = () => {
        if (cleaned) return;
        cleaned = true;
        element.classList.remove("bn-dashboard-print-target");
        document.body.classList.remove("bn-dashboard-printing");
        document.title = previousTitle;
        style.remove();
        window.removeEventListener("afterprint", cleanup);
    };

    window.addEventListener("afterprint", cleanup, { once: true });
    // Let the browser apply the print stylesheet before opening the dialog.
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
