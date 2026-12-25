// Обычные ссылки и история браузера работают независимо от анимации.
(() => {
    'use strict';

    document.addEventListener('DOMContentLoaded', () => {
        const link = document.querySelector('.back-link[data-menu-url]');
        if (!link) return;

        const nav = window.navigation;
        if (!nav) {
            const params = new URLSearchParams(location.search);
            const tab = params.get('from_tab');
            if (['own', 'saved', 'discover'].includes(tab)) {
                // Адрес коллекции задаёт Django. Из URL принимаем только состояние списка.
                const catalog = new URL(link.href);
                for (const key of ['mode', 'category', 'page']) {
                    if (params.has(key)) catalog.searchParams.set(key, params.get(key));
                }
                catalog.hash = tab;
                link.href = catalog.href;
                return;
            }
        }
        const previousEntry = () => nav.entries()[nav.currentEntry.index - 1];
        const source = nav ? previousEntry()?.url : document.referrer;
        if (!source) return;
        const url = new URL(source);
        if (url.origin !== location.origin) return;

        if (url.pathname === link.dataset.menuUrl) {
            link.textContent = '← Главное меню';
        } else if (url.pathname === link.dataset.profileUrl) {
            link.textContent = '← Профиль пользователя ' + link.dataset.profileName;
        } else if (url.pathname !== link.pathname) {
            return;
        }
        link.href = url.href;
        // Без истории Navigation API используем проверенную ссылку, а не history.back().
        if (!nav) return;

        link.addEventListener('click', event => {
            if (event.defaultPrevented || event.button !== 0 || event.ctrlKey ||
                event.metaKey || event.shiftKey || event.altKey) return;

            // Проверяем историю при клике, в том числе после восстановления превью из bfcache.
            if (previousEntry()?.url !== link.href) return;

            event.preventDefault();
            history.back();
        });
    });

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
        const solo = document.querySelector('[data-solo-preview]');
        const host = document.querySelector('#quickplay[data-screen="host"]');
        const path = otherUrl && new URL(otherUrl).pathname;
        let target = preview;
        if (host) target = /^\/quizzes\/\d+\/preview$/.test(path) && host;
        else if (solo) target = solo.dataset.soloPreview === path && solo;
        else if (!preview) target = visibleCard(otherUrl);
        if (!otherUrl || !target || document.documentElement.hasAttribute('data-solo-launch') ||
            path === location.pathname || matchMedia('(prefers-reduced-motion: reduce)').matches) {
            transition.skipTransition();
            return;
        }

        const root = document.documentElement;
        const fromGame = /\/(solo_room|play)\/$/.test(path) || /^\/quickplay\/room\/\d+\/$/.test(path);
        const returning = entering && !solo && !host && (!preview || fromGame);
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
