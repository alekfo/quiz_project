(function () {
    'use strict';

    const storageKey = 'quizcrowd.theme';
    const darkTheme = document.getElementById('dark-theme-styles');
    let theme = 'light';
    let select;

    function applyTheme() {
        darkTheme.media = theme === 'dark' ? 'all' : 'not all';
        if (select) {
            select.value = theme;
        }
    }

    function restoreTheme() {
        try {
            const saved = window.localStorage.getItem(storageKey);
            theme = saved === 'dark' ? 'dark' : 'light';
        } catch {
            // Если браузер запретил хранилище, текущий выбор действует до смены страницы.
        }
        applyTheme();
    }

    restoreTheme();

    document.addEventListener('DOMContentLoaded', function () {
        select = document.getElementById('theme-preference');
        if (!select) {
            return;
        }

        applyTheme();
        document.getElementById('theme-settings').hidden = false;
        select.addEventListener('change', function () {
            theme = select.value === 'dark' ? 'dark' : 'light';
            applyTheme();
            try {
                window.localStorage.setItem(storageKey, theme);
            } catch {
                // Тема уже применена к текущей странице.
            }
        });
    });

    window.addEventListener('pageshow', function (event) {
        if (event.persisted) {
            restoreTheme();
        }
    });
})();
