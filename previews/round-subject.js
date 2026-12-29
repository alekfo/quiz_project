const $ = id => document.getElementById(id);
let mode = 'light';
let controller;
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
function play() {
    controller?.abort();
    controller = new AbortController();
    const {signal} = controller;
    const mount = $('screen');
    mount.replaceChildren();
    const subject = $('subject').value.trim().replace(/\s+/g,' ');
    const intro = 1800;
    const duration = subject ? 3600 + subject.length*20 : 0;
    const start = 600 + intro;
    const count = start + duration;
    const full = $('full').checked;
    $('timing').textContent = 'Тема ' + (duration/1000).toFixed(1) + ' с · Всего ' +
        ((count + (full ? 3190 : 0))/1000).toFixed(1) + ' с';
    $('note').textContent = reduced.matches ? 'Включено уменьшение движения. Показан статичный кадр.' :
        !subject ? 'Без темы остаются номер раунда и отсчёт.' : {
            light:'Два луча сходятся на названии. После появления тема остаётся неподвижной.',
            words:'Слова поднимаются по очереди. Золотая линия подчёркивает собранную фразу.',
            orbit:'Световые кольца раскрываются вокруг темы и уступают место отсчёту.',
        }[mode];
    if (mode === 'light' && !reduced.matches) {
        QuizMotion.play('count',{round:2,subject,mount,signal});
        if (!full) {
            const stop = setTimeout(()=>controller.abort(), count);
            signal.addEventListener('abort',()=>clearTimeout(stop),{once:true});
        }
        return;
    }
    const scene = document.createElement('div');
    scene.className = 'game-motion scene';
    mount.append(scene);
    function part(name,text='') {
        const el = document.createElement('span');
        el.className = name;
        el.textContent = text;
        scene.append(el);
        return el;
    }
    if (reduced.matches) {
        part('heading long', subject || 'РАУНД 2');
        return;
    }
    const animate = (el,frames,delay,ms,easing='ease-in-out') =>
        el.animate(frames,{delay,duration:ms,easing,fill:'both'});
    const total = count + (full ? 3190 : 0);
    for (const name of ['door','door right']) {
        animate(part(name),{transform:['translateX(-101%)','none','none','translateX(-101%)'],
            offset:[0,600/total,(total-250)/total,1]},0,total,'linear');
    }
    animate(part('badge','РАУНД 2'),{opacity:[0,1,1,0],offset:[0,.18,.82,1],
        transform:['scale(.86)','none','none','scale(1.09)']},600,intro,'linear');
    if (subject || full) animate(part('veil'),{opacity:[0,1,1,0],offset:[0,400/(total-start+300),1-250/(total-start+300),1]},
        start-300,total-start+300,'linear');
    if (subject) {
        const group = part('heading' + (subject.length>32 ? ' long' : ''),subject);
        const behind = name => {
            const node=part(name);
            scene.insertBefore(node,group);
            return node;
        };
        if (mode==='words') {
            group.replaceChildren();
            const words=subject.split(' ');
            words.forEach((word,i)=>{
                const item=document.createElement('i');
                item.textContent=word;
                if(i) group.append(' ');
                group.append(item);
                animate(item,{opacity:[0,1],transform:['translateY(.7em) rotate(4deg)','none']},
                    start+i*Math.min(170,1050/words.length),520,'cubic-bezier(.2,.8,.25,1)');
            });
            const line=behind('line');
            line.style.top='calc(50% + '+(group.offsetHeight/2+14)+'px)';
            animate(line,{transform:['scaleX(0)','none','none','scaleX(0)'],offset:[0,.28,.84,1]},start+600,duration-600);
        } else {
            for (const sign of [-1,1]) {
                animate(behind('ring'),{opacity:[0,.9,.45,0],offset:[0,.23,.8,1],
                    transform:[.1,.95,1,1.3].map((scale,i)=> 'rotate('+sign*[55,14,7,0][i]+'deg) scale('+scale+')')},start,duration);
            }
        }
        if (mode!=='words') {
            for(let i=0;i<32;i++) {
                const angle=i*2.4;
                const x=Math.cos(angle)*(30+i%15), y=Math.sin(angle)*(30+i%15);
                animate(behind('spark'),{opacity:[0,1,0],transform:['scale(.3)','translate('+x+'cqw,'+y+'cqh)']},
                    start+250+i%7*66,1150+i%5*170,'ease-out');
            }
        }
        animate(group,{opacity:[0,1,1,0],offset:[0,.21,.9,1],
            transform:[mode==='words'?'none':'scale(.68)','none','none','scale(1.08)'],
            filter:['blur(8px)','blur(0)','blur(0)','blur(5px)']},start,duration,'linear');
    }
    if(full) for(let i=0;i<3;i++) {
        animate(part('digit',3-i),{transform:['scale(.6)','scale(1)','scale(1.16)','scale(1.4)'],
            opacity:[0,1,1,0],offset:[0,.18,.72,1]},count+980*i,960);
    }
    const end=setTimeout(()=>scene.remove(),total+30);
    signal.addEventListener('abort',()=>{ clearTimeout(end); scene.remove(); },{once:true});
}
document.querySelectorAll('[data-mode]').forEach(button=>button.onclick=()=>{
    mode=button.dataset.mode;
    document.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
    play();
});
document.querySelectorAll('.samples button').forEach(button=>button.onclick=()=>{
    $('subject').value=button.textContent;
    play();
});
$('theme').onchange=e=>$('dark').disabled=!e.target.checked;
$('full').onchange=play;
$('replay').onclick=play;
$('again').onclick=play;
document.querySelector('form').onsubmit=e=>{e.preventDefault();play()};
function expand(value) {
    $('stage').classList.toggle('expanded',value);
    $('close').hidden=!value;
    document.querySelectorAll('.lab > :not(#stage)').forEach(el=>el.inert=value);
    $(value?'close':'expand').focus({preventScroll:true});
    play();
}
$('expand').onclick=()=>expand(true);
$('close').onclick=()=>expand(false);
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('close').hidden) expand(false)});
reduced.addEventListener('change',play);
play();
