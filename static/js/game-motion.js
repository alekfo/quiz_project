// Эффекты ничего не знают о формах, игровых сессиях и сроках ответа.
(() => {
    'use strict';
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');

    function galaxy(part, animate, titleText, hold) {
        const sky = part('tunnel');
        animate(sky, {opacity: [0, 1, 1, hold ? 1 : 0], offset: [0, .14, .84, 1]}, 2500);
        const stars = part('stars');
        stars.style.boxShadow = Array.from({length: 240}, (_, i) =>
            (Math.random()*110-55) + 'vw ' + (Math.random()*110-55) + 'vh ' +
            (i%3) + 'px ' + (i%2 ? '#fefcff' : '#9acaef')).join(',');
        animate(stars, {transform: ['scale(.6)', 'scale(1)', 'scale(1.12)', 'scale(2)'],
            opacity: [0, 1, 1, hold ? 1 : 0], offset: [0, .25, .82, 1]}, 2500);
        const distance = Math.hypot(innerWidth, innerHeight)/2;
        for (let i = 0; i < 54; i++) {
            const direction = 'rotate(' + i*137.5 + 'deg) ';
            animate(part('ray'), {transform: [direction+'translateX(4px) scaleX(.04)',
                direction+'translateX('+distance+'px) scaleX(1.7)'], opacity: [0, 1, 0]},
                480 + i%5*60, 120 + i%9*43, 'ease-in');
        }
        const title = part('title', titleText);
        let size = parseFloat(getComputedStyle(title).fontSize);
        while (title.offsetHeight > innerHeight*.76 && size > 16) title.style.fontSize = (size -= 2)+'px';
        animate(title, {opacity: [0, 1, 1, 0], transform: ['scale(.48)', 'scale(.94)', 'scale(1)', 'scale(1.3)'],
            offset: [0, .2, .8, 1]}, 1650, 700);
    }

    function countdown(part, animate, roundNumber, subject, hold) {
        const closeMs = 600;
        const titleMs = subject ? 1250 : 1800;
        const subjectMs = subject ? 1500 + Math.min(subject.length * 18, 900) : 0;
        const countAt = closeMs + titleMs + subjectMs;
        const openAt = countAt + 3*980;
        const total = openAt + 250;
        if (hold) {
            // За раскрывающимися створками ещё нет нового вопроса.
            animate(part('tunnel'), {opacity: [0, 1]}, 100, closeMs);
        }
        for (const name of ['door', 'door right']) {
            animate(part(name), {transform: ['translateX(-101%)', 'translateX(0)', 'translateX(0)', 'translateX(-101%)'],
                offset: [0, closeMs/total, openAt/total, 1],
                easing: 'cubic-bezier(.33, 0, .67, 1)'}, total, 0, 'linear');
        }
        animate(part('count-background'), [
            {opacity: 0, offset: 0},
            {opacity: 0, offset: (countAt - 300)/total},
            {opacity: 1, offset: countAt/total},
            {opacity: 1, offset: openAt/total},
            {opacity: 0, offset: 1}
        ], total, 0, 'linear');
        animate(part('badge', 'РАУНД ' + roundNumber), {opacity: [0, 1, 1, 0],
            transform: ['scale(.88)', 'scale(1)', 'scale(1)', 'scale(1.06)'],
            offset: [0, .18, .83, 1]}, titleMs, closeMs, 'linear');
        if (subject) {
            animate(part('badge round-subject', subject), [
                {opacity: 0, transform: 'translateY(.4em) scale(.96)'},
                {opacity: 1, transform: 'none', offset: .18},
                {opacity: 1, transform: 'none', offset: .84},
                {opacity: 0, transform: 'translateY(-.22em) scale(1.03)'}
            ], subjectMs, closeMs + titleMs);
        }
        for (let i = 0; i < 3; i++) {
            animate(part('digit', 3-i), {transform: ['scale(.6)', 'scale(1)', 'scale(1.16)', 'scale(1.4)'],
                opacity: [0, 1, 1, 0], offset: [0, .18, .72, 1]}, 960, countAt + i*980);
        }
    }

    function flip(animate, from, to, reverse) {
        const angle = reverse ? -180 : 180;
        const turn = n => 'perspective(1100px) rotateY(' + n + 'deg)';
        animate(from, {transform: [turn(0), turn(angle)]}, 540);
        animate(to, {transform: [turn(-angle), turn(0)]}, 540);
    }

    async function play(kind, {from, to, stage, title, round, subject, reverse, slow, signal,
        mount = document.body, hold = false} = {}) {
        if (reduced.matches || !Element.prototype.animate || signal?.aborted) return;
        // Удерживать фон можно только при наличии сигнала для его снятия.
        hold = Boolean(hold && signal && kind !== 'flip');
        const layer = document.createElement('div');
        layer.className = hold ? 'game-motion game-motion-pending' : 'game-motion';
        layer.setAttribute('aria-hidden', 'true');
        const items = [];
        let held = false;
        const factor = kind === 'warp' || slow ? 3 : 1;
        function animate(node, frames, duration, delay = 0, easing = 'ease-in-out') {
            items.push(node.animate(frames, {
                duration: duration * factor, delay: delay * factor, fill: 'both', easing
            }));
        }
        function part(name, text = '') {
            const node = document.createElement('span');
            node.className = name;
            node.textContent = text;
            layer.append(node);
            return node;
        }
        function clear() {
            items.forEach(item => item.cancel());
            layer.remove();
        }
        function finish() {
            if (reduced.matches) items.forEach(item => item.finish());
        }
        try {
            signal?.addEventListener('abort', clear, {once: true});
            reduced.addEventListener('change', finish);
            if (stage && to && kind !== 'count') {
                animate(stage, {height: [from.offsetHeight+'px', to.offsetHeight+'px']}, kind === 'warp' ? 2500 : 540);
            }
            if (kind === 'flip') {
                flip(animate, from, to, reverse);
            } else {
                mount.append(layer);
                if (kind === 'warp') {
                    galaxy(part, animate, title, hold);
                    if (from && from !== to) animate(from, {transform: ['scale(1)', 'scale(.62)'], opacity: [1, 0]}, 420);
                    if (to) animate(to, {opacity: [0, 1], transform: ['scale(.84)', 'scale(1)']}, 410, 2090);
                } else if (kind === 'count') {
                    countdown(part, animate, round, subject?.trim(), hold);
                    if (from) animate(from, {opacity: [1, 0]}, 100, 830);
                }
            }
            await Promise.allSettled(items.map(item => item.finished));
            if (hold && !signal.aborted) {
                const stars = layer.querySelector('.stars');
                if (stars && !reduced.matches) {
                    items.push(stars.animate({transform: ['scale(2)', 'scale(2.35)']},
                        {duration: 5000, iterations: Infinity, direction: 'alternate', easing: 'ease-in-out'}));
                }
                layer.removeAttribute('aria-hidden');
                layer.setAttribute('role', 'status');
                layer.querySelectorAll('.digit, .badge, .title').forEach(node => node.remove());
                part('motion-wait', kind === 'count' ? 'Открываем раунд…' : 'Открываем квиз…');
                held = true;
            }
        } finally {
            reduced.removeEventListener('change', finish);
            if (!held) {
                signal?.removeEventListener('abort', clear);
                clear();
            }
        }
    }

    window.QuizMotion = {play};
})();
