// Run directly with Node.js. The two lessons must work without HTTP or WebSockets.
const assert = require('node:assert/strict');
const path = require('node:path');
const os = require('node:os');
const {pathToFileURL} = require('node:url');
const root = path.resolve(__dirname, '../../..');
const preview = process.argv.includes('--preview');
const base = process.env.QUIZ_BROWSER_HOME || (process.platform === 'win32'
    ? path.join(process.env.LOCALAPPDATA, 'QuizCrowd', 'browser-qa')
    : path.join(os.homedir(), '.local', 'share', 'quizcrowd', 'browser-qa'));
const {chromium} = require(path.join(base, 'node_modules', 'playwright-core'));

async function checkLesson(browser, file, width, height) {
    const ctx = await browser.newContext({
        viewport: {width, height}, reducedMotion: 'reduce', serviceWorkers: 'block',
    });
    const errors = [];
    try {
        await ctx.route(/^https?:/, route => {
            errors.push('unexpected network request');
            return route.abort();
        });
        await ctx.routeWebSocket(/.*/, ws => {
            errors.push('unexpected WebSocket');
            return ws.close();
        });
        const page = await ctx.newPage();
        page.setDefaultTimeout(6000);
        page.on('pageerror', e => errors.push(e.message));
        page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
        await page.goto(pathToFileURL(path.join(root, preview ? 'previews' : 'learning', file)).href);
        const checkWidth = async () => assert.ok(
            await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
            'horizontal overflow',
        );
        const step = () => page.locator('.source button.active').allTextContents();
        const theme = () => page.evaluate(() => [document.documentElement, document.body].map(el =>
            [el.className, el.dataset.theme, getComputedStyle(el).color, getComputedStyle(el).backgroundColor]));
        await checkWidth();
        const first = await step();
        assert.ok(first.length, 'no active line');
        await page.locator('button#next').press('Enter');
        const second = await step();
        assert.ok(second.length, 'no active line after Next');
        assert.notDeepEqual(second, first, 'Next did not advance');
        await checkWidth();
        await page.locator('#prev').click();
        assert.deepEqual(await step(), first, 'Previous did not restore the first step');
        const original = await theme();
        await page.locator('#theme').click();
        assert.notDeepEqual(await theme(), original, 'theme did not change');
        const chapters = await page.locator('#chapter option').count();
        assert.ok(chapters > 1, 'expected multiple chapters');
        const lines = page.locator('.source button');
        for (let index = 0; index < chapters; index++) {
            await page.locator('#chapter').selectOption({index});
            assert.equal(await page.locator('#chapter').evaluate(el => el.selectedIndex), index);
            const count = await lines.count();
            assert.ok(count, 'missing source lines in chapter ' + (index + 1));
            for (let n = 0; n < count; n++) {
                await lines.nth(n).click();
                assert.equal(await page.locator('.source button.active').count(), 1);
                assert.equal(await lines.nth(n).getAttribute('aria-current'), 'step');
                const note = await page.locator('#watch, #note').first().innerText();
                assert.ok(note.trim(), 'missing explanation in chapter ' + (index + 1) + ', line ' + (n + 1));
            }
            await checkWidth();
            if (preview) {
                const lab = () => page.locator('body').evaluate(el => el.classList.contains('lab'));
                const initial = await lab();
                await page.locator('#stylePick').click();
                assert.notEqual(await lab(), initial, 'layout did not switch');
                await checkWidth();
                await page.locator('#stylePick').click();
                assert.equal(await lab(), initial, 'layout did not reset');
            }
        }
        const examples = await page.locator('#example option').count();
        assert.ok(examples > 0, 'no exercises');
        for (let index = 0; index < examples; index++) {
            await page.locator('#example').selectOption({index});
            const result = page.locator('#result');
            const before = await result.innerText();
            await page.locator('#check').click();
            const after = await result.innerText();
            assert.ok(after.trim() && after !== before, 'no feedback for exercise ' + (index + 1));
            await checkWidth();
        }
        assert.deepEqual(errors, []);
        console.log('OK', file, width, height, chapters, 'chapters,', examples, 'exercises, keyboard, theme, JS');
        if (process.argv.includes('--simulate-failure')) throw Error('Simulated test failure');
    } finally {
        await ctx.close();
    }
}

async function run() {
    const executablePath = process.env.QUIZ_BROWSER_EXE;
    const browser = await chromium.launch({
        ...(executablePath ? {executablePath} : {channel: 'chrome'}),
        chromiumSandbox: true, headless: true,
    });
    try {
        for (const file of ['hooks_learning.html', 'approvals_learning.html']) {
            for (const [width, height] of [[1280, 800], [390, 844]]) {
                await checkLesson(browser, file, width, height);
            }
        }
    } finally {
        await browser.close();
        console.log('Browser closed:', !browser.isConnected());
    }
}

run().catch(error => { console.error(error.message); process.exitCode = 1; });
