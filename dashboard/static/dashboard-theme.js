(() => {
  const key = 'ctf-dashboard-theme';
  function apply(value) {
    const theme = value === 'light' ? 'light' : 'dark';
    document.documentElement.dataset.theme = theme;
    document.querySelector('meta[name="theme-color"]').content = theme === 'light' ? '#ffffff' : '#080f19';
    for (const button of document.querySelectorAll('[data-theme-choice]')) {
      button.setAttribute('aria-pressed', String(button.dataset.themeChoice === theme));
    }
  }
  function restore() {
    let value = document.documentElement.dataset.theme;
    try { value = localStorage.getItem(key); } catch { /* Storage may be disabled. */ }
    apply(value);
  }
  restore();
  document.addEventListener('DOMContentLoaded', () => apply(document.documentElement.dataset.theme));
  window.addEventListener('pageshow', event => { if (event.persisted) restore(); });
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-theme-choice]');
    if (!button) return;
    apply(button.dataset.themeChoice);
    try { localStorage.setItem(key, button.dataset.themeChoice); } catch { /* Use this tab's selection. */ }
  });
})();
