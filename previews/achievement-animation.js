(() => {
    const $ = id => document.getElementById(id);
    const dialog = $('ceremony');
    const bell = document.querySelector('.header-notifications');
    const kinds = ['series_audience', 'author_audience', 'player_completed_series', 'author_popular_series'];
    const key = 'quizcrowd.preview.ceremony.v1';
    let state, timer, flying = false;
    const label = ([i]) => $('kind').options[i].text;
    function levels() {
        const i = $('kind').selectedIndex;
        const values = [1, 5, 10, 25, 50];
        if (i !== 3) values.push(100);
        if (i < 2) values.push(500, 1000);
        const previous = Number($('level').value);
        $('level').replaceChildren(...values.map(n => new Option(n, n)));
        $('level').value = values.includes(previous) ? previous : 50;
    }
    function sync() {
        try { sessionStorage.setItem(key, JSON.stringify(state)); } catch {}
        const count = 3 + state.done;
        bell.querySelector('.notification-count').textContent = count;
        bell.setAttribute('aria-label', 'Уведомления, непрочитанных: ' + count);
        $('inbox').querySelector('ul').replaceChildren(...state.queue.slice(0, state.done).map(item => {
            const li = document.createElement('li');
            li.textContent = label(item) + ' · ' + item[1];
            return li;
        }));
        $('status').textContent = 'Вручено ' + state.done + ' из ' + state.queue.length +
            '. Откройте колокольчик, чтобы посмотреть уведомления.';
    }
    const motion = window.AwardMotion;
    function reveal() {
        flying = false;
        const [i, level] = state.queue[state.done];
        motion.reveal({
            kind:kinds[i], level, title:'Города мира',
            position:state.done + 1, total:state.queue.length
        }, state.effect === 'arc');
        timer = setTimeout(() => finish(false), 3500);
    }
    async function finish(all) {
        if (flying || !dialog.open) return;
        flying = true;
        clearTimeout(timer);
        const number = all ? state.queue.length - state.done : 1;
        await motion.fly(all, state.effect === 'arc');
        state.done += number;
        sync();
        motion.close();
        await motion.ring(number);
        if (state.done < state.queue.length) reveal();
        else flying = false;
    }
    function start(many) {
        if (flying || dialog.open) return;
        const queue = [[$('kind').selectedIndex, Number($('level').value)]];
        if (many) queue.push(...[[0,5],[1,10],[3,25],[2,100],[0,500],[1,1000]].filter(
            ([i,n])=> i !== queue[0][0] || n !== queue[0][1]));
        if (many && queue.length < 7) queue.push([3,50]);
        state = {queue, done:0, effect:$('effect').value};
        sync();
        window.scrollTo({top:0,behavior:'instant'});
        reveal();
    }
    $('kind').onchange = levels;
    levels();
    $('theme').onchange = () => { $('dark').disabled = !$('theme').checked; };
    $('one').onclick = () => start(false);
    $('many').onclick = () => start(true);
    $('skip').onclick = () => finish(false);
    $('skip-all').onclick = () => finish(true);
    dialog.oncancel = e => { e.preventDefault(); finish(false); };
    dialog.onclick = e => { if (!e.target.closest('button')) finish(false); };
    bell.onclick = e => { e.preventDefault(); if (!flying) $('inbox').showModal(); };
    try { state = JSON.parse(sessionStorage.getItem(key)); } catch {}
    if (state) {
        sync();
        $('effect').value = state.effect;
        if (state.done < state.queue.length) {
            history.scrollRestoration = 'manual';
            window.scrollTo(0,0);
            reveal();
        }
    }
})();
