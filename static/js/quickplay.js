(() => {
    'use strict';

    const root = document.querySelector('#quickplay');
    if (!root) return;

    const screen = root.dataset.screen;
    const token = root.dataset.token;
    const stage = document.querySelector('#quickplay-stage');
    const media = document.querySelector('#quickplay-media');
    const controls = document.querySelector('#quickplay-controls');
    const title = document.querySelector('#quickplay-title');
    const status = document.querySelector('#quickplay-status');
    const error = document.querySelector('#quickplay-error');
    const dialog = document.querySelector('#quickplay-confirm');
    const csrf = document.querySelector('#quickplay-csrf input').value;
    const storageKey = `quickplay-rejoin-${token}`;
    const endpoint = new URL(screen === 'invitation' ? '../' : './', location.href);
    const phases = {
        lobby: 'Лобби',
        round_ready: 'Готовность к раунду',
        question_media: 'Показ вопроса',
        question_open: 'Приём ответов',
        question_verdict: 'Вердикт',
        round_results: 'Итоги раунда',
        finished: 'Итог игры',
    };

    let state = null;
    let revision = 0;
    let busy = false;
    let refreshing = false;
    let revoked = false;
    let socket;
    let socketRetry;
    let timer;
    let selectedOption = null;
    let mediaKey = '';
    let verdictKey = '';
    let invitationRequest = null;
    let claimed = false;
    let claimInProgress = false;
    let deadlineRefreshAt = 0;
    let invitationExpanded = false;
    let hadNativeFullscreen = false;
    if (screen === 'invitation') {
        try { invitationRequest = sessionStorage.getItem(storageKey); } catch {}
    }

    function element(tag, text, className) {
        const node = document.createElement(tag);
        if (text !== undefined) node.textContent = text;
        if (className) node.className = className;
        return node;
    }

    function button(text, handler, className = '', disabled = false) {
        const node = element('button', text, `btn ${className}`.trim());
        node.type = 'button';
        node.disabled = disabled;
        node.addEventListener('click', handler);
        return node;
    }

    function link(text, href) {
        const node = element('a', text, 'btn');
        node.href = href;
        return node;
    }

    function addActions(parent, ...items) {
        const row = element('div', undefined, 'quickplay-actions');
        row.append(...items);
        parent.append(row);
    }

    function showError(text = '') {
        error.hidden = !text;
        error.textContent = text;
    }

    function rememberTransfer(id) {
        invitationRequest = id;
        try {
            if (id) sessionStorage.setItem(storageKey, id);
            else sessionStorage.removeItem(storageKey);
        } catch {}
    }

    async function request(url, data) {
        const headers = {Accept: 'application/json'};
        const options = {headers, cache: 'no-store'};
        if (data !== undefined) {
            options.method = 'POST';
            options.body = new URLSearchParams(data);
            headers['X-CSRFToken'] = csrf;
        }
        const response = await fetch(url, options);
        const payload = response.headers.get('Content-Type')?.includes('application/json')
            ? await response.json() : null;
        if (!response.ok || !payload) {
            const detail = payload?.error || Object.values(payload?.errors || {}).flat().join(' ');
            const errorText = response.status === 404 ? 'Комната или действие больше недоступны.'
                : 'Действие не выполнено. Обновите состояние и попробуйте снова.';
            const failure = new Error(detail || errorText);
            failure.status = response.status;
            throw failure;
        }
        return payload;
    }

    function disconnected() {
        if (revoked) return;
        status.hidden = false;
        status.textContent = 'Соединение прервано. Восстанавливаем…';
    }

    function revoke() {
        revoked = true;
        clearTimeout(socketRetry);
        showError('Доступ к комнате закончился.');
        stage.replaceChildren();
        controls.replaceChildren();
        media.replaceChildren();
        media.hidden = true;
        timer = null;
        status.hidden = true;
        if (screen === 'player') {
            addActions(controls, link('Открыть приглашение', new URL('entry/', endpoint)));
        }
    }

    async function refresh() {
        if (refreshing || revoked) return;
        refreshing = true;
        const before = revision;
        try {
            const payload = await request(location.pathname);
            if (before === revision) applyState(payload);
        } catch (failure) {
            if (failure.status === 404) revoke();
            else disconnected();
        } finally {
            refreshing = false;
        }
    }

    async function act(path, data = {}, onSuccess) {
        if (busy || revoked) return;
        busy = true;
        showError();
        try {
            const payload = await request(new URL(path, endpoint), data);
            if (onSuccess) onSuccess(payload);
            else await refresh();
        } catch (failure) {
            showError(failure.message);
            await refresh();
        } finally {
            busy = false;
        }
    }

    function confirmAction(text, action) {
        if (dialog.open || busy) return;
        document.querySelector('#quickplay-confirm-text').textContent = text;
        dialog.returnValue = '';
        dialog.addEventListener('close', () => {
            if (dialog.returnValue === 'confirm') action();
        }, {once: true});
        dialog.showModal();
    }

    function present() {
        root.classList.add('is-presenting');
        root.requestFullscreen?.().catch(() => {});
        render();
    }

    function leavePresentation() {
        root.classList.remove('is-presenting');
        if (document.fullscreenElement === root) document.exitFullscreen().catch(() => {});
        render();
    }

    function invitationCard(path) {
        const box = element('div', undefined, 'quickplay-invite');
        const url = new URL(path, location.origin).href;
        const code = element('canvas');
        code.setAttribute('role', 'img');
        code.setAttribute('aria-label', 'QR-код приглашения');
        if (window.drawQuickplayQr?.(code, url)) box.append(code);
        const field = element('input');
        field.type = 'url';
        field.readOnly = true;
        field.value = url;
        field.setAttribute('aria-label', 'Ссылка-приглашение');
        const copy = button('Копировать ссылку', async () => {
            try {
                await navigator.clipboard.writeText(url);
                copy.textContent = 'Ссылка скопирована';
            } catch {
                field.focus();
                field.select();
                showError('Скопируйте выделенную ссылку.');
            }
        });
        box.append(field, copy);
        return box;
    }

    function rules() {
        if (!state.round) return;
        stage.append(element('h2', `Раунд ${state.round_index + 1} из ${state.round_count} · ${state.round.subject}`));
        if (state.description) stage.append(element('p', state.description));
        const list = element('ul', undefined, 'start-rules');
        list.append(
            element('li', `Вопросов: ${state.round.question_count} · На ответ: ${state.round.time_limit_seconds} с`),
            element('li', state.round.dynamic_scoring_mode ? '⚡ Блиц-раунд · Чем быстрее верный ответ, тем больше очков.'
                : `Очков за верный ответ: ${state.round.points_per_correct}`),
        );
        stage.append(list);
    }

    function standings(rows, heading) {
        stage.append(element('h2', heading));
        if (!rows.length) {
            stage.append(element('p', 'В партии не было игроков.'));
            return;
        }
        const wrapper = element('div', undefined, 'rankings-table-scroll');
        const table = element('table', undefined, 'rankings-table');
        table.setAttribute('aria-label', heading);
        const head = table.createTHead().insertRow();
        for (const label of ['Игрок', 'Очки']) {
            const cell = element('th', label);
            cell.scope = 'col';
            head.append(cell);
        }
        const body = table.createTBody();
        for (const row of rows) {
            const tr = body.insertRow();
            const cell = element('th', row.nickname + (row.status === 'excluded' ? ' · исключён' : ''));
            cell.scope = 'row';
            tr.append(cell);
            tr.insertCell().textContent = row.points;
        }
        wrapper.append(table);
        stage.append(wrapper);
    }

    function paintPlayers() {
        stage.append(element('h2', 'Игроки'));
        const list = element('ul', undefined, 'quickplay-list');
        for (const player of state.players || []) {
            const row = element('li');
            let label = player.nickname;
            if (player.status === 'excluded') label += ' · исключён';
            else if (state.phase === 'round_ready') label += player.is_ready ? ' · готов' : ' · ждём готовности';
            else if (state.phase === 'question_open') label += player.has_answered ? ' · ответил' : ' · ждём ответа';
            row.append(element('span', label));
            if (player.status === 'active') {
                row.append(button('Исключить', () => confirmAction(`Исключить игрока «${player.nickname}»?`,
                    () => act(`players/${player.id}/exclude/`)), 'btn-ghost'));
            }
            list.append(row);
        }
        if (list.childElementCount) stage.append(list);
        else stage.append(element('p', 'Пока никто не вошёл.'));
    }

    function paintTransfers() {
        for (const transfer of state.rejoin_requests || []) {
            const label = element('p', `Перенос участия: ${transfer.nickname}`);
            stage.append(label);
            const path = `rejoin/${transfer.id}/decision/`;
            addActions(stage,
                button('Подтвердить перенос', () => act(path, {decision: 'approve'}), 'btn-primary'),
                button('Отклонить', () => act(path, {decision: 'reject'})));
        }
    }

    function paintOptions() {
        if (!state.question.options) return;
        const options = element('ul', undefined, 'quickplay-options');
        for (const option of state.question.options) {
            const correct = option.id === state.question.correct_option_id;
            options.append(element('li', option.text + (correct ? ' · верный ответ' : ''),
                correct ? 'is-correct' : ''));
        }
        stage.append(options);
    }

    function paintTimer() {
        if (state.phase !== 'question_open' || !state.answer_deadline) return;
        const label = element('p');
        const progress = element('progress');
        progress.setAttribute('aria-label', 'Осталось времени на ответ');
        progress.max = Math.max(1, state.round?.time_limit_seconds || 1);
        timer = {label, progress, deadline: Date.parse(state.answer_deadline)};
        stage.append(label, progress);
        tickTimer();
    }

    function tickTimer() {
        if (!timer) return;
        const remaining = Math.max(0, (timer.deadline - Date.now()) / 1000);
        timer.label.textContent = `Осталось ${Math.ceil(remaining)} с`;
        timer.progress.value = remaining;
        if (remaining === 0 && Date.now() >= deadlineRefreshAt) {
            deadlineRefreshAt = Date.now() + 1250;
            if (socket?.readyState === WebSocket.OPEN) socket.send('refresh');
            else refresh();
        }
    }

    function paintMedia() {
        const question = state.question;
        const visible = screen === 'host' && question?.media_url && question.media_kind
            && (state.phase === 'question_media' || question.media_kind === 'image');
        const key = visible ? question.media_url : '';
        if (key === mediaKey) return;
        mediaKey = key;
        media.replaceChildren();
        media.hidden = !visible;
        if (!visible) return;

        const node = element(question.media_kind === 'image' ? 'img' : question.media_kind);
        const finish = () => {
            if (state.phase === 'question_media' && state.question?.id === question.id) {
                if (busy) setTimeout(finish, 100);
                else act(`question/${question.id}/media/finish/`);
            }
        };
        node.addEventListener('error', () => showError('Файл недоступен. Можно продолжить без медиа.'));
        if (node.tagName === 'IMG') {
            node.alt = 'Изображение к вопросу';
            node.addEventListener('load', finish);
        } else {
            node.controls = true;
            node.preload = 'auto';
            node.playsInline = true;
            node.addEventListener('ended', finish);
        }
        node.src = question.media_url;
        media.append(node);
        if (node.tagName !== 'IMG') {
            node.play().catch(failure => {
                if (failure.name === 'NotAllowedError') showError('Нажмите «Воспроизвести» на плеере.');
            });
        }
    }

    function renderHost() {
        const phase = state.phase;
        if (phase === 'lobby') {
            const hasPlayers = state.players.some(player => player.status === 'active');
            stage.append(invitationCard(state.invite_url));
            paintPlayers();
            addActions(controls, button('Начать квиз', () => {
                present();
                act('begin/');
            }, 'btn-primary btn-lg', !hasPlayers));
        } else if (phase === 'round_ready') {
            rules();
            if (state.invite_url) {
                const details = element('details', undefined, 'disclosure');
                details.open = invitationExpanded;
                details.addEventListener('toggle', () => {
                    if (details.isConnected) invitationExpanded = details.open;
                });
                details.append(element('summary', 'Показать приглашение', 'btn'), invitationCard(state.invite_url));
                stage.append(details);
            }
            paintPlayers();
            paintTransfers();
            if (state.overall_standings) standings(state.overall_standings, 'Общая таблица');
            const players = state.players.filter(player => player.status === 'active');
            addActions(controls, button('Начать раунд', () => act('round/start/', {round_index: state.round_index}),
                'btn-primary btn-lg', !players.length || players.some(player => !player.is_ready)));
        } else if (state.question) {
            const question = state.question;
            const path = `question/${question.id}/`;
            stage.append(element('h2', question.text));
            paintOptions();
            paintTimer();
            if (question.fact) stage.append(element('p', question.fact));
            paintPlayers();
            if (phase === 'question_media') {
                addActions(controls, button('Продолжить без медиа', () => act(path + 'media/finish/')));
            } else if (phase === 'question_open') {
                addActions(controls, button('Закрыть вопрос', () => confirmAction('Закрыть приём ответов?',
                    () => act(path + 'close/')), 'btn-danger'));
            } else {
                addActions(controls, button('Далее', () => act(path + 'next/'), 'btn-primary btn-lg'));
            }
        } else if (phase === 'round_results') {
            standings(state.round_standings, 'Очки за раунд');
            addActions(controls, button('Далее', () => act('round/next/', {round_index: state.round_index}), 'btn-primary btn-lg'));
        } else if (phase === 'finished') {
            standings(state.overall_standings, 'Общие итоги');
        }

        if (phase !== 'finished') {
            addActions(controls, button('Завершить игру', () => confirmAction(
                'Завершить игру и показать итог? Набранные очки сохранятся.', () => act('finish/')), 'btn-danger'));
        }
        if (root.classList.contains('is-presenting')) {
            addActions(controls, button('Выйти из полноэкранного режима', leavePresentation, 'btn-ghost'));
        } else if (phase !== 'lobby') {
            addActions(controls, button('На весь экран', present, 'btn-ghost'));
        }
    }

    function renderAnswer() {
        const question = state.question;
        const form = element('form');
        const options = element('div', undefined, 'quickplay-options');
        const submit = element('button', 'Ответить', 'btn btn-primary btn-lg');
        submit.type = 'submit';
        submit.disabled = selectedOption === null;
        for (const option of question.options) {
            const label = element('label');
            const input = element('input');
            input.type = 'radio';
            input.name = 'option_id';
            input.value = option.id;
            input.checked = option.id === selectedOption;
            input.addEventListener('change', () => {
                selectedOption = option.id;
                submit.disabled = false;
            });
            label.append(input, document.createTextNode(option.text));
            options.append(label);
        }
        form.append(options, submit);
        form.addEventListener('submit', event => {
            event.preventDefault();
            if (selectedOption !== null) act(`question/${question.id}/answer/`, {option_id: selectedOption}, verdict => {
                if (state.question?.id === question.id && !state.verdict) applyState({...state, verdict});
                refresh();
            });
        });
        stage.append(form);
    }

    function paintVerdict() {
        const verdict = state.verdict;
        const key = `${state.question.id}:${verdict.option_id || 'skipped'}`;
        const panel = element('div', undefined, `card quickplay-verdict${key !== verdictKey ? ' is-new' : ''}`);
        verdictKey = key;
        panel.append(element('h2', verdict.is_skipped ? 'Вопрос пропущен' : verdict.is_correct ? 'Верно!' : 'Неверно'));
        panel.append(element('p', `Очки за ответ: ${verdict.points_awarded}`));
        if (verdict.fact) panel.append(element('p', verdict.fact));
        stage.append(panel);
    }

    function renderPlayer() {
        const phase = state.phase;
        if (phase === 'lobby') {
            stage.append(element('p', `${state.nickname}, ждём, когда ведущий начнёт квиз.`));
        } else if (phase === 'round_ready') {
            rules();
            addActions(controls, button(state.is_ready ? 'Вы готовы' : 'Готов', () =>
                act('ready/', {round_index: state.round_index}), 'btn-primary btn-lg', state.is_ready));
        } else if (phase === 'question_media') {
            stage.append(element('p', 'Смотрите или слушайте вопрос на общем экране.'));
        } else if (state.verdict) {
            paintVerdict();
        } else if (phase === 'question_open' && state.question?.options) {
            paintTimer();
            renderAnswer();
        } else if (phase === 'round_results') {
            stage.append(element('h2', `Очки за раунд: ${state.round_result.points}`),
                element('p', 'Ждём перехода ведущего.'));
        } else if (phase === 'finished') {
            stage.append(element('h2', `Ваш итог: ${state.overall_result.points}`));
        }
    }

    async function checkTransfer() {
        if (!invitationRequest || claimInProgress || claimed || revoked) return;
        claimInProgress = true;
        try {
            const payload = await request(new URL(`rejoin/${invitationRequest}/claim/`, endpoint), {});
            if (payload.status === 'approved') {
                claimed = true;
                rememberTransfer(null);
                location.replace(endpoint);
            } else if (payload.status !== 'pending') {
                rememberTransfer(null);
                showError(payload.status === 'rejected' ? 'Ведущий отклонил запрос.' : 'Запрос на перенос отменён.');
                render();
            }
        } catch (failure) {
            if (failure.status === 404) {
                rememberTransfer(null);
                showError('Запрос больше не действует. Отправьте новый, когда ведущий откроет готовность.');
                render();
            }
        } finally {
            claimInProgress = false;
        }
    }

    function renderInvitation(nickname) {
        if (invitationRequest) {
            stage.append(element('p', 'Ждём подтверждения ведущего.'));
        } else if (state.player_url) {
            addActions(stage, link('Вернуться к игре', state.player_url));
        } else if (state.can_join || state.can_rejoin) {
            const form = element('form', undefined, 'quiz-form');
            const label = element('label', state.can_join ? 'Игровой ник' : 'Ваш прежний игровой ник');
            const input = element('input');
            input.id = 'quickplay-nickname';
            input.name = 'nickname';
            input.maxLength = 50;
            input.required = true;
            input.value = nickname;
            label.htmlFor = input.id;
            const submit = element('button', state.can_join ? 'Войти в игру' : 'Восстановить участие', 'btn btn-primary btn-lg');
            submit.type = 'submit';
            form.append(label, input, submit);
            form.addEventListener('submit', event => {
                event.preventDefault();
                if (state.can_join) {
                    act('join/', {nickname: input.value}, () => location.assign(endpoint));
                } else {
                    act('rejoin/', {nickname: input.value, round_index: state.round_index}, payload => {
                        rememberTransfer(payload.request_id);
                        render();
                        checkTransfer();
                    });
                }
            });
            stage.append(form);
        } else {
            stage.append(element('p', state.phase === 'finished' ? 'Партия завершена.'
                : 'Набор закрыт. Восстановление участия доступно между раундами.'));
        }
    }

    function render() {
        if (revoked) return;
        const nickname = document.querySelector('#quickplay-nickname')?.value || '';
        stage.replaceChildren();
        controls.replaceChildren();
        timer = null;
        status.hidden = false;
        status.textContent = phases[state.phase] || 'Быстрая игра';
        if (state.title) title.textContent = state.title;
        if (screen === 'host') renderHost();
        else if (screen === 'player') renderPlayer();
        else renderInvitation(nickname);
        paintMedia();
    }

    function applyState(payload) {
        if (revoked) return;
        revision++;
        if (state && JSON.stringify(state) === JSON.stringify(payload)) {
            status.textContent = phases[state.phase] || 'Быстрая игра';
            return;
        }
        if (state?.question?.id !== payload.question?.id) {
            selectedOption = null;
            deadlineRefreshAt = 0;
        }
        state = payload;
        render();
    }

    function connect() {
        if (revoked || screen === 'invitation' || !window.WebSocket) return;
        const path = screen === 'host' ? `room/${state.room_id}/` : `invite/${encodeURIComponent(token)}/`;
        const url = new URL(`/ws/quickplay/${path}`, location.origin);
        url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
        socket = new WebSocket(url);
        socket.addEventListener('message', event => {
            const payload = JSON.parse(event.data);
            if (payload.type === 'state') applyState(payload.state);
        });
        socket.addEventListener('close', event => {
            if (event.code === 4404) revoke();
            else if (!revoked) {
                disconnected();
                refresh();
                socketRetry = setTimeout(connect, 3000);
            }
        });
    }

    applyState(JSON.parse(document.querySelector('#quickplay-initial').textContent));
    connect();
    setInterval(tickTimer, 200);
    setInterval(() => {
        if (screen === 'invitation') {
            refresh();
            checkTransfer();
        } else if (socket?.readyState !== WebSocket.OPEN) refresh();
    }, 3500);
    setInterval(() => {
        if (!revoked && socket?.readyState === WebSocket.OPEN) socket.send('refresh');
    }, 15000);
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden) refresh();
    });
    document.addEventListener('fullscreenchange', () => {
        const isNativeFullscreen = document.fullscreenElement === root;
        if (hadNativeFullscreen && !isNativeFullscreen) {
            root.classList.remove('is-presenting');
            render();
        }
        hadNativeFullscreen = isNativeFullscreen;
    });
})();
