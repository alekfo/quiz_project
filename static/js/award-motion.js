(() => {
    const $ = id => document.getElementById(id);
    const dialog = $('ceremony');
    const bell = document.querySelector('.header-notifications');
    const badge = dialog.querySelector('.achievement-badge');
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const kinds = ['series_audience', 'author_audience', 'player_completed_series', 'author_popular_series'];
    const tones = ['#ffb583', '#c4e1ff', '#ffd07b', '#c7e9ff', '#ffda84'];
    const titles = ['Аудитория квиза', 'Аудитория автора', 'Завершённые квизы', 'Востребованные квизы'];
    function description(i, n, title) {
        const quiz = title ? 'ваш квиз «' + title + '»' : 'ваш квиз';
        return [
            (n === 1 ? 'Первый игрок прошёл ' : n + ' разных игроков прошли ') + quiz + '!',
            n === 1 ? 'Первый игрок завершил ваш публичный квиз!' : n + ' разных игроков завершили хотя бы один ваш публичный квиз!',
            n === 1 ? 'Вы прошли первый квиз другого автора!' : 'Вы прошли ' + n + ' разных квизов других авторов!',
            n === 1 ? 'Ваш первый квиз прошли пять разных игроков!' : 'Уже ' + n + ' ваших квизов прошли как минимум по пять разных игроков!'
        ][i];
    }
    function animate(el, frames, duration, options = {}) {
        return el.animate(frames, { duration: reduced.matches ? 1 : duration, easing: 'ease-out', ...options });
    }
    function reveal({kind, level: n, position, total, title}, arc = true) {
        const i = kinds.indexOf(kind);
        const rank = (i === 3 ? [1,5,10,25,50] : [1,5,10,50,100]).findLastIndex(v => n >= v);
        dialog.style.setProperty('--tone', tones[rank]);
        $('progress').textContent = total > 1 ? position + ' из ' + total : '';
        $('title').textContent = titles[i];
        $('description').textContent = description(i, n, title);
        $('skip-all').hidden = position === total;
        badge.dataset.kind = kinds[i];
        badge.dataset.level = n;
        badge.querySelector('.achievement-level').textContent = n;
        $('sparks').replaceChildren();
        const rays = dialog.querySelector('.rays');
        rays.hidden = rank < 3;
        if (!dialog.open) dialog.showModal();
        $('skip').focus({preventScroll:true});
        if (!reduced.matches) {
            animate(dialog.querySelector('.veil'), [{opacity:0},{opacity:1}], 340);
            animate($('flight'), arc ? [
                {transform:'translateY(50px) scale(.24)', opacity:0},
                {transform:'translateY(-8px) scale(1.09)', opacity:1, offset:.68},
                {transform:'none'}
            ] : [{transform:'translateY(18px) scale(.88)',opacity:0},{transform:'none',opacity:1}], 750);
            animate(badge, [{transform:'translateY(0)'},{transform:'translateY(-7px)'},{transform:'translateY(0)'}], 2500, {delay:750});
            animate(dialog.querySelector('.halo'), [{opacity:0},{opacity:arc ? .7 : .42},{opacity:.36}], 1400);
            animate(rays, [{transform:'rotate(0)'},{transform:'rotate(34deg)'}], 4000);
            if (rank > 0) animate(badge.querySelector('.achievement-face'), [
                {filter:'brightness(1)'},{filter:'brightness(1.42)'},{filter:'brightness(1)'}
            ], 800, {delay:650});
            if (arc && rank >= 2) {
                for (let k=0; k<rank*8; k++) {
                    const star = document.createElement('i');
                    star.textContent = '✦';
                    const angle = k * 2.4;
                    const r = badge.offsetWidth * (.58 + (k%7)*.05);
                    const move = 'translate(' + Math.cos(angle)*r + 'px,' + Math.sin(angle)*r + 'px)';
                    $('sparks').append(star);
                    animate(star, [{transform:'scale(0)',opacity:0},{opacity:1,offset:.35},
                        {transform:move+' scale(.6)',opacity:0}], 1400+k%6*170, {delay:350+k%5*124,fill:'both'});
                }
            }
        }
    }

    async function fly(all, arc = true) {
        dialog.getAnimations({subtree:true}).forEach(a => a.cancel());
        const start = $('flight').getBoundingClientRect();
        const end = bell.getBoundingClientRect();
        const dx = end.x + end.width/2 - start.x - start.width/2;
        const dy = end.y + end.height/2 - start.y - start.height/2;
        const duration = all ? 350 : 780;
        dialog.querySelectorAll('.veil,.halo,.caption,.actions,#sparks').forEach(el =>
            animate(el, [{opacity:getComputedStyle(el).opacity},{opacity:0}], duration*.75, {fill:'forwards'}));
        const frames = [{transform:'none'}];
        if (arc) frames.push({
            transform:'translate('+dx*.25+'px,'+dy*.69+'px) scale(.56)', offset:.5
        });
        frames.push({transform:'translate('+dx+'px,'+dy+'px) scale(.055)'});
        await animate($('flight'), frames, duration, {fill:'forwards',easing:'cubic-bezier(.42,0,.7,1)'}).finished;
    }

    function close() {
        dialog.close();
        dialog.getAnimations({subtree:true}).forEach(a => a.cancel());
    }

    async function ring(number) {
        const plus = document.createElement('span');
        plus.className = 'arrival';
        plus.textContent = '+' + number;
        plus.setAttribute('aria-hidden','true');
        bell.append(plus);
        if (!reduced.matches) {
            animate(bell.querySelector('svg'), [0,-24,18,-10,5,0].map(a=>({transform:'rotate('+a+'deg)'})), 530);
            animate(bell,[{boxShadow:'0 0 0 0 #9763ff99'},{boxShadow:'0 0 0 18px #9763ff00'}],600);
            animate(plus,[{opacity:1},{transform:'translateY(20px)',opacity:0}],760);
        }
        await new Promise(resolve=>setTimeout(resolve,760));
        plus.remove();
    }
    window.AwardMotion = {reveal, fly, close, ring};
})();
