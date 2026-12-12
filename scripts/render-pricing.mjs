// Static price fields share the same real data object as the calculator and JSON-LD offers.
export function synchronizeVisiblePrices(html, data) {
  const money = value => `$${Number.isInteger(value) ? value : value.toFixed(2)}`;
  html = html.replace(/<td\b[^>]*class="gumlet-cell"[^>]*>[\s\S]*?<\/td>/g, cell => cell.replace(/(<div class="price-plan"><span>)(Creator|Growth|Business)(<\/span><strong(?: data-pricing-plan="[^"]*" data-pricing-field="annualMonthlyUSD")?>)\$[\d.]+(<span>\/月<\/span><\/strong>)/g, (_all, a, plan, _b, tail) => `${a}${plan}</span><strong data-pricing-plan="${plan}" data-pricing-field="annualMonthlyUSD">${money(data.plans[plan].annualMonthlyUSD)}${tail}`));
  html = html.replace(/<table\b[^>]*class="comparison-table compact-table"[^>]*>[\s\S]*?<\/table>/g, table => {
    if (!table.includes('Gumlet Video料金')) return table;
    return table.replace(/<tr(?: data-pricing-plan="[^"]*")?><th scope="row">(Creator|Growth|Business)<\/th><td>\$[\d.]+<\/td><td>[\s\S]*?<\/td><td>([\s\S]*?)<\/td><\/tr>/g, (_all, plan, protection) => {
      const p = data.plans[plan], drm = money(data.drmMonthlyUSD);
      const updatedProtection = protection.replace(/DRM\+\$[\d.]+\/月/g, `DRM+${drm}/月`).replace(/（計\$[\d.]+）/g, `（計${money(p.annualMonthlyUSD + data.drmMonthlyUSD)}）`);
      return `<tr data-pricing-plan="${plan}"><th scope="row">${plan}</th><td>${money(p.annualMonthlyUSD)}</td><td>保存${p.storageMinutes.toLocaleString('ja-JP')}分・${p.bandwidthGB.toLocaleString('ja-JP')}GB/月。配信超過$${p.bandwidthOverageUSDPerGB.toFixed(2)}/GB</td><td>${updatedProtection}</td></tr>`;
    });
  });
  html = html.replace(/<table\b[^>]*class="comparison-table discount-table"[^>]*>[\s\S]*?<\/table>/g, table => table.replace(/<tr(?: data-pricing-plan="[^"]*" data-pricing-discount="true")?><th>(Creator|Growth|Business)<\/th><td>\$[\d.]+ \/ 月<\/td><td>\$[\d.]+ \/ 月<\/td>/g, (_all, plan) => `<tr data-pricing-plan="${plan}" data-pricing-discount="true"><th>${plan}</th><td>${money(data.plans[plan].annualMonthlyUSD)} / 月</td><td>$${(data.plans[plan].annualMonthlyUSD * (1 - data.referralDiscountRate)).toFixed(2)} / 月</td>`));
  return html;
}
