(() => {
    const get = selector => document.querySelector(selector);
    const links = document.querySelectorAll('.nav-item');
    const mode = get('#mode');
    const names = {friends: 'Мультиплеер', create: 'Создать квиз', ai: 'Создать с AI'};
    const catalog = [
        ['geography', 'География', 'Вокруг света', 'Узнайте город по силуэту, страну по флагу и реку по её изгибам.'],
        ['music', 'Музыка', 'На повторе', 'Хиты трёх десятилетий и знаменитые обложки.'],
        ['cinema', 'Кино', 'Кино по одному кадру', 'Угадайте фильм до финальных титров.'],
        ['science', 'Наука', 'Как это устроено?', 'Физика и химия в повседневных вещах.'],
        ['geography', 'География', 'Острова и океаны', 'Путешествие от Исландии до Тасмании.'],
        ['cinema', 'Кино', 'За кадром', 'Истории со съёмочных площадок.'],
        ['music', 'Музыка', 'Первый аккорд', 'От джаза до стадионного рока.'],
        ['geography', 'География', 'Столицы мира', 'Проверим, как хорошо вы помните карту мира.'],
        ['science', 'Наука', 'Далёкие звёзды', 'Что находится за пределами Солнечной системы?'],
        ['geography', 'География', 'Горы и реки', 'Вершины, водопады и неожиданные рекорды.']
    ];
    const category = get('#category');
    for (const name of [...new Set(catalog.map(row => row[1]))].sort()) {
        category.add(new Option(name, name));
    }
    function render(page) {
        const rows = catalog.filter(row => !category.value || category.value === row[1]);
        const pages = Math.ceil(rows.length / 3);
        get('.quiz-grid').innerHTML = rows.slice(page * 3, page * 3 + 3).map(([image, name, title, intro]) => `
            <li class="card quiz-card">
                <div class="quiz-background-art"><img class="quiz-background-image" src="../static/img/quiz_backgrounds/${image}.webp" alt=""></div>
                <p class="quiz-card-tags"><span class="tag">Категория: ${name}</span></p>
                <h3 class="quiz-card-title">${title}</h3>
                <p class="quiz-card-description">${intro}</p>
                <p class="quiz-card-author">Автор: alex</p>
                <p class="quiz-card-meta">3 раунда · 30 вопросов</p>
            </li>`).join('');
        get('#counter').textContent = (page + 1) + ' из ' + pages;
        get('#prev').disabled = page === 0;
        get('#next').disabled = page + 1 === pages;
        get('#prev').onclick = () => render(page - 1);
        get('#next').onclick = () => render(page + 1);
    }
    category.onchange = () => render(0);
    render(0);

    function replay() {
        document.body.dataset.mode = mode.value;
        const center = get('.launches').getBoundingClientRect();
        document.querySelectorAll('.launch').forEach((card, i) => {
            card.getAnimations().filter(animation => animation.id === 'arrival').forEach(animation => animation.cancel());
            if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
            const rect = card.getBoundingClientRect();
            const side = i % 2 ? 1 : -1;
            let x = 0, y = -rect.bottom - 50, angle = side * 11, scale = .94;
            if (mode.value === 'fan') {
                x = center.left + center.width / 2 - rect.left - rect.width / 2;
                y = center.top + center.height / 2 - rect.top - rect.height / 2 + 60;
                angle = (i - 1.5) * 23;
                scale = .24;
            } else if (mode.value === 'slide') {
                x = side > 0 ? innerWidth - rect.left : -rect.right;
                y = 0;
                angle = side * 5;
            }
            const horizontal = mode.value === 'slide';
            const frame = (dx, dy, turn, size, offset) => ({
                transform: `translate(${dx}px,${dy}px) rotate(${turn}deg) scale(${size})`,
                offset, easing: offset === 0 ? 'cubic-bezier(.36,.03,.75,.4)' : 'ease-out'
            });
            card.animate([
                {...frame(x,y,angle,scale,0), opacity:0},
                {opacity:1, offset:.32},
                frame(horizontal ? -side * 19 : 0, 7, -side * 2, .98, .51),
                frame(horizontal ? side * 8 : 0, -19, side * 1.5, 1.025, .67),
                frame(0, 3, -.5 * side, .995, .81),
                frame(0, -4, 0, 1, .9),
                frame(0, 0, 0, 1, 1)
            ], {id:'arrival', duration:790, delay:i * 95, fill:'backwards'});
        });
    }
    function route() {
        if (get('#site-nav').classList.contains('is-open')) get('#nav-toggle').click();
        const key = location.hash.slice(1);
        const collection = ['mine','saved','discover'].includes(key);
        const home = !collection && !Object.hasOwn(names,key);
        get('#home').hidden = !home;
        get('#destination').hidden = home;
        get('#collection').hidden = !collection;
        get('#stub').hidden = collection;
        get('#heading').textContent = collection ? 'Квизы' : names[key] || '';
        links[0].classList.toggle('is-active', collection);
        links[1].classList.toggle('is-active', key === 'friends');
        if (collection) get('[aria-controls="' + key + '"]').click();
        window.scrollTo(0,0);
        if (home) replay();
    }
    get('.logo').href = '#home';
    links[0].href = '#mine';
    links[1].href = '#friends';
    document.querySelectorAll('a[href="#"]').forEach(link => link.onclick = event => event.preventDefault());
    window.addEventListener('hashchange', route);
    mode.onchange = get('#replay').onclick = () => {
        if (get('#home').hidden) location.hash = 'home';
        else replay();
    };
    function theme() {
        get('#dark').disabled = !get('#theme').checked;
        get('#wall').classList.toggle('site-background', get('#picture').checked);
    }
    get('#theme').onchange = get('#picture').onchange = theme;
    theme();
    route();
})();
