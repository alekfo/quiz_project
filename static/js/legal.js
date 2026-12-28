(() => {
    const back = document.querySelector('[data-legal-back]');
    if (!back || !document.referrer || new URL(document.referrer).origin !== location.origin) return;
    back.addEventListener('click', event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button) return;
        if (history.length > 1) {
            event.preventDefault();
            history.back();
        } else if (new URL(document.referrer).pathname === back.pathname) {
            // Документ открыт из регистрации в отдельной вкладке.
            window.close();
        }
    });
})();
