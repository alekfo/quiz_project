(() => {
    'use strict';
    const find = selector => document.querySelector(selector);
    const stage = find('.stage');
    const card = find('#source');
    const preview = find('#preview');
    const play = find('#play');
    const back = find('#back');
    const modes = [...document.querySelectorAll('[data-mode]')];
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    let active = modes[0];
    let busy = false;

    function updateMotion() {
        find('#motion').hidden = !reduced.matches;
    }
    updateMotion();
    reduced.addEventListener('change', updateMotion);
    find('#theme').onchange = event => {
        find('#dark').disabled = !event.target.checked;
    };

    async function show(open, focusContent = false) {
        if (busy) return;
        busy = true;
        stage.classList.add('busy');
        card.inert = preview.inert = true;
        const animations = [];
        const duration = find('#slow').checked ? 1620 : 540;
        function animate(element, frames) {
            animations.push(element.animate(frames, {
                duration, fill: 'both', direction: open ? 'normal' : 'reverse',
                easing: 'cubic-bezier(.4, 0, .2, 1)'
            }));
        }
        try {
            if (!reduced.matches && card.animate) {
                const a = card.getBoundingClientRect();
                const b = preview.getBoundingClientRect();
                const small = `translate(${a.left-b.left}px, ${a.top-b.top}px) scale(${a.width/b.width}, ${a.height/b.height})`;
                const crop = `inset(0 ${b.right-a.right}px ${Math.max(0,b.height-a.height)}px ${a.left-b.left}px round 14px)`;
                const full = 'inset(0 0 0 0 round 14px)';
                const reveal = () => animate(preview, [{clipPath: crop}, {clipPath: full}]);
                switch (active.dataset.mode) {
                case 'expand':
                    animate(card, [{opacity: 1}, {opacity: 0, offset: .48}, {opacity: 0}]);
                    animate(preview, {transformOrigin: ['0 0', '0 0'], transform: [small, 'none']});
                    for (const child of preview.children) {
                        animate(child, [{opacity: 0}, {opacity: 0, offset: .32}, {opacity: 1}]);
                    }
                    break;
                case 'zoom':
                    animate(card, [{transform: 'scale(1)', opacity: 1},
                        {transform: 'scale(1.24)', opacity: 0, offset: .72}, {opacity: 0}]);
                    animate(preview, {opacity: [0, 0, 1], transform: ['scale(.88)', 'scale(.94)', 'none']});
                    break;
                case 'flip':
                    animate(card, [{transform: 'perspective(1100px) rotateY(0)', opacity: 1},
                        {transform: 'perspective(1100px) rotateY(90deg)', opacity: 1, offset: .5},
                        {opacity: 0, offset: .501}, {opacity: 0}]);
                    animate(preview, [{opacity: 0}, {opacity: 0, offset: .499},
                        {transform: 'perspective(1100px) rotateY(-90deg)', opacity: 1, offset: .5},
                        {transform: 'perspective(1100px) rotateY(0)', opacity: 1}]);
                    break;
                case 'shared':
                    reveal();
                    animate(card, [{opacity: 1}, {opacity: 0, offset: .58}, {opacity: 0}]);
                    animate(preview, {zIndex: [2, 2], backgroundColor: ['transparent', getComputedStyle(preview).backgroundColor]});
                    for (const child of preview.children) {
                        const origin = child.matches('.quiz-card-tags') ? card.querySelector('.quiz-card-tags')
                            : child.matches('h2') ? card.querySelector('h2')
                            : child.matches('.quiz-preview-author') ? card.querySelector('.quiz-card-author') : null;
                        if (origin) {
                            const from = origin.getBoundingClientRect();
                            const to = child.getBoundingClientRect();
                            const ratio = parseFloat(getComputedStyle(origin).fontSize) / parseFloat(getComputedStyle(child).fontSize);
                            animate(origin, {opacity: [0, 0]});
                            animate(child, {transformOrigin: ['0 0', '0 0'],
                                transform: [`translate(${from.left-to.left}px,${from.top-to.top}px) scale(${ratio})`, 'none']});
                        } else {
                            animate(child, [{opacity: 0}, {opacity: 0, offset: .46}, {opacity: 1}]);
                        }
                    }
                    break;
                case 'curtain':
                    reveal();
                    animate(card, {clipPath: ['inset(0 0 0 0)', 'inset(0 0 100% 0)']});
                    break;
                }
                await Promise.allSettled(animations.map(animation => animation.finished));
            }
        } finally {
            animations.forEach(animation => animation.cancel());
            card.inert = open;
            preview.inert = !open;
            stage.classList.remove('busy');
            back.disabled = !open;
            play.textContent = open ? 'Повторить' : 'Открыть превью';
            busy = false;
            if (focusContent) {
                (open ? preview.querySelector('h2') : card.querySelector('a')).focus({preventScroll: true});
            }
        }
    }

    modes.forEach(button => button.onclick = () => {
        if (busy) return;
        active.setAttribute('aria-pressed', 'false');
        active = button;
        active.setAttribute('aria-pressed', 'true');
        show(true);
    });
    card.querySelector('a').onclick = event => {
        event.preventDefault();
        show(true, true);
    };
    play.onclick = () => show(true);
    back.onclick = () => show(false, true);
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !back.disabled) show(false, true);
    });
})();
