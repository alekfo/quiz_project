// Обычные ссылки и история браузера работают независимо от анимации.
(() => {
    'use strict';

    function visibleCard(url) {
        const top = document.querySelector('.site-header')?.getBoundingClientRect().bottom || 0;
        for (const link of document.querySelectorAll('a.quiz-card-link')) {
            if (link.href !== url) continue;
            const card = link.closest('.quiz-card');
            if (!card) continue;
            const rect = card.getBoundingClientRect();
            if (rect.width && rect.bottom > top && rect.top < window.innerHeight) return card;
        }
        return null;
    }

    function prepare(transition, otherUrl, entering) {
        if (!transition) return;
        const preview = document.querySelector('.quiz-preview.quiz-overview');
        const target = preview || visibleCard(otherUrl);
        if (!otherUrl || !target || matchMedia('(prefers-reduced-motion: reduce)').matches) {
            transition.skipTransition();
            return;
        }

        const root = document.documentElement;
        const returning = entering && !preview;
        target.classList.add('quiz-flip-target');
        if (returning) root.classList.add('quiz-flip-back');

        // При восстановлении из bfcache старое имя не должно остаться на карточке.
        const clear = () => {
            target.classList.remove('quiz-flip-target');
            if (returning) root.classList.remove('quiz-flip-back');
        };
        transition.finished.then(clear, clear);
    }

    window.addEventListener('pageswap', event => {
        prepare(event.viewTransition, event.activation?.entry?.url, false);
    });
    window.addEventListener('pagereveal', event => {
        prepare(event.viewTransition, window.navigation?.activation?.from?.url, true);
    });
})();
