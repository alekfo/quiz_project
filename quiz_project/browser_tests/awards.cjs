'use strict';

const assert = require('node:assert/strict');
const {run} = require('./browser.cjs');

run('awards', async ({open, step, pass, origin}) => {
    const menu = origin + '/quizzes/menu/';
    const desktop = await open({width:1280, height:800, host:true});
    const phone = await open({width:390, height:844, host:true, dark:true});
    await desktop.emulateMedia({reducedMotion:'no-preference'});
    step('first award hidden until landing');
    await desktop.goto(menu);
    await desktop.waitForSelector('#ceremony[open]');
    assert.equal(await desktop.locator('.notification-count').count(), 0);
    assert.equal(await desktop.textContent('#flight .achievement-level'), '1');
    pass();

    step('second tab cannot claim the active award');
    const pending = phone.waitForResponse(r => r.url().endsWith('/awards/claim/'));
    await phone.goto(menu);
    assert.equal((await (await pending).json()).status, 'busy');
    assert.equal(await phone.isVisible('#ceremony'), false);
    await phone.click('.header-notifications');
    await phone.waitForSelector('.empty-state');
    pass();

    step('automatic flight and counter');
    await desktop.waitForSelector('.arrival');
    assert.equal(await desktop.textContent('.notification-count'), '1');
    await desktop.waitForSelector('#ceremony[open]');
    assert.equal(await desktop.textContent('#flight .achievement-level'), '5');
    await desktop.close();
    pass();

    step('resume interrupted award after lease');
    await phone.goto(menu);
    await phone.waitForSelector('#ceremony[open]', {timeout:22000});
    assert.equal(await phone.textContent('#flight .achievement-level'), '5');
    assert(await phone.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await phone.click('#skip');
    await phone.waitForSelector('.arrival');
    assert.equal(await phone.textContent('.notification-count'), '2');
    pass();

    step('skip remaining and verify inbox');
    await phone.waitForSelector('#ceremony[open]');
    await phone.click('#skip-all');
    await phone.waitForSelector('.arrival');
    assert.equal(await phone.textContent('.notification-count'), '4');
    await phone.reload();
    assert.equal(await phone.locator('#ceremony').count(), 0);
    await phone.click('.header-notifications');
    await phone.waitForSelector('article .achievement-level');
    assert.equal(await phone.locator('article .achievement-level').count(), 4);
    pass();
});
