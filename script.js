(() => {
  const menu = document.querySelector('.menu-button');
  const nav = document.querySelector('.main-nav');
  const year = document.querySelector('#year');
  if (year) year.textContent = new Date().getFullYear();

  const setMenuOpen = (open) => {
    menu?.setAttribute('aria-expanded', String(open));
    menu?.setAttribute('aria-label', open ? 'メニューを閉じる' : 'メニューを開く');
    menu?.classList.toggle('active', open);
    nav?.classList.toggle('open', open);
  };

  menu?.addEventListener('click', () => {
    setMenuOpen(menu.getAttribute('aria-expanded') !== 'true');
  });
  nav?.querySelectorAll('a').forEach((link) => {
    link.addEventListener('click', () => setMenuOpen(false));
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && menu?.getAttribute('aria-expanded') === 'true') {
      setMenuOpen(false);
      menu.focus();
    }
  });
  document.addEventListener('click', (event) => {
    if (menu?.getAttribute('aria-expanded') === 'true' && !event.target.closest('.header-inner')) {
      setMenuOpen(false);
    }
  });
  window.matchMedia('(min-width: 801px)').addEventListener('change', (event) => {
    if (event.matches) setMenuOpen(false);
  });

  document.addEventListener('click', (event) => {
    const link = event.target.closest('a[data-gumlet-affiliate="true"][href*="gumlet.com"]');
    if (link && typeof window.gtag === 'function') {
      const context = link.closest('[data-article-cta]');
      const placement = link.dataset.ctaPlacement || context?.dataset.articleCta ||
        (link.closest('.site-header') ? 'header' : link.closest('.site-footer') ? 'footer' :
          link.closest('.hero') ? 'hero' : link.closest('.comparison') ? 'comparison' :
            link.closest('.final-cta') ? 'final' : 'content');
      try {
      window.gtag('event', 'affiliate_click', {
        event_category: 'outbound',
        event_label: link.href,
        link_url: link.href,
        link_text: (link.innerText || '').trim().slice(0, 50),
        cta_placement: placement,
        content_type: location.pathname.startsWith('/articles/') ? 'article' : location.pathname === '/' ? 'landing' : 'guide',
        transport_type: 'beacon',
      });
      } catch { /* Analytics must never interrupt native link navigation. */ }
    }
  });

  document.addEventListener('click', (event) => {
    const link = event.target.closest('a[data-partner-affiliate="true"]');
    if (link && typeof window.gtag === 'function') {
      const context = link.closest('[data-article-cta]');
      const placement = link.dataset.ctaPlacement || context?.dataset.articleCta ||
        (link.closest('.site-header') ? 'header' : link.closest('.site-footer') ? 'footer' :
          link.closest('.page-hero') ? 'hero' : link.closest('.article-section') ? 'content' : 'content');
      try {
        window.gtag('event', 'partner_affiliate_click', {
          event_category: 'outbound',
          event_label: link.href,
          partner: link.dataset.partner || 'unknown',
          link_url: link.href,
          link_text: (link.innerText || '').trim().slice(0, 50),
          cta_placement: placement,
          content_type: location.pathname.startsWith('/coupler-io-') || location.pathname.startsWith('/scrapingbee-') ? 'b2b_article' : 'content',
          transport_type: 'beacon',
        });
      } catch { /* Analytics must never interrupt native link navigation. */ }
    }
  });

  const stickyCta = document.querySelector('#mobile-sticky-cta');
  const stickyCtaLink = stickyCta?.querySelector('a');
  const hero = document.querySelector('.hero');
  const mobileViewport = window.matchMedia('(max-width: 800px)');
  let heroVisible = true;

  const syncStickyCta = () => {
    const show = mobileViewport.matches && !heroVisible;
    stickyCta?.classList.toggle('is-visible', show);
    stickyCta?.setAttribute('aria-hidden', String(!show));
    if (stickyCtaLink) stickyCtaLink.tabIndex = show ? 0 : -1;
  };

  if (stickyCta && hero && 'IntersectionObserver' in window) {
    const observer = new IntersectionObserver(([entry]) => {
      heroVisible = entry.isIntersecting;
      syncStickyCta();
    }, { threshold: 0.08 });
    observer.observe(hero);
    mobileViewport.addEventListener('change', syncStickyCta);
    syncStickyCta();
  }
})();
