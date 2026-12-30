(() => {
    const theme = document.getElementById('theme');
    theme.onchange = () => document.getElementById('dark').disabled = !theme.checked;
    theme.onchange();
    document.getElementById('restart').onclick = () => document.querySelector('.logo').click();
})();
