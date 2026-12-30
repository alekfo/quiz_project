'use strict';

const assert = require('node:assert/strict');
const {run} = require('./browser.cjs');

run('legal', async ({open, step, pass, origin}) => {
    const register = origin + '/users/register/';
    const fits = page => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    const paths = ['privacy-policy', 'public-offer', 'personal-data-consent'];
    for (const width of [1280, 390, 320]) {
        step('registration and documents ' + width);
        const page = await open({width, height: 844, dark: width === 390});
        await page.goto(register);
        assert(await fits(page));
        const first = page.locator('#id_privacy_policy');
        const second = page.locator('#id_personal_data_consent');
        const submit = page.locator('#submit-btn');
        assert(await submit.isDisabled());
        await second.check();
        assert(await submit.isDisabled());
        await first.check();
        assert(await submit.isEnabled());
        await second.uncheck();
        assert(await submit.isDisabled());
        await page.fill('#id_username', 'TestReader');
        for (const path of paths) {
            const url = '/users/' + path + '/';
            const popup = page.waitForEvent('popup');
            await page.locator('.registration-form a[href="' + url + '"]').click();
            const doc = await popup;
            await doc.waitForLoadState('load');
            await doc.waitForSelector('.legal-body h2');
            assert(await fits(doc));
            assert.equal(await doc.locator('.legal-page h1').count(), 1);
            await Promise.all([
                doc.waitForEvent('close', {timeout: 5000}),
                doc.locator('[data-legal-back]').click(),
            ]);
            assert.equal(await page.inputValue('#id_username'), 'TestReader');
            assert(await first.isChecked());
            assert(!await second.isChecked());
        }
        pass();
    }
    step('settings and return');
    const page = await open({width:390, height:844, host:true, dark:true});
    await page.goto(origin + '/users/settings/');
    for (const path of paths) {
        await page.locator('.settings-section a[href="/users/' + path + '/"]').click();
        await page.waitForSelector('.legal-page');
        assert(await fits(page));
        await page.click('[data-legal-back]');
        await page.waitForSelector('#documents-heading');
        await page.waitForLoadState('load');
    }
    pass();
});
