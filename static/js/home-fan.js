(() => {
    const fan = document.querySelector('#quiz-home .launches');
    if (!fan || matchMedia('(prefers-reduced-motion: reduce)').matches) return;

    const center = fan.getBoundingClientRect();
    const cards = [...fan.querySelectorAll('.launch')];
    const bounds = cards.map(card => card.getBoundingClientRect());
    cards.forEach((card, i) => {
        const rect = bounds[i];
        const x = center.left + (center.width - rect.width) / 2 - rect.left;
        const y = center.top + (center.height - rect.height) / 2 - rect.top + 60;
        const side = i % 2 ? 1 : -1;
        const animation = card.animate([
            {
                transform: `translate(${x}px, ${y}px) rotate(${(i - 1.5) * 23}deg) scale(.24)`,
                opacity: 0, easing: 'cubic-bezier(.36,.03,.75,.4)'
            },
            { opacity: 1, offset: .32 },
            { transform: `translateY(7px) rotate(${-side * 2}deg) scale(.98)`, offset: .51, easing: 'ease-out' },
            { transform: `translateY(-19px) rotate(${side * 1.5}deg) scale(1.025)`, offset: .67, easing: 'ease-out' },
            { transform: `translateY(3px) rotate(${-.5 * side}deg) scale(.995)`, offset: .81, easing: 'ease-out' },
            { transform: 'translateY(-4px)', offset: .9, easing: 'ease-out' },
            { transform: 'none' }
        ], { duration: 790, delay: i * 95, fill: 'backwards' });
        card.addEventListener('focus', () => animation.cancel(), { once: true });
    });
})();
