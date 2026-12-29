// Только формы начала прохождения и раунда. «Продолжить» отправляется сразу.
(() => {
    'use strict';
    const root = document.documentElement;
    const container = document.querySelector('.container');
    let pending = null;
    let watchdog;

    // При «Продолжить» браузер уже анимирует переход между документами.
    const room = document.querySelector('.series-room[data-solo-preview]');
    if (room) {
        const reveal = event => {
            if (!event.viewTransition) room.classList.add('solo-room-enter');
        };
        window.addEventListener('onpagereveal' in window ? 'pagereveal' : 'pageshow', reveal, {once: true});
    }

    function reset() {
        if (!pending) return;
        pending.abort();
        pending = null;
        clearTimeout(watchdog);
        container.inert = false;
        root.removeAttribute('data-solo-launch');
    }

    window.addEventListener('pagehide', reset);
    window.addEventListener('pageshow', event => {
        if (event.persisted) reset();
    });

    document.addEventListener('submit', async event => {
        const form = event.target;
        const kind = event.submitter?.dataset.soloMotion;
        if (!kind || event.defaultPrevented) return;
        if (pending) {
            event.preventDefault();
            return;
        }
        if (!container || !window.QuizMotion || !Element.prototype.animate ||
            matchMedia('(prefers-reduced-motion: reduce)').matches) return;

        event.preventDefault();
        pending = new AbortController();
        const {signal} = pending;
        root.dataset.soloLaunch = kind;
        container.inert = true;
        const from = form.closest('article');
        try {
            await window.QuizMotion.play(kind, {
                from, signal, hold: true, round: event.submitter.dataset.round,
                subject: document.getElementById('next-round-title')?.textContent,
                title: from.querySelector('.quiz-preview-title').textContent.trim()
            });
        } catch (error) {
            // Сбой графики не должен блокировать обычный запуск.
            console.warn('Не удалось показать заставку', error);
        }
        if (signal.aborted) return;
        // Не запускать новый таймер в свёрнутой вкладке.
        while (document.hidden && !signal.aborted) {
            await new Promise(resolve => {
                document.addEventListener('visibilitychange', resolve, {once: true, signal});
                signal.addEventListener('abort', resolve, {once: true});
            });
        }
        if (signal.aborted) return;
        if (!form.isConnected) return reset();
        // Формы содержат CSRF и не передают значений кнопок. Повторный submit не нужен.
        watchdog = setTimeout(reset, 15000);
        HTMLFormElement.prototype.submit.call(form);
    });
})();
