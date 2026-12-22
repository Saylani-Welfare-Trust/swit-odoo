/** @odoo-module **/

/** Print one dashboard element using a dedicated report document. */
export function printDashboardElement(element, title = "Dashboard Report") {
    if (!element) return;
    const frame = document.createElement("iframe");
    frame.setAttribute("aria-hidden", "true");
    frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;";
    document.body.appendChild(frame);
    const styles = Array.from(document.querySelectorAll('link[rel="stylesheet"]'))
        .map((link) => `<link rel="stylesheet" href="${link.href}">`).join("");
    const report = element.cloneNode(true);
    report.querySelectorAll(".o_bn_dashboard_print_button, .o_mgmt_filters, .oh-filter-card, .o_mgmt_card_header button, .oh-page-header button, .o_mgmt_page_header button")
        .forEach((node) => node.remove());
    let didPrint = false;
    const doPrint = () => {
        if (didPrint) return;
        didPrint = true;
        frame.contentWindow.focus();
        frame.contentWindow.print();
        window.setTimeout(() => frame.remove(), 1500);
    };
    frame.onload = doPrint;
    const doc = frame.contentDocument;
    doc.open();
    doc.write(`<!doctype html><html><head><meta charset="utf-8"><title>${title}</title>${styles}
        <style>
            @page { size: A4 landscape; margin: 12mm; }
            * { -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }
            html, body { width:100%; margin:0; padding:0; background:#fff !important; color:#202b3c; }
            body { font-family: Arial, sans-serif; padding:10px; }
            .card, section, tr, .o_mgmt_card { break-inside:avoid; box-shadow:none !important; }
            .o_mgmt_metrics_grid { display:grid !important; grid-template-columns:repeat(3,minmax(0,1fr)); gap:8px; }
            .o_mgmt_metric { border:1px solid #ddd; background:#f7f8fa !important; padding:10px; }
            .o_mgmt_group_toggle { display:none !important; }
            button:not(.o_mgmt_metric_button), .o_mgmt_filters, .oh-filter-card, input, select { display:none !important; }
            .o_mgmt_metric_button { display:flex !important; }
            canvas, svg, img { max-width:100% !important; }
        </style></head><body></body></html>`);
    doc.body.appendChild(report);
    doc.close();
    window.setTimeout(doPrint, 1000);
}
