'use strict';

// Общий драйвер. Стенд уже запущен независимым процессом Python.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');

function chromium() {
    const home = process.env.QUIZ_BROWSER_HOME || (process.platform === 'win32'
        ? path.join(process.env.LOCALAPPDATA, 'QuizCrowd', 'browser-qa')
        : path.join(os.homedir(), '.local', 'share', 'quizcrowd', 'browser-qa'));
    return require(path.resolve(home, 'node_modules', 'playwright-core')).chromium;
}

async function control(origin, action, token) {
    const response = await fetch(origin + '/__browser_tests__/' + action + '/', {
        redirect: 'error', signal: AbortSignal.timeout(5000),
        ...(token ? {method: 'POST', headers: {'X-Browser-Test-Token': token}} : {}),
    });
    assert(response.ok);
    return response;
}

async function connect(runId) {
    assert.match(runId, /^[0-9a-f]{32}$/);
    const dir = path.join(os.tmpdir(), 'quizcrowd-e2e-' + runId);
    const file = path.join(dir, 'ready.json');
    for (const [target, isDir] of [[dir, true], [file, false]]) {
        const stat = await fs.lstat(target);
        assert(isDir ? stat.isDirectory() : stat.isFile());
        if (process.platform !== 'win32') {
            assert.equal(stat.uid, process.getuid());
            if (isDir) assert.equal(stat.mode & 0o077, 0);
        }
    }
    const info = JSON.parse(await fs.readFile(file, 'utf8'));
    assert.equal(info.runId, runId);
    assert.match(info.origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}$/);
    assert.equal(new URL(info.origin).origin, info.origin);
    assert(info.stopToken && typeof info.stopToken === 'string');
    const ready = await control(info.origin, 'ready');
    assert.equal((await ready.json()).runId, runId);
    return {...info, dir};
}

async function until(predicate, timeout = 10000) {
    const deadline = Date.now() + timeout;
    while (!predicate()) {
        if (Date.now() >= deadline) throw Error('timeout');
        await delay(50);
    }
}

async function run(scenario, test) {
    const result = {scenario, ok: false, checks: [], errors: [], cleanup: {}};
    let info, browser, stage = 'handshake';
    const contexts = [];
    const step = name => { stage = name; };
    const pass = () => result.checks.push(stage);
    try {
        info = await connect(process.argv[2]);
        step('launch');
        const executablePath = process.env.QUIZ_BROWSER_EXE;
        browser = await chromium().launch({
            ...(executablePath ? {executablePath} : {channel: 'chrome'}),
            headless: true, chromiumSandbox: true,
        });
        result.browser = browser.version();
        const open = async ({width, height, dark = false, host = false}) => {
            const ctx = await browser.newContext({
                viewport: {width, height}, reducedMotion: 'reduce', serviceWorkers: 'block',
            });
            contexts.push(ctx);
            if (host) {
                const {name, value} = info.sessionCookie;
                await ctx.addCookies([{name, value, url: info.origin, httpOnly: true}]);
            }
            if (dark) await ctx.addInitScript(() => localStorage.setItem('quizcrowd.theme', 'dark'));
            await ctx.route('**/*', route => {
                if (new URL(route.request().url()).origin === info.origin) return route.continue();
                result.errors.push('external-http');
                return route.abort();
            });
            const allowedWS = info.origin.replace(/^http:/, 'ws:');
            await ctx.routeWebSocket(url => url.origin !== allowedWS, socket => {
                result.errors.push('external-ws');
                return socket.close();
            });
            const page = await ctx.newPage();
            page.setDefaultTimeout(15000);
            page.on('pageerror', () => result.errors.push('js'));
            page.on('console', message => {
                if (message.type() === 'error') result.errors.push('console');
            });
            page.on('response', response => {
                if (response.status() >= 400) result.errors.push('http-' + response.status());
            });
            return page;
        };
        await test({open, step, pass, origin: info.origin, editorPath: info.editorPath, previewPath: info.previewPath, correctText: info.correctText});
        assert.equal(result.errors.length, 0);
        result.ok = true;
    } catch (error) {
        // Не выводим URL приглашения, cookie, заголовки и стеки Playwright.
        result.failedAt = stage;
        result.reason = error.code === 'MODULE_NOT_FOUND' ? 'missing-playwright' : error.name;
    } finally {
        const closed = await Promise.allSettled(contexts.map(ctx => ctx.close()));
        result.cleanup.contexts = closed.every(item => item.status === 'fulfilled');
        if (browser) {
            await browser.close().catch(() => result.errors.push('close'));
            result.cleanup.browser = !browser.isConnected();
        }
        if (info) {
            try {
                await control(info.origin, 'stop', info.stopToken);
                for (let i = 0; i < 100; i++) {
                    try { await fs.lstat(info.dir); }
                    catch (error) {
                        if (error.code === 'ENOENT') result.cleanup.server = true;
                        break;
                    }
                    await delay(100);
                }
            } catch { result.errors.push('stop'); }
            result.cleanup.server ??= false;
        }
        result.ok &&= Object.values(result.cleanup).every(Boolean) && !result.errors.length;
        console.log(JSON.stringify(result));
        if (!result.ok) process.exitCode = 1;
    }
}

module.exports = {run, until};
