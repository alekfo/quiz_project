(() => {
    const dialog = document.getElementById('ceremony');
    const bell = document.querySelector('.header-notifications');
    const motion = window.AwardMotion;
    if (!dialog || !bell || !motion) return;
    const {queue, claimUrl} = dialog.dataset;
    const csrf = dialog.querySelector('[name=csrfmiddlewaretoken]').value;
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    let stopped = false;

    async function post(url, data = {}) {
        const response = await fetch(url, {
            method: 'POST', mode: 'same-origin', redirect: 'error',
            headers: {'X-CSRFToken': csrf},
            body: new URLSearchParams({queue, ...data}),
            signal: AbortSignal.timeout(4500)
        });
        if (!response.ok) throw new Error('Вручение недоступно');
        return response.json();
    }

    function updateCount(count) {
        let counter = bell.querySelector('.notification-count');
        if (count && !counter) {
            counter = document.createElement('span');
            counter.className = 'notification-count';
            counter.setAttribute('aria-hidden', 'true');
            bell.append(counter);
        }
        if (counter) {
            counter.hidden = !count;
            counter.textContent = count > 99 ? '99+' : count;
        }
        bell.setAttribute('aria-label', count ? 'Уведомления, непрочитанных: ' + count : 'Уведомления');
    }

    function show(item) {
        return new Promise(resolve => {
            const controller = new AbortController();
            const options = {signal: controller.signal};
            function finish(action) {
                controller.abort();
                clearTimeout(timer);
                resolve(action);
            }
            const timer = setTimeout(() => finish('one'), 3500);
            dialog.addEventListener('click', event => {
                finish(event.target.closest('#skip-all') ? 'all' : 'one');
            }, options);
            dialog.addEventListener('cancel', event => {
                event.preventDefault();
                finish('one');
            }, options);
            document.addEventListener('visibilitychange', () => {
                if (document.hidden) finish('pause');
            }, options);
            motion.reveal(item);
        });
    }

    async function run() {
        // Дожидаемся завершения появления карточек главного меню.
        await delay(1100);
        while (!stopped) {
            if (document.hidden) {
                await new Promise(resolve => document.addEventListener('visibilitychange', resolve, {once:true}));
                continue;
            }
            const started = Date.now();
            const item = await post(claimUrl);
            if (item.status === 'done') {
                updateCount(item.unread);
                return;
            }
            if (item.status === 'busy') {
                await delay(item.retry_ms);
                continue;
            }
            const deadline = started + item.lease_ms;
            if (stopped || document.hidden || Date.now() + 5000 >= deadline) continue;
            if (bell.getBoundingClientRect().top < 0) window.scrollTo({top:0, behavior:'instant'});
            const action = await show(item);
            if (action === 'pause' || stopped || Date.now() + 900 >= deadline) {
                motion.close();
                continue;
            }
            const all = action === 'all';
            await motion.fly(all);
            if (stopped || document.hidden || Date.now() >= deadline) {
                motion.close();
                continue;
            }
            const confirm = () => post(item.confirm_url, {claim:item.claim, all:all ? '1' : '0'});
            // При потере ответа повторяем ту же попытку, не запуская анимацию заново.
            const result = await confirm().catch(confirm);
            motion.close();
            updateCount(result.unread);
            if (result.added) await motion.ring(result.added);
            if (result.status === 'delivered' && (all || item.position === item.total)) return;
        }
    }

    window.addEventListener('pagehide', () => {
        stopped = true;
        motion.close();
    }, {once:true});
    run().catch(() => {
        motion.close();
        // Неподтверждённая награда останется до следующего открытия меню.
    });
})();
