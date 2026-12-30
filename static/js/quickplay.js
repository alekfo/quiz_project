(() => {
    'use strict';

    const root = document.querySelector('#quickplay');
    if (!root) return;

    const screen = root.dataset.screen;
    const token = root.dataset.token;
    const stage = document.querySelector('#quickplay-stage');
    const prompt = document.querySelector('#quickplay-prompt');
    const media = document.querySelector('#quickplay-media');
    const controls = document.querySelector('#quickplay-controls');
    const presentationFooter = document.querySelector('#quickplay-presentation-footer');
    document.querySelector('#quickplay-exit-presentation')?.addEventListener('click', leavePresentation);
    const title = document.querySelector('#quickplay-title');
    const status = document.querySelector('#quickplay-status');
    const scoreValue = document.querySelector('#quickplay-score');
    const scoreLabel = document.querySelector('#quickplay-score-label');
    const error = document.querySelector('#quickplay-error');
    const dialog = document.querySelector('#quickplay-confirm');
    const csrf = document.querySelector('#quickplay-csrf input').value;
    const storageKey = `quickplay-rejoin-${token}`;
    const endpoint = new URL(screen === 'invitation' ? '../' : './', location.href);
    const phases = {
        lobby: 'Лобби',
        round_ready: 'Готовность к раунду',
        question_reading: 'Чтение вопроса',
        question_media: 'Показ вопроса',
        question_open: 'Приём ответов',
        question_verdict: 'Вердикт',
        round_results: 'Итоги раунда',
        finished: 'Итог игры',
    };

    let state = null;
    let revision = 0;
    let busy = false;
    let launch = null;
    let refreshing = false;
    let revoked = false;
    let socket;
    let socketRetry;
    let timer;
    let selectedOption = null;
    let mediaKey = '';
    let reviewedFact = null;
    let serverOffset = 0;

    function serverNow() {
        return performance.now() + serverOffset;
    }
    let pendingAnswerQuestion = null;
    let verdictAnimationTimeout;
    let scoreRevision = 0;
    let invitationRequest = null;
    let claimed = false;
    let claimInProgress = false;
    let deadlineRefreshAt = 0;
    let invitationExpanded = false;
    let presentedResults = null;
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
        cancelLaunch();
        revoked = true;
        clearTimeout(socketRetry);
        showError('Доступ к комнате закончился.');
        stage.replaceChildren();
        if (prompt) prompt.hidden = true;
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

    function cancelLaunch() {
        if (!launch) return;
        launch.controller.abort();
        clearTimeout(launch.timeout);
        root.inert = false;
        launch = null;
    }

    function canLaunch(snapshot) {
        const players = snapshot.players.filter(player => player.status === 'active');
        return players.length > 0 && (snapshot.phase === 'lobby' ||
            (snapshot.phase === 'round_ready' && players.every(player => player.is_ready)));
    }

    async function startWithMotion() {
        if (busy || revoked || launch || !canLaunch(state)) return;
        const begin = state.phase === 'lobby';
        // Запрос полноэкранного режима должен остаться внутри нажатия пользователя.
        if (begin) present();
        const current = {
            phase: state.phase, round: state.round_index, controller: new AbortController()
        };
        launch = current;
        root.inert = true;
        try {
            await window.QuizMotion?.play(begin ? 'warp' : 'count', {
                mount: root, hold: true, signal: current.controller.signal,
                title: state.title || title.textContent, round: current.round + 1, subject: state.round?.subject
            });
        } catch (error) {
            console.warn('Не удалось показать заставку', error);
        }
        if (launch !== current) return;
        if (document.hidden || !canLaunch(state)) {
            cancelLaunch();
            return;
        }
        // Таймер чтения и загрузка медиа начинаются на сервере только после отсчёта.
        current.timeout = setTimeout(() => {
            if (launch === current) {
                cancelLaunch();
                disconnected();
                refresh();
            }
        }, 15000);
        try {
            if (begin) await act('begin/');
            else await act('round/start/', {round_index: current.round});
        } finally {
            if (launch === current) cancelLaunch();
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
            } catch {
                field.focus();
                field.select();
                try {
                    if (!document.execCommand('copy')) throw new Error();
                    copy.focus();
                } catch {
                    window.QuizCrowd.showToast('Скопируйте выделенную ссылку вручную', 'error');
                    return;
                }
            }
            window.QuizCrowd.showToast('Ссылка скопирована', 'success');
        });
        box.append(field, copy);
        return box;
    }

    function rules(parent = stage) {
        if (!state.round) return;
        parent.append(element('h2', `Раунд ${state.round_index + 1} из ${state.round_count} · ${state.round.subject}`));
        const list = element('ul', undefined, 'start-rules');
        list.append(
            element('li', `Вопросов: ${state.round.question_count} · На ответ: ${state.round.time_limit_seconds} с`),
            element('li', state.round.dynamic_scoring_mode ? '⚡ Блиц-раунд · Чем быстрее верный ответ, тем больше очков.'
                : `Очков за верный ответ: ${state.round.points_per_correct}`),
        );
        parent.append(list);
    }

    function playerName(player) {
        const label = element('span', undefined, 'quickplay-player-name');
        const iconId = `quickplay-player-${player.icon_key}`;
        if (document.getElementById(iconId)) {
            const svgNamespace = 'http://www.w3.org/2000/svg';
            const icon = document.createElementNS(svgNamespace, 'svg');
            icon.setAttribute('class', 'nav-icon');
            icon.setAttribute('viewBox', '0 0 24 24');
            icon.setAttribute('aria-hidden', 'true');
            const shape = document.createElementNS(svgNamespace, 'use');
            shape.setAttribute('href', `#${iconId}`);
            icon.append(shape);
            label.append(icon);
        }
        label.append(element('span', player.nickname, 'players-status-name'));
        return label;
    }

    async function revealStandings(panel, rows, tableRows, finish) {
        const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
        for (const [index, player] of rows.slice(0, 3).entries()) {
            if (!panel.isConnected) return;
            const name = playerName(player);
            const points = element('p', String(player.points), 'quickplay-podium-points quickplay-result-pending');
            points.setAttribute('aria-label', `Очки: ${player.points}`);
            const playerResult = element('div', undefined, 'quickplay-podium-result');
            playerResult.append(name, points);
            panel.replaceChildren(element('p', `Место: ${index + 1}`), playerResult);
            await wait(1050);
            if (!panel.isConnected) return;
            points.classList.remove('quickplay-result-pending');
            await wait(2150);
            if (!panel.isConnected) return;
            const target = tableRows[index];
            target.classList.add('quickplay-result-pending');
            target.hidden = false;
            const from = playerResult.getBoundingClientRect();
            const to = target.getBoundingClientRect();
            const x = to.left + to.width / 2 - (from.left + from.width / 2);
            const y = to.top + to.height / 2 - (from.top + from.height / 2);
            await playerResult.animate([
                {transform: 'translate(0, 0) scale(1)', opacity: 1},
                {transform: `translate(${x}px, ${y}px) scale(.35)`, opacity: .2},
            ], {duration: 750, easing: 'ease-in-out', fill: 'forwards'}).finished.catch(() => {});
            if (!panel.isConnected) return;
            target.classList.remove('quickplay-result-pending');
        }
        finish();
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
        const resultKey = `${state.phase}:${state.round_index}`;
        const animate = presentedResults !== resultKey && typeof table.animate === 'function'
            && window.matchMedia('(prefers-reduced-motion: no-preference)').matches;
        presentedResults = resultKey;
        for (const row of rows) {
            const tr = body.insertRow();
            tr.hidden = animate;
            const cell = element('th');
            cell.append(playerName(row));
            if (row.status === 'excluded') cell.append(' · исключён');
            cell.scope = 'row';
            tr.append(cell);
            tr.insertCell().textContent = row.points;
        }
        wrapper.append(table);
        stage.append(wrapper);
        if (animate) {
            const tableRows = Array.from(body.rows);
            const presentation = element('div', undefined, 'quickplay-results-presentation');
            const panel = element('div', undefined, 'quickplay-podium');
            const finish = () => {
                for (const row of tableRows) {
                    row.classList.remove('quickplay-result-pending');
                    row.hidden = false;
                }
                presentation.remove();
            };
            const skip = button('Показать таблицу', () => {
                finish();
                table.tabIndex = -1;
                table.focus();
            }, 'btn-ghost');
            presentation.append(panel, skip);
            wrapper.before(presentation);
            revealStandings(panel, rows, tableRows, finish);
        }
    }

    function paintPlayers(parent = stage, heading = 'Игроки', standings = null) {
        parent.append(element('h2', heading));
        const list = element('ul', undefined, 'quickplay-list');
        const byId = new Map((state.players || []).map(player => [player.id, player]));
        const players = standings
            ? standings.map(result => ({...byId.get(result.id), ...result}))
            : byId.values();
        for (const player of players) {
            const row = element('li');
            row.append(playerName(player));
            if (standings) {
                const points = element('strong', String(player.points));
                points.setAttribute('aria-label', `Очки: ${player.points}`);
                row.append(points);
            }
            const actions = element('span', undefined, 'quickplay-player-actions');
            if (player.status === 'excluded') {
                actions.append(element('span', 'Исключён', 'tag tag-muted'));
            } else if (state.phase === 'round_ready') {
                actions.append(element('span', player.is_ready ? 'Готов' : 'Ждём готовности',
                    player.is_ready ? 'tag tag-success' : 'tag tag-muted'));
            } else if (state.phase === 'question_open' || state.phase === 'question_verdict') {
                const waiting = state.phase === 'question_open' ? 'Думает' : 'Пропустил';
                actions.append(element('span', player.has_answered ? 'Ответил' : waiting,
                    player.has_answered ? 'tag tag-success' : 'tag tag-muted'));
            }
            if (player.status === 'active') {
                actions.append(button('Исключить', () => confirmAction(`Исключить игрока «${player.nickname}»?`,
                    () => act(`players/${player.id}/exclude/`)), 'btn-ghost'));
            }
            row.append(actions);
            list.append(row);
        }
        if (list.childElementCount) parent.append(list);
        else parent.append(element('p', 'Пока никто не вошёл.'));
    }

    function paintRecovery() {
        const panel = root.querySelector('#quickplay-recovery');
        panel.hidden = !state.question || !state.invite_url;
        const details = panel.querySelector('details');
        if (panel.hidden) details.open = false;
        else if (!details.querySelector('.quickplay-invite')) {
            details.append(invitationCard(state.invite_url));
        }
        const transfers = panel.querySelector('#quickplay-transfers');
        transfers.replaceChildren();
        if (!panel.hidden) paintTransfers(transfers);
    }

    function paintTransfers(parent = stage) {
        for (const transfer of state.rejoin_requests || []) {
            const label = element('p', `Перенос участия: ${transfer.nickname}`);
            parent.append(label);
            const path = `rejoin/${transfer.id}/decision/`;
            addActions(parent,
                button('Подтвердить перенос', () => act(path, {decision: 'approve'}), 'btn-primary'),
                button('Отклонить', () => act(path, {decision: 'reject'})));
        }
    }

    function paintOptions(parent) {
        if (!state.question.options) return;
        const options = element('ul', undefined, 'quickplay-options');
        for (const option of state.question.options) {
            options.append(element('li', option.text));
        }
        parent.append(options);
    }

    function paintTimer(parent = stage) {
        if (state.phase !== 'question_open' || !state.answer_deadline) return;
        const container = element('div', undefined, 'timer');
        const track = element('div', undefined, 'timer-track');
        const fill = element('span', undefined, 'timer-fill');
        const label = element('span', undefined, 'timer-seconds');
        const limit = Math.max(1, state.round?.time_limit_seconds || 1);
        track.setAttribute('role', 'progressbar');
        track.setAttribute('aria-label', 'Оставшееся время, секунд');
        track.setAttribute('aria-valuemin', '0');
        track.setAttribute('aria-valuemax', String(limit));
        track.append(fill);
        container.append(track, label);
        timer = {container, track, fill, label, limit, deadline: Date.parse(state.answer_deadline)};
        parent.append(container);
        tickTimer();
    }

    function tickTimer() {
        if (state?.phase === 'question_reading' && serverNow() >= Date.parse(state.answers_opened_at)) {
            refreshQuestionState();
        }
        if (!timer) return;
        const remaining = Math.min(timer.limit, Math.max(0, (timer.deadline - serverNow()) / 1000));
        const share = Math.min(1, remaining / timer.limit);
        const seconds = Math.ceil(remaining);
        timer.fill.style.width = `${share * 100}%`;
        timer.container.classList.toggle('is-warning', share <= .5 && share > .25);
        timer.container.classList.toggle('is-danger', share <= .25);
        timer.container.classList.toggle('is-ending', remaining > 0 && seconds <= 5);
        if (seconds !== timer.seconds) {
            timer.seconds = seconds;
            timer.label.textContent = `${seconds} с`;
            timer.track.setAttribute('aria-valuenow', String(Math.min(timer.limit, seconds)));
        }
        if (remaining === 0) refreshQuestionState();
    }

    function refreshQuestionState() {
        if (revoked || performance.now() < deadlineRefreshAt) return;
        deadlineRefreshAt = performance.now() + 1250;
        if (socket?.readyState === WebSocket.OPEN) socket.send('refresh');
        else refresh();
    }

    function paintMedia() {
        const question = state.question;
        const visible = screen === 'host' && state.phase !== 'question_verdict' && question?.media_url && question.media_kind;
        const fact = screen === 'host' && state.phase === 'question_verdict' &&
            question.media_fact_url && reviewedFact !== question.id;
        const key = fact ? question.media_fact_url : visible ? question.media_url : '';
        if (key === mediaKey) return;
        mediaKey = key;
        root.classList.remove('can-skip-media');
        media.replaceChildren();
        root.classList.toggle('is-fact-view', Boolean(fact));
        media.hidden = !key;
        if (fact) return showFactMedia(question);
        if (!visible) return;

        const node = element(question.media_kind === 'image' ? 'img' : question.media_kind);
        const finish = () => {
            if (state.phase === 'question_media' && state.question?.id === question.id) {
                if (busy) setTimeout(finish, 100);
                else act(`question/${question.id}/media/finish/`);
            }
        };
        const allowSkip = () => {
            if (node.isConnected && state.phase === 'question_media') root.classList.add('can-skip-media');
        };
        node.addEventListener('stalled', allowSkip);
        node.addEventListener('error', () => {
            if (!node.isConnected) return;
            allowSkip();
            showError('Файл недоступен. Можно продолжить без медиа.');
        });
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
        if (node.tagName !== 'IMG' && state.phase === 'question_media') {
            node.play().catch(failure => {
                if (failure.name === 'NotAllowedError') showError('Нажмите «Воспроизвести» на плеере.');
            });
        }
    }

    function paintHostRoom() {
        const grid = element('div', undefined, 'lobby-grid quickplay-host-room');
        const roster = element('section', undefined, 'card quickplay-host-roster');
        const playerCount = state.players.filter(player => player.status === 'active').length;
        paintPlayers(roster, `Игроки · ${playerCount}`, state.overall_standings);
        if (state.round) {
            const round = element('section', undefined, 'card quickplay-host-round');
            rules(round);
            grid.append(round, roster);
        }
        if (state.invite_url) {
            if (state.phase === 'lobby') {
                const invitation = element('section', undefined, 'card lobby-card quickplay-host-invitation');
                invitation.append(element('h2', 'Приглашение'));
                invitation.append(invitationCard(state.invite_url));
                grid.append(invitation);
            } else {
                const details = element('details', undefined, 'card quickplay-host-invitation');
                details.open = invitationExpanded;
                details.addEventListener('toggle', () => {
                    if (details.isConnected) invitationExpanded = details.open;
                });
                details.append(element('summary', 'Приглашение'), invitationCard(state.invite_url));
                grid.append(details);
            }
        }
        if (!state.round) grid.append(roster);
        stage.append(grid);
    }

    function renderHost() {
        const phase = state.phase;
        paintRecovery();
        prompt.hidden = !state.question || phase === 'question_verdict';
        if (!prompt.hidden) prompt.replaceChildren(element('h2', state.question.text));
        if (phase === 'question_reading') return;
        if (phase === 'lobby') {
            paintHostRoom();
            addActions(controls, button('Начать квиз', startWithMotion, 'btn-primary btn-lg btn-pulse', !canLaunch(state)));
        } else if (phase === 'round_ready') {
            paintHostRoom();
            paintTransfers();
            addActions(controls, button('Начать раунд', startWithMotion,
                'btn-primary btn-lg btn-pulse', !canLaunch(state)));
        } else if (state.question) {
            const question = state.question;
            const path = `question/${question.id}/`;
            const answers = element('div', undefined, 'quickplay-question-answers');
            if (phase === 'question_verdict') {
                if (question.fact) {
                    const fact = element('aside', undefined, 'play-fact');
                    fact.append(element('h3', 'Любопытный факт', 'play-fact-title'), element('p', question.fact));
                    answers.append(fact);
                }
            } else {
                paintOptions(answers);
                paintTimer(answers);
            }
            const layout = element('div', undefined, 'quickplay-question-layout');
            if (answers.childElementCount) layout.append(answers);
            if (phase === 'question_open' || phase === 'question_verdict') {
                const roster = element('section', undefined, 'card quickplay-question-roster');
                paintPlayers(roster, 'Игроки', state.overall_standings);
                layout.append(roster);
            }
            stage.append(layout);
            if (phase === 'question_media') {
                addActions(controls, button('Продолжить без медиа', () => act(path + 'media/finish/')));
                return;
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
        if (!root.classList.contains('is-presenting') && phase !== 'lobby') {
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
            if (selectedOption === null || busy) return;
            pendingAnswerQuestion = question.id;
            act(`question/${question.id}/answer/`, {option_id: selectedOption}, ({score, ...verdict}) => {
                if (state.question?.id === question.id && !state.verdict) applyState({...state, score, verdict});
                refresh();
            }).finally(() => {
                if (pendingAnswerQuestion === question.id) pendingAnswerQuestion = null;
            });
        });
        stage.append(form);
    }

    function showFactMedia(question) {
        const image = question.media_fact_kind === 'image';
        const file = element(image ? 'img' : question.media_fact_kind);
        const back = button('В комнату', () => {
            if (state.question?.id !== question.id || !back.isConnected) return;
            reviewedFact = question.id;
            try { sessionStorage.setItem('quickplay-reviewed-' + state.room_id, String(question.id)); } catch {}
            if (!image) file.pause();
            if (root.classList.contains('is-presenting') && !document.fullscreenElement) {
                root.requestFullscreen?.().catch(() => {});
            }
            render();
        }, 'btn-primary btn-lg');
        back.classList.toggle('is-ready', image);
        if (image) {
            file.alt = 'Фото к факту';
        } else {
            file.controls = true;
            file.playsInline = true;
            file.preload = 'metadata';
            file.setAttribute('aria-label', file.tagName === 'AUDIO' ? 'Аудио к факту' : 'Видео к факту');
            file.addEventListener('ended', () => back.classList.add('is-ready'));
            file.addEventListener('play', () => back.classList.remove('is-ready'));
        }
        file.addEventListener('error', () => {
            file.replaceWith(element('p', 'Не удалось загрузить медиа факта.'));
            back.classList.add('is-ready');
        });
        media.append(file, back);
        file.src = question.media_fact_url;
    }

    function paintVerdict() {
        const verdict = state.verdict;
        const result = verdict.is_skipped ? 'is-timeout' : verdict.is_correct ? 'is-correct' : 'is-wrong';
        const panel = element('div', undefined, `verdict ${result}`);
        panel.setAttribute('role', 'status');
        const icon = element('span', verdict.is_skipped ? '⏱' : verdict.is_correct ? '✓' : '✗', 'verdict-icon');
        icon.setAttribute('aria-hidden', 'true');
        const title = element('p', verdict.is_skipped ? 'Вопрос пропущен ' : verdict.is_correct ? 'Верно! ' : 'Неверно ', 'verdict-title');
        title.append(element('span', `+${verdict.points_awarded}`, 'verdict-points'));
        panel.append(icon, title);
        stage.append(panel, element('p', state.phase === 'question_open'
            ? 'Ждём ответов остальных игроков.'
            : 'Смотрите на общий экран. Ждём ведущего.'));
        if (!verdict.is_skipped && pendingAnswerQuestion === state.question.id) {
            pendingAnswerQuestion = null;
            root.classList.add('is-revealed', verdict.is_correct ? 'is-flash-correct' : 'is-flash-wrong');
            clearTimeout(verdictAnimationTimeout);
            verdictAnimationTimeout = setTimeout(clearVerdictAnimation, 1100);
            if (verdict.is_correct && verdict.points_awarded > 0) animateScore(verdict.points_awarded);
        }
    }

    function animateScore(points) {
        if (!scoreValue || !Number.isFinite(state.score) || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
            return;
        }
        const total = state.score;
        const start = Math.max(0, total - points);
        const animationRevision = scoreRevision;
        const chip = element('span', `+${points}`, 'score-gain');
        chip.setAttribute('aria-hidden', 'true');
        scoreValue.classList.remove('is-flash');
        scoreValue.textContent = start;
        scoreValue.before(chip);
        chip.addEventListener('animationend', () => chip.remove(), {once: true});
        setTimeout(() => chip.remove(), 2600);

        setTimeout(() => {
            const startedAt = performance.now();
            function step(now) {
                if (scoreRevision !== animationRevision) return;
                const progress = Math.min((now - startedAt) / 700, 1);
                const eased = 1 - (1 - progress) ** 3;
                scoreValue.textContent = Math.round(start + (total - start) * eased);
                if (progress < 1) requestAnimationFrame(step);
                else scoreValue.classList.add('is-flash');
            }
            requestAnimationFrame(step);
        }, 400);
    }

    function clearVerdictAnimation() {
        root.classList.remove('is-revealed', 'is-flash-correct', 'is-flash-wrong');
    }

    function renderPlayer() {
        const phase = state.phase;
        if (phase === 'lobby') {
            stage.append(element('p', `${state.nickname}, ждём, когда ведущий начнёт квиз.`));
        } else if (phase === 'round_ready') {
            rules();
            addActions(controls, button(state.is_ready ? 'Вы готовы' : 'Готов', () =>
                act('ready/', {round_index: state.round_index}), 'btn-primary btn-lg', state.is_ready));
        } else if (phase === 'question_reading') {
            stage.append(element('p', 'Прочитайте вопрос на общем экране.'));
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
                showError('Запрос больше не действует. Отправьте новый запрос.');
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
            const label = element('label', state.can_join ? 'Придумайте имя' : 'Ваш прежний игровой ник');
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
                : 'Набор закрыт.'));
        }
    }

    function render() {
        if (revoked) return;
        const nickname = document.querySelector('#quickplay-nickname')?.value || '';
        const rosterSelector = ':is(.quickplay-host-roster, .quickplay-question-roster) .quickplay-list';
        const factScroll = stage.querySelector('.play-fact')?.scrollTop || 0;
        const rosterScroll = stage.querySelector(rosterSelector)?.scrollTop || 0;
        stage.replaceChildren();
        controls.replaceChildren();
        timer = null;
        root.dataset.phase = state.phase;
        if (presentationFooter) {
            presentationFooter.hidden = !root.classList.contains('is-presenting') ||
                ['question_reading', 'question_media'].includes(state.phase);
        }
        status.hidden = false;
        status.textContent = phases[state.phase] || 'Быстрая игра';
        if (state.title) title.textContent = state.title;
        if (screen === 'host') renderHost();
        else if (screen === 'player') renderPlayer();
        else renderInvitation(nickname);
        const roster = stage.querySelector(rosterSelector);
        paintMedia();
        if (roster) roster.scrollTop = rosterScroll;
        const fact = stage.querySelector('.play-fact');
        if (fact) fact.scrollTop = factScroll;
    }

    function applyState({server_time, ...payload}) {
        // Время устройства может отличаться на несколько часов.
        if (server_time) serverOffset = Date.parse(server_time) - performance.now();
        if (revoked) return;
        if (launch && (launch.phase !== payload.phase || launch.round !== payload.round_index || !canLaunch(payload))) {
            cancelLaunch();
        }
        revision++;
        if (state && JSON.stringify(state) === JSON.stringify(payload)) {
            status.textContent = phases[state.phase] || 'Быстрая игра';
            return;
        }
        if (state?.question?.id !== payload.question?.id) {
            reviewedFact = null;
            if (screen === 'host' && payload.question) {
                try {
                    const saved = sessionStorage.getItem('quickplay-reviewed-' + payload.room_id);
                    if (saved === String(payload.question.id)) reviewedFact = payload.question.id;
                } catch {}
            }
            selectedOption = null;
            deadlineRefreshAt = 0;
            clearVerdictAnimation();
        }
        if (scoreValue && Number.isFinite(payload.score)) {
            const roundScore = payload.phase.startsWith('question_') || payload.phase === 'round_results';
            const label = roundScore ? 'Очки за раунд' : 'Общий счёт';
            if (state?.score !== payload.score || scoreLabel.textContent !== label) {
                scoreRevision++;
                scoreLabel.textContent = label;
                scoreValue.textContent = payload.score;
            }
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
    window.addEventListener('pagehide', cancelLaunch);
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) cancelLaunch();
        if (!document.hidden) refresh();
    });
    document.addEventListener('fullscreenchange', () => {
        if (document.fullscreenElement && document.fullscreenElement !== root &&
            root.contains(document.fullscreenElement)) return;
        const isNativeFullscreen = document.fullscreenElement === root;
        // Выход из нативного видеоплеера может закрыть и fullscreen самой презентации.
        if (hadNativeFullscreen && !isNativeFullscreen && !root.classList.contains('is-fact-view')) {
            root.classList.remove('is-presenting');
            render();
        }
        hadNativeFullscreen = isNativeFullscreen;
    });
})();
