(() => {
    const find = selector => document.querySelector(selector);
    const quizzes = [
        ['geography', 'География', 'Вокруг света', 'Узнаете город по силуэту, страну по флагу и реку по её изгибам?', 'cat', 'Города и силуэты', 'Флаги мира', 'Реки и озёра'],
        ['cinema', 'Кино', 'Кино по одному кадру', 'От классики до летних блокбастеров. Вспомните, что было дальше?', 'max', 'Классика', 'Комедии', 'Финальные титры'],
        ['music', 'Музыка', 'На повторе', 'Хиты трёх десятилетий, любимые группы и знакомые обложки.', 'lisa', 'Девяностые', 'Нулевые', 'Десятые'],
        ['science', 'Наука', 'Как это устроено?', 'Физика, химия и биология в повседневных вещах.', 'alex', 'Движение', 'Реакции', 'Живые системы'],
        ['books', 'Литература', 'Между строк', 'Вспомните героев, авторов и первые строки известных книг.', 'anna', 'Герои', 'Авторы', 'Первые строки'],
        ['sports', 'Спорт', 'За секунду до финиша', 'Рекорды, великие матчи и необычные правила.', 'leo', 'Рекорды', 'Матчи', 'Правила']
    ];
    let current = quizzes[0];
    const page = find('#page');
    function show(detail) {
        page.selectedIndex = Number(detail);
        find('#home').hidden = detail;
        find('#detail').hidden = !detail;
        find('.nav-item').classList.toggle('is-active', detail);
        find('#preview .tag').textContent = 'Категория: ' + current[1];
        find('.quiz-preview-title').textContent = current[2];
        find('.disclosure-body').textContent = current[3];
        find('.quiz-preview-author').textContent = 'Автор: ' + current[4];
        document.querySelectorAll('.progress-subject').forEach((item, i) => item.textContent = current[5 + i]);
        window.scrollTo(0, 0);
    }
    for (const quiz of quizzes) {
        const [image, category, title, description, author] = quiz;
        const card = document.createElement('li');
        card.className = 'card quiz-card';
        card.innerHTML = `
            <div class="quiz-background-art"><img class="quiz-background-image" src="../static/img/quiz_backgrounds/${image}.webp" alt=""></div>
            <p class="quiz-card-tags"><span class="tag">Категория: ${category}</span></p>
            <h3 class="quiz-card-title"><a class="quiz-card-link" href="#preview">${title}</a></h3>
            <p class="quiz-card-description">${description}</p>
            <p class="quiz-card-author">Автор: ${author}</p>
            <p class="quiz-card-meta">3 раунда · 30 вопросов</p>`;
        card.querySelector('a').onclick = event => {
            event.preventDefault();
            current = quiz;
            show(true);
            find('.quiz-preview-title').focus({preventScroll: true});
        };
        find('.quiz-grid').append(card);
    }
    function style() {
        document.body.dataset.mode = find('#mode').selectedIndex;
        find('#dark').disabled = !find('#theme').checked;
        find('#wall').classList.toggle('site-background', find('#picture').checked);
    }
    find('.controls').onchange = event => {
        if (event.target === page) show(page.selectedIndex === 1);
        style();
    };
    find('#back').onclick = () => show(false);
    document.querySelectorAll('a[href="#"]').forEach(link => {
        link.onclick = event => {
            event.preventDefault();
            if (link.matches('.logo, .nav-item:first-child')) show(false);
        };
    });
    style();
    show(page.selectedIndex === 1);
})();
