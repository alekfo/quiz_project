document.getElementById('catalog-category').addEventListener('change', function () {
    this.form.requestSubmit();
});

// Referrer не содержит #вкладку. Без Navigation API передаём состояние
// коллекции в ссылке, в том числе при открытии значка на карточке.
if (!window.navigation) {
    const filters = new URLSearchParams(location.search);
    document.querySelectorAll('.tab-panel .quiz-card').forEach(card => {
        const preview = card.querySelector('a.quiz-card-link');
        if (!preview) return;
        const original = preview.href;
        const url = new URL(original);
        url.searchParams.set('from_tab', card.closest('.tab-panel').id);
        for (const key of ['mode', 'category', 'page']) {
            if (filters.has(key)) url.searchParams.set(key, filters.get(key));
        }
        card.querySelectorAll('a[href]').forEach(link => {
            if (link.href === original) link.href = url.href;
        });
    });
}
