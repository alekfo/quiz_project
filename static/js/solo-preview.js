(() => {
    'use strict';
    const get = id => document.getElementById(id);
    const quiz = get('quiz');
    const room = get('room');
    const question = get('question');
    const stage = document.querySelector('.solo-stage');
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const rounds = [
        [20, [0, 'В каком городе стоит Колизей?', 'Рим', 'Афины', 'Мадрид'],
            [1, 'В каком городе находится Биг-Бен?', 'Париж', 'Лондон', 'Берлин']],
        [15, [0, 'На флаге какой страны есть кленовый лист?', 'Канада', 'Швейцария', 'Япония'],
            [1, 'На каком флаге изображён красный круг на белом фоне?', 'Китай', 'Япония', 'Южная Корея']],
        [30, [0, 'Какая река протекает через Париж?', 'Сена', 'Темза', 'Волга'],
            [1, 'Какое озеро самое глубокое в мире?', 'Ладожское', 'Байкал', 'Виктория']]
    ];
    const list = quiz.querySelector('.progress-list').cloneNode(true);
    room.querySelector('.progress-list').replaceWith(list);
    let page = quiz;
    let round = 0;
    let index = 0;
    let active = false;
    let started = false;
    let deadline = 0;
    let interval;
    let busy = false;

    function settings() {
        get('dark').disabled = !get('theme').checked;
        get('reduced').hidden = !reduced.matches;
    }
    settings();
    get('theme').onchange = settings;
    reduced.addEventListener('change', settings);

    function render() {
        get('back').hidden = page === quiz;
        get('play').querySelector('span').textContent = started ? 'Продолжить' : 'Играть';
        get('hint').textContent = !started ? 'Демо · 3 раунда по 2 вопроса'
            : active ? 'Раунд ' + (round+1) + ' · Вопрос ' + index + ' из 2'
            : round === rounds.length ? 'Квиз пройден' : 'Следующий раунд · ' + (round+1);
        const done = round === rounds.length;
        room.querySelector('.series-dashboard-header .tag:last-child').textContent =
            'Пройдено раундов: ' + round + ' из 3';
        room.querySelector('.series-room-step').textContent = done ? 'Квиз пройден' : 'Раунд ' + (round+1) + ' из 3';
        room.querySelector('.next-round-label').textContent = done ? 'Итоги' : 'Следующий раунд';
        room.querySelector('.next-round-title').textContent = done ? 'Все раунды позади!'
            : list.children[round].querySelector('.progress-subject').textContent;
        room.querySelector('.next-round .progress-meta').textContent = done ? '' : rounds[round][0] + ' с на ответ';
        room.querySelector('.quiz-preview-note').hidden = done;
        get('start').textContent = done ? 'Играть снова' : 'Начать раунд ' + (round+1);
        get('finish').hidden = done;
        Array.from(list.children).forEach((row, i) => {
            row.querySelector('.progress-meta').textContent = i < round ? '✓ Пройден' : rounds[i][0] + ' с на ответ';
        });
    }

    function show(target) {
        page.hidden = true;
        page = target;
        page.hidden = false;
        render();
        if (stage.getBoundingClientRect().top < 0) get('reset').parentElement.scrollIntoView();
    }

    async function transition(to, kind) {
        if (busy) return;
        busy = true;
        const lab = document.querySelector('.lab');
        lab.inert = true;
        try {
            if (kind !== 'instant') {
                if (kind !== 'count') to.hidden = false;
                await window.QuizMotion.play(kind, {
                    from: page, to, stage, reverse: to === quiz, slow: get('slow').checked,
                    title: quiz.querySelector('.quiz-preview-title').textContent, round: round + 1,
                    subject: room.querySelector('.next-round-title').textContent
                });
                while (kind === 'count' && document.hidden) {
                    await new Promise(resolve => document.addEventListener('visibilitychange', resolve, {once: true}));
                }
            }
        } finally {
            lab.inert = false;
            busy = false;
            show(to);
            if (kind === 'count') beginQuestion(1);
            const focus = page.querySelector('button:not([hidden]):not(:disabled)');
            focus?.focus({preventScroll: true});
        }
    }

    function stopClock() {
        clearInterval(interval);
        deadline = 0;
    }

    function answer(choice) {
        if (!deadline) return;
        const expired = Date.now() >= deadline;
        stopClock();
        const [correctIndex, , ...choices] = rounds[round][index];
        const correct = choices[correctIndex];
        get('verdict').textContent = (expired ? 'Время вышло.' : choice === correct ? 'Верно!' : 'Неверно.') +
            ' Правильный ответ — ' + correct + '.';
        for (const button of get('choices').children) button.disabled = true;
        get('clock').hidden = true;
        get('next').hidden = false;
        get('next').textContent = index === 1 ? 'Следующий вопрос' : 'К итогам раунда';
    }

    function tick() {
        if (!deadline) return;
        const left = Math.max(0, deadline-Date.now());
        get('remaining').value = left;
        get('seconds').textContent = Math.ceil(left/1000)+' с';
        if (!left) answer(null);
    }

    function beginQuestion(number) {
        stopClock();
        active = true;
        index = number;
        const [, prompt, ...choices] = rounds[round][index];
        get('step').textContent = 'Раунд ' + (round+1) + ' · Вопрос ' + index + ' из 2';
        get('prompt').textContent = prompt;
        get('choices').replaceChildren();
        choices.forEach(text => {
            const button = document.createElement('button');
            button.className = 'btn';
            button.textContent = text;
            button.onclick = () => answer(text);
            get('choices').append(button);
        });
        get('clock').hidden = false;
        get('next').hidden = true;
        get('verdict').textContent = '';
        get('remaining').max = rounds[round][0]*1000;
        deadline = Date.now() + get('remaining').max;
        tick();
        interval = setInterval(tick, 100);
        render();
    }

    function launch() {
        stopClock();
        round = index = 0;
        active = false;
        started = true;
        render();
        transition(room, 'warp');
    }

    get('play').onclick = () => {
        if (busy) return;
        tick();
        if (!started) launch();
        else transition(active ? question : room, 'flip');
    };
    get('start').onclick = () => {
        if (busy) return;
        if (round === rounds.length) launch();
        else transition(question, 'count');
    };
    get('next').onclick = () => {
        if (busy || deadline) return;
        if (index === 1) beginQuestion(2);
        else {
            active = false;
            round++;
            show(room);
        }
    };
    function leave() {
        if (busy || page === quiz) return;
        if (round === rounds.length) started = false;
        render();
        transition(quiz, 'flip');
    }
    get('back').onclick = event => { event.preventDefault(); leave(); };
    document.addEventListener('keydown', event => { if (event.key === 'Escape') leave(); });
    get('reset').onclick = get('finish').onclick = () => {
        if (busy) return;
        stopClock();
        started = active = false;
        round = index = 0;
        render();
        transition(quiz, page === quiz ? 'instant' : 'flip');
    };
    window.addEventListener('pageshow', tick);
    document.addEventListener('visibilitychange', tick);
    render();
})();
