'use strict';

const assert = require('node:assert/strict');
const {run, until} = require('./browser.cjs');

const button = (page, name) => page.getByRole('button', {name, exact: true});
const visible = locator => locator.waitFor({state: 'visible'});

async function checkScroll(page, withFact) {
    const result = await page.evaluate(checkFact => {
        const root = document.querySelector('#quickplay');
        const list = root.querySelector('.quickplay-list');
        const fact = root.querySelector('.play-fact p');
        const original = fact?.textContent;
        const copies = Array.from({length: 50}, () => list.firstElementChild.cloneNode(true));
        list.append(...copies);
        if (checkFact) fact.textContent = original.repeat(200);
        const scrolls = node => {
            node.scrollTop = 100;
            const moved = node.scrollTop > 0;
            node.scrollTop = 0;
            return moved;
        };
        const checks = {
            roster: scrolls(list),
            fact: !checkFact || scrolls(fact.parentElement),
            screen: root.scrollHeight <= root.clientHeight + 1,
            controls: root.querySelector('#quickplay-controls').getBoundingClientRect().bottom <= innerHeight,
        };
        copies.forEach(row => row.remove());
        if (checkFact) fact.textContent = original;
        return checks;
    }, withFact);
    for (const [key, ok] of Object.entries(result)) assert(ok, key);
}

function observe(page) {
    const trace = {states: [], connections: 0, refreshes: 0, reads: 0};
    page.on('request', request => {
        if (request.method() === 'GET' && new URL(request.url()).pathname.startsWith('/quickplay/')) {
            trace.reads++;
        }
    });
    page.on('websocket', socket => {
        if (!new URL(socket.url()).pathname.startsWith('/ws/quickplay/')) return;
        const connection = ++trace.connections;
        socket.on('framesent', ({payload}) => {
            if (payload !== 'refresh') return;
            trace.refreshes++;
            // Обновление при переходе от чтения к ответам не сбрасывает интервал 15 с.
            const last = trace.states.at(-1);
            trace.tick = last?.connection === connection && last.phase === 'question_open'
                ? {sent: performance.now(), offset: trace.states.length, connection} : null;
        });
        socket.on('framereceived', ({payload}) => {
            try {
                const frame = JSON.parse(payload);
                if (frame.type === 'state') trace.states.push({connection, ...frame.state});
            } catch { trace.invalid = true; }
        });
    });
    return trace;
}

async function join(open, url, nickname, dark) {
    const page = await open({width: 390, height: 844, dark});
    const trace = observe(page);
    // Сохраняем ссылку на настоящий сокет, чтобы один раз оборвать его без перезагрузки.
    await page.addInitScript(() => {
        window.WebSocket = new Proxy(window.WebSocket, {
            construct(Target, args) {
                const socket = new Target(...args);
                if (new URL(socket.url).pathname.startsWith('/ws/quickplay/')) {
                    window.disconnectGuest = () => socket.close(4000);
                }
                return socket;
            },
        });
    });
    await page.goto(url);
    await page.locator('#quickplay-nickname').fill(nickname);
    await page.locator('.quickplay-icon-options label').first().click();
    await button(page, 'Войти в игру').press('Enter');
    await visible(page.locator('#quickplay[data-screen="player"]'));
    await until(() => trace.states.some(state => state.nickname === nickname));
    assert.equal(await page.locator('#dark-theme-styles').getAttribute('media'), dark ? 'all' : 'not all');
    return {page, trace};
}

run('quickplay', async ({open, step, pass, origin, editorPath, previewPath, correctText}) => {
    step('fact-editor');
    for (const width of [390, 1280]) {
        const editor = await open({width, height: 844, dark: width === 390, host: true});
        await editor.goto(new URL(editorPath, origin).href);
        await editor.waitForFunction(() => document.querySelector('.question-media-preview img')?.naturalWidth === 480);
        await editor.locator('#add-question-btn').click();
        const card = editor.locator('#question-list .question-form').last();
        assert.equal(await card.locator('input[type=file]').count(), 2);
        const upload = card.locator('input[name$="-media_fact"]');
        await upload.setInputFiles({name: 'camera.mov', mimeType: 'video/quicktime', buffer: Buffer.from('selection')});
        assert.equal(await upload.evaluate(input => input.files[0].name), 'camera.mov');
        assert(await editor.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    pass();

    step('host-room');
    const host = await open({width: 1280, height: 800, host: true});
    await host.addInitScript(() => {
        const now = Date.now;
        Date.now = () => now() - 3 * 3600 * 1000;
    });
    const trace = observe(host);
    const preview = new URL(previewPath, origin);
    assert.equal(preview.origin, origin);
    await host.goto(preview.href);
    await button(host, 'Играть с друзьями').click();
    await until(() => trace.states.some(state => state.invite_url));
    const invite = new URL(trace.states.at(-1).invite_url, origin);
    assert.equal(invite.origin, origin);
    pass();

    step('two-guests');
    const one = await join(open, invite.href, 'Вася', true);
    const two = await join(open, invite.href, 'Петя', false);
    await until(() => trace.states.at(-1).players.length === 2);
    pass();

    step('question-open');
    await button(host, 'Начать квиз').click();
    for (const guest of [one, two]) {
        await visible(button(guest.page, 'Готов'));
        assert.equal(await guest.page.getByText('Описание для проверки готовности').count(), 0);
        await button(guest.page, 'Готов').click();
        await visible(button(guest.page, 'Вы готовы'));
    }
    await checkScroll(host, false);
    await button(host, 'Начать раунд').click();
    for (const page of [host, one.page, two.page]) {
        await visible(page.locator('#quickplay[data-phase="question_open"]'));
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    await checkScroll(host, false);
    const remaining = parseInt(await host.locator('.timer-seconds').textContent(), 10);
    assert(remaining > 0 && remaining <= trace.states.at(-1).round.time_limit_seconds);
    const option = one.page.getByText(correctText, {exact: true});
    await option.click();
    pass();

    step('host-refresh');
    await until(() => {
        const tick = trace.tick;
        const state = trace.states.at(-1);
        return tick && tick.connection === trace.connections && performance.now() - tick.sent < 5000 &&
            trace.states.length > tick.offset && state.connection === tick.connection &&
            state.phase === 'question_open' && state.players.every(p => !p.has_answered);
    }, 18000);
    pass();
    step('host-push');
    const {connections, refreshes, reads} = trace;
    const start = trace.states.length;
    const [response] = await Promise.all([
        one.page.waitForResponse(r => r.url().endsWith('/answer/') && r.request().method() === 'POST'),
        button(one.page, 'Ответить').click(),
    ]);
    const row = host.locator('.quickplay-question-roster li').filter({hasText: 'Вася'});
    await visible(row.getByText('Ответил', {exact: true}));
    const pushed = trace.states.slice(start).find(s => s.phase === 'question_open' &&
        s.players.some(p => p.nickname === 'Вася' && p.has_answered));
    assert(pushed && pushed.players.some(p => p.nickname === 'Петя' && p.has_answered === false));
    assert.equal(trace.connections, connections);
    assert.equal(trace.refreshes, refreshes);
    assert.equal(trace.reads, reads);
    pass();

    step('personal-verdict');
    assert(response.ok());
    const verdict = await response.json();
    assert(!('fact' in verdict) && !('media_fact_url' in verdict));
    assert(verdict.is_correct && verdict.points_awarded > 0);
    assert.equal(verdict.score, verdict.points_awarded);
    await visible(one.page.locator('.verdict.is-correct'));
    assert.equal(await one.page.locator('.play-fact').count(), 0);
    assert.equal(await one.page.locator('#quickplay-score').textContent(), String(verdict.score));
    pass();

    step('reconnect');
    const before = one.trace.connections;
    await one.page.evaluate(() => window.disconnectGuest());
    await until(() => one.trace.states.some(s => s.connection > before &&
        s.verdict?.option_id === verdict.option_id && s.verdict.is_correct && s.score === verdict.score));
    await visible(one.page.locator('.verdict.is-correct'));
    assert.equal(await one.page.locator('.play-fact').count(), 0);
    pass();

    step('private-state');
    // Переподключение второго игрока проверяет актуальное состояние с сервера.
    const previous = two.trace.connections;
    await two.page.evaluate(() => window.disconnectGuest());
    await until(() => two.trace.states.some(s => s.connection > previous && s.phase === 'question_open'));
    for (const s of two.trace.states) {
        assert.equal(s.nickname, 'Петя');
        assert.equal(s.score, 0);
        assert(!s.verdict && !s.players && !s.question?.correct_option_id);
    }
    assert.equal(await two.page.locator('.verdict, .play-fact').count(), 0);
    await visible(button(two.page, 'Ответить'));
    const qr = host.locator('#quickplay-recovery summary');
    await qr.click();
    await visible(host.locator('#quickplay-recovery canvas'));
    await qr.click();
    const restored = await open({width: 390, height: 844, dark: true});
    await restored.goto(invite.href);
    await restored.locator('#quickplay-nickname').fill('Вася');
    await button(restored, 'Восстановить участие').click();
    await button(host, 'Подтвердить перенос').click();
    await visible(restored.locator('.verdict.is-correct'));
    assert.equal(await restored.locator('#quickplay-score').textContent(), String(verdict.score));
    await button(host, 'Закрыть вопрос').click();
    await button(host, 'Подтвердить').click();
    pass();
    step('photo-view');
    await host.waitForFunction(() => document.querySelector('.is-fact-view #quickplay-media img')?.naturalWidth === 480);
    assert.equal(await host.locator('.quickplay-correct-answer, .play-fact:visible, #quickplay-stage:visible').count(), 0);
    await visible(restored.locator('.verdict.is-correct'));
    for (const page of [restored, two.page]) assert.equal(await page.locator('.play-fact').count(), 0);
    await host.evaluate(async () => {
        const root = document.querySelector('#quickplay');
        if (!document.fullscreenElement) await root.requestFullscreen();
        const video = document.createElement('video');
        root.querySelector('#quickplay-media').append(video);
        await video.requestFullscreen();
    });
    await host.waitForFunction(() => document.fullscreenElement?.tagName === 'VIDEO');
    await host.evaluate(() => document.exitFullscreen());
    await host.waitForFunction(() => document.fullscreenElement?.id === 'quickplay');
    assert(await host.locator('#quickplay.is-presenting #quickplay-media video').count());
    await button(host, 'В комнату').click();
    await visible(host.getByText('Факт только для ведущего'));
    pass();
    step('verdict-layout');
    for (const [width, height] of [[1280, 720], [1920, 1080], [820, 900]]) {
        await host.setViewportSize({width, height});
        await checkScroll(host, true);
    }
    await host.setViewportSize({width: 1280, height: 800});
    await visible(button(host, 'Далее'));
    await visible(qr);
    assert.equal(await host.locator('.quickplay-correct-answer, #quickplay-media:visible, .quickplay-options').count(), 0);
    pass();

    step('media-playback');
    await button(host, 'Далее').click();
    await visible(host.locator('[data-phase="question_media"] #quickplay-media audio'));
    assert.equal(await host.locator('.quickplay-header:visible, #quickplay-recovery:visible, #quickplay-controls:visible').count(), 0);
    await visible(button(host, 'Закрыть вопрос'));
    await checkScroll(host, false);
    await button(host, 'Закрыть вопрос').click();
    await button(host, 'Подтвердить').click();
    const audio = host.locator('.is-fact-view #quickplay-media audio');
    await visible(audio);
    assert(await audio.evaluate(node => node.paused));
    await visible(button(host, 'В комнату'));
    await audio.evaluate(node => node.play());
    await visible(host.locator('#quickplay-media button.is-ready'));
    await button(host, 'В комнату').click();
    await visible(button(host, 'Далее'));
    await visible(host.locator('.quickplay-question-roster:only-child'));
    pass();

    step('video-skip');
    await button(host, 'Далее').click();
    await visible(button(host, 'Закрыть вопрос'));
    const clip = await host.evaluate(async () => {
        const canvas = document.createElement('canvas');
        const ctx = canvas.getContext('2d');
        const stream = canvas.captureStream(10);
        const recorder = new MediaRecorder(stream, {mimeType: 'video/webm'});
        const data = new Promise(resolve => { recorder.ondataavailable = e => resolve(e.data); });
        recorder.start();
        for (let i = 0; i < 12; i++) {
            ctx.fillRect(i * 10, 0, 10, 10);
            await new Promise(resolve => setTimeout(resolve, 100));
        }
        recorder.stop();
        stream.getTracks().forEach(track => track.stop());
        return Array.from(new Uint8Array(await (await data).arrayBuffer()));
    });
    let requests = 0;
    await host.route('**/fact/', route => {
        requests++;
        return route.fulfill({contentType: 'video/webm', body: Buffer.from(clip)});
    });
    await button(host, 'Закрыть вопрос').click();
    await button(host, 'Подтвердить').click();
    const video = host.locator('.is-fact-view video');
    await visible(video);
    await video.evaluate(async node => {
        await node.play();
        node.pause();
        await node.requestFullscreen();
    });
    await host.evaluate(() => document.exitFullscreen());
    await visible(button(host, 'В комнату'));
    await button(host, 'В комнату').click();
    await visible(host.locator('.is-presenting #quickplay-controls'));
    assert(await host.evaluate(() => document.fullscreenElement?.id === 'quickplay'));
    assert.equal(requests, 1);
    pass();

    step('verdict-reload');
    await host.reload();
    await visible(button(host, 'Далее'));
    assert.equal(await host.locator('#quickplay-media video').count(), 0);
    await button(host, 'Далее').click();
    await visible(restored.locator('[data-phase="round_results"]'));
    await visible(two.page.locator('[data-phase="round_results"]'));
    assert.equal(requests, 1);
    for (const record of [trace, one.trace, two.trace]) assert(!record.invalid);
    pass();
});
