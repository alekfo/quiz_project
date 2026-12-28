'use strict';

const byId = id => document.getElementById(id);
const categories = [
    ['Аудитория квиза', 'series_audience'],
    ['Аудитория автора', 'author_audience'],
    ['Завершённые квизы', 'player_completed_series'],
    ['Востребованные квизы', 'author_popular_series'],
];

function row(category, scope) {
    const [label, kind] = categories[category];
    const levels = category === 3 ? [1, 5, 10, 25, 50] : byId('all').checked ? [1, 5, 10, 25, 50, 100] : [1, 5, 10, 50, 100];
    if (byId('all').checked && category < 2) levels.push(500, 1000);
    const badges = levels.map((level, index) => {
        const id = `${scope}-${category}-${level}`;
        const heading = category === 0 ? 'Путешествие вокруг света за восемьдесят вопросов о странах и городах' : label;
        const description = [
            index ? `${level} разных игроков прошли этот квиз до конца.` : 'Первый игрок прошёл этот квиз до конца.',
            index ? `${level} разных игроков завершили хотя бы один публичный квиз автора.` : 'Первый игрок завершил публичный квиз автора.',
            index ? `Пройдено ${level} разных квизов других авторов.` : 'Пройден первый квиз другого автора.',
            index ? `${level} квизов автора прошли до конца минимум по 5 разных игроков.` : 'Первый квиз автора прошли до конца минимум 5 разных игроков.',
        ][category];
        return `<li><span class="rating-hint-trigger achievement-trigger" tabindex="0"
                aria-label="${label}, ${level}" aria-describedby="${id}">
            <span class="achievement-badge rating-hint-label" data-kind="${kind}" data-level="${level}">
                <span class="achievement-face"><span class="achievement-level">${level}</span></span>
            </span></span>
            <span class="rating-tooltip achievement-tooltip" role="tooltip" id="${id}">
                <strong>${heading}</strong>${description}
            </span></li>`;
    }).join('');
    const list = `<ul class="achievement-list">${badges}</ul>`;
    return scope === 'profile' ? list : `<section><h3>${label}</h3>${list}</section>`;
}

function preview() {
    const empty = byId('empty').checked;
    byId('audience').textContent = byId('all').checked ? 1024 : 124;
    for (const [role, indices] of [['player', [2]], ['author', [0, 1, 3]]]) {
        byId(role + '-list').innerHTML = empty ? '<p>Пока нет достижений.</p>' :
            '<h3>Достижения</h3>' + indices.map(i => row(i, 'profile')).join('');
    }
    byId('gallery').innerHTML = categories.map((_, i) => row(i, 'gallery')).join('');
}

byId('theme').onchange = event => { byId('dark').disabled = !event.target.checked; };
byId('style-choice').onchange = event => { document.body.dataset.style = event.target.value; };
byId('all').onchange = preview;
byId('empty').onchange = preview;
preview();
