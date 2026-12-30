(() => {
    'use strict';
    const $ = selector => document.querySelector(selector);
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const quiz = [
        ['У какой планеты самые заметные кольца?', ['Марс', 'Сатурн', 'Венера', 'Земля'], 1],
        ['На каком материке расположена пустыня Сахара?', ['Австралия', 'Евразия', 'Африка', 'Южная Америка'], 2],
        ['Сколько струн у классической скрипки?', ['Четыре', 'Шесть', 'Пять', 'Восемь'], 0],
        ['Какой город разделяет на две части пролив Босфор?', ['Афины', 'Каир', 'Лиссабон', 'Стамбул'], 3],
        ['Как называется короткое появление знаменитости в фильме в эпизодической роли?', ['Дубляж', 'Камео', 'Монтаж', 'Флешбэк'], 1],
        ['Что произошло раньше?', ['Первый полёт человека в космос', 'Первая высадка человека на Луну', 'Запуск первого искусственного спутника Земли', 'Первый выход человека в открытый космос'], 2],
        ['В забеге вы обогнали участника, который шёл вторым. На каком вы теперь месте?', ['На втором', 'На первом', 'На третьем', 'Определить невозможно'], 0],
        ['Какая из этих единиц измеряет электрическое сопротивление?', ['Вольт', 'Ватт', 'Ампер', 'Ом'], 3],
        ['Какой угол между стрелками часов в 3 часа 30 минут?', ['90°', '75°', '60°', '45°'], 1],
        ['Куб покрасили со всех сторон и разрезали на 27 одинаковых кубиков. У скольких окрашены ровно две грани?', ['8', '6', '12', '18'], 2]
    ];
    const root = $('#play-main');
    const history = [];
    let streak = 0;
    let score = 0;
    let intro;
    let phase = 'home';
    const labels = {correct:'Верно', wrong:'Неверно', skipped:'Пропущено'};

    function fly() {
        if (reduced.matches) return;
        document.querySelectorAll('.ticket,.sticker,.stick,.cup').forEach((item, i) => {
            item.getAnimations().filter(a => a.id === 'arrival').forEach(a => a.cancel());
            item.animate([
                {opacity:0,translate:'0 80px',scale:.35,rotate:'-16deg'},
                {opacity:1,translate:'0 -9px',scale:1.04,rotate:'3deg',offset:.72},
                {opacity:1,translate:'0 0',scale:1,rotate:'0deg'}
            ], {id:'arrival', delay:95*i, duration:690, fill:'backwards', easing:'ease-out'});
        });
    }

    // Тот же сигнал, по которому play.js обновляет таймер и обработчики после замены вопроса.
    function refresh() {
        document.dispatchEvent(new CustomEvent('htmx:load', {detail:{elt:root}}));
    }

    function home() {
        phase = 'home';
        history.length = score = streak = 0;
        intro?.abort();
        $('#skip').hidden = true;
        root.replaceChildren();
        refresh();
        $('#trial').hidden = true;
        $('#top').hidden = false;
        window.scrollTo(0,0);
        $('#try').focus({preventScroll:true});
        fly();
    }

    async function start() {
        if (phase !== 'home' && phase !== 'results') return;
        phase = 'intro';
        history.length = score = streak = 0;
        $('#top').hidden = true;
        $('#trial').hidden = $('#skip').hidden = false;
        root.replaceChildren();
        root.className = '';
        window.scrollTo(0,0);
        $('#skip').focus({preventScroll:true});
        intro = new AbortController();
        const signal = intro.signal;
        try {
            await window.QuizMotion.play('warp', {title:'Разминка для ума', signal});
            if (!signal.aborted) await window.QuizMotion.play('count', {round:1, signal});
        } finally {
            if (phase === 'intro' && signal === intro.signal) {
                $('#skip').hidden = true;
                render();
            }
        }
    }

    function render(result) {
        const index = history.length - (result ? 1 : 0);
        const [question, options] = quiz[index];
        phase = result ? 'verdict' : 'question';
        root.className = 'card play-card';
        root.dataset.remaining = root.dataset.timeLimit = '20';
        const dots = quiz.map((_, i) => {
            const state = history[i]?.state || (i === index ? 'current' : 'pending');
            const text = labels[state] || (i === index ? 'текущий' : 'впереди');
            return `<li class="answer-dot is-${state}${i === index ? ' is-now' : ''}">
                <span class="visually-hidden">Вопрос ${i+1} — ${text}</span></li>`;
        }).join('');
        const choices = options.map((text, i) => {
            const chosen = result?.choice === i;
            const body = `<span class="option-key" aria-hidden="true">${i+1}</span>
                <span class="option-text">${text} ${chosen ? '<span class="tag option-note">Ваш ответ</span>' : ''}</span>`;
            return result
                ? `<li class="option-card is-static${chosen ? ' is-chosen' : ''}">${body}</li>`
                : `<label class="option-card"><input class="option-input" type="radio" name="chosen_option_id" value="${i}">${body}</label>`;
        }).join('');
        root.innerHTML = `
            <header class="play-header">
                <div class="play-progress">
                    <p class="play-step">Вопрос ${index+1} из ${quiz.length}</p>
                    <ol class="answer-dots" aria-label="Ответы по вопросам">${dots}</ol>
                </div>
                <div class="play-stats">
                    <p class="play-score">Счёт: <strong class="play-score-value">${score}</strong></p>
                    ${streak >= 2 ? `<span class="tag tag-warning">Серия: ${streak} подряд</span>` : ''}
                </div>
            </header>
            <div class="play-layout"><div class="play-content">
                ${result ? '' : `<div class="timer" id="timer">
                    <div class="timer-track" role="progressbar" aria-label="Оставшееся время, секунд"
                         aria-valuemin="0" aria-valuemax="20" aria-valuenow="20"><span class="timer-fill"></span></div>
                    <span class="timer-seconds" id="timer-seconds">20 с</span></div>`}
                <h1 class="play-question" tabindex="-1">${question}</h1>
                ${result ? verdict(result, choices) : `
                    <form id="answer-form" class="answer-form">
                        <fieldset class="option-list"><legend class="visually-hidden">Варианты ответа</legend>${choices}</fieldset>
                        <button class="btn btn-primary btn-lg" id="submit_button" type="submit" disabled>Ответить</button>
                        <p class="play-hint">Цифры на клавиатуре — выбрать вариант, Enter — ответить</p>
                    </form>`}
            </div></div>`;
        refresh();
        if (result) {
            $('#next').onclick = () => history.length === quiz.length ? finish() : render();
            $('#next').focus({preventScroll:true});
        } else {
            const deadline = Date.now() + 20000;
            $('#answer-form').addEventListener('submit', event => {
                event.preventDefault();
                if (phase !== 'question') return;
                const value = new FormData(event.currentTarget).get('chosen_option_id');
                const choice = value === null || Date.now() >= deadline ? null : Number(value);
                const state = choice === null ? 'skipped' : choice === quiz[index][2] ? 'correct' : 'wrong';
                streak = state === 'correct' ? streak + 1 : 0;
                if (streak) score += 100;
                const entry = {state, choice};
                history.push(entry);
                render(entry);
            });
            $('.play-question').focus({preventScroll:true});
        }
        window.scrollTo(0,0);
    }

    function verdict({state}, choices) {
        const skipped = state === 'skipped';
        const won = state === 'correct';
        return `<div class="verdict is-${skipped ? 'timeout' : state}" role="status" data-points="${won ? 100 : 0}">
                <span class="verdict-icon" aria-hidden="true">${skipped ? '⏱' : won ? '✓' : '✗'}</span>
                <p class="verdict-title">${skipped ? 'Время вышло' : won ? 'Верно!' : 'Неверно'}
                <span class="verdict-points">+${won ? 100 : 0}</span></p>
            </div>
            <ul class="option-list">${choices}</ul>
            <div class="play-next"><button class="btn btn-primary btn-lg" id="next">
                ${history.length === quiz.length ? 'К результатам' : 'Следующий вопрос'}
            </button></div>`;
    }

    function finish() {
        phase = 'results';
        root.className = 'card quiz-preview round-result';
        const rows = history.map(({state, choice}, i) => `
            <li class="answer-row">
                <span class="answer-number">${i+1}</span>
                <span class="answer-text"><span class="answer-question">${quiz[i][0]}</span>
                    <span class="answer-chosen">${choice === null ? 'Нет ответа' : 'Ваш ответ: ' + quiz[i][1][choice]}</span>
                </span>
                <span class="tag tag-${state === 'correct' ? 'success' : state === 'wrong' ? 'danger' : 'muted'}">${labels[state]}</span>
            </li>`).join('');
        root.innerHTML = `
            <p class="play-step">Результаты пробного раунда</p>
            <div class="result-layout has-answers">
                <div class="result-heading"><h1 class="quiz-preview-title" tabindex="-1">${score >= 800 ? 'Отличная игра!' : 'Разминка завершена'}</h1></div>
                <section class="result-summary" aria-label="Итог раунда">
                    <div class="result-scores"><p class="result-score">
                        <span class="result-score-label">Очки из 1000</span>
                        <strong class="result-score-value">${score}</strong>
                    </p></div>
                    <p class="result-correct">Верных ответов: <strong>${score / 100} из ${quiz.length}</strong></p>
                    <p>Пробный результат не сохраняется. Создайте аккаунт, чтобы играть с друзьями и отслеживать прогресс в следующих играх.</p>
                    <div class="quiz-actions">
                        <a class="btn btn-primary" id="register">Зарегистрироваться</a>
                        <button class="btn" id="again">Сыграть ещё раз</button>
                    </div>
                </section>
                <section class="quiz-preview-rounds result-answers"><h2>Ваши ответы</h2><ol class="answer-list">${rows}</ol></section>
            </div>`;
        refresh();
        $('#register').href = $('#start').href;
        $('#again').onclick = start;
        $('.quiz-preview-title').focus({preventScroll:true});
        window.scrollTo(0,0);
    }

    $('#skip').onclick = () => intro.abort();
    $('#home').onclick = home;
    $('.logo').onclick = event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        home();
    };
    $('#try').onclick = start;
    $('#try').hidden = false;
    fly();
})();
