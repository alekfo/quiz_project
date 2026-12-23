// Автономная проверка без сервера, логина, БД и записи артефактов в проект.
const assert = require('node:assert/strict');
const path = require('node:path');
const os = require('node:os');
const {pathToFileURL} = require('node:url');
const root = path.resolve(__dirname, '../../../..');
const base = process.env.QUIZ_BROWSER_HOME || (process.platform === 'win32'
    ? path.join(process.env.LOCALAPPDATA, 'QuizCrowd', 'browser-qa')
    : path.join(os.homedir(), '.local', 'share', 'quizcrowd', 'browser-qa'));
const {chromium} = require(path.join(base, 'node_modules', 'playwright-core'));

async function run() {
    const executablePath = process.env.QUIZ_BROWSER_EXE;
    const browser = await chromium.launch({
        ...(executablePath ? {executablePath} : {channel: 'chrome'}),
        chromiumSandbox: true, headless: true,
    });
    try {
        for (const [width, height] of [[1280, 800], [390, 844]]) {
            const ctx = await browser.newContext({
                viewport: {width, height}, reducedMotion: 'reduce', serviceWorkers: 'block',
            });
            try {
                const errors = [];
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
                const open = file => page.goto(pathToFileURL(path.join(root, 'previews', file)).href);
                await open('awards.html');
                await page.locator('#awards-author-tab').click();
                await page.locator('#awards-author').waitFor({state: 'visible'});
                assert.equal(await page.locator('#awards-player').isVisible(), false);
                await open('guest-preview.html');
                if (width === 390) await page.locator('#theme').check();
                await page.locator('#try').click();
                const submit = page.locator('#submit_button');
                await submit.waitFor({state: 'visible'});
                assert.equal(await submit.isDisabled(), true);
                assert.equal(await page.locator('[name=chosen_option_id]').count(), 4);
                await page.locator('#answer-form .option-card').first().click();
                await submit.click();
                await page.locator('#trial .verdict').waitFor({state: 'visible'});
                assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
                assert.deepEqual(errors, []);
                console.log('OK', width, height, 'awards, guest form, verdict, JS');
                if (process.argv.includes('--simulate-failure')) throw Error('Simulated test failure');
            } finally {
                await ctx.close();
            }
        }
    } finally {
        await browser.close();
        console.log('Browser closed:', !browser.isConnected());
    }
}
run().catch(error => { console.error(error.message); process.exitCode = 1; });
