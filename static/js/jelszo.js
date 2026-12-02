// Jelszó-mezők megjelenítése/elrejtése (Kaneo #171) — minden `[data-jelszo-mezo]`
// csoportban működik: a benne lévő input type-ját váltja (password <-> text),
// és a gomb ikonját/címkéjét frissíti.
(function () {
    'use strict';

    function init() {
        document.querySelectorAll('[data-jelszo-mezo]').forEach(function (wrapper) {
            if (wrapper.dataset.jelszoKesz === '1') return;
            wrapper.dataset.jelszoKesz = '1';
            const input = wrapper.querySelector('input');
            const btn = wrapper.querySelector('[data-jelszo-gomb]');
            if (!input || !btn) return;
            btn.addEventListener('click', function (event) {
                event.preventDefault();
                const lathato = input.type === 'text';
                input.type = lathato ? 'password' : 'text';
                const ujCimke = lathato ? 'Jelszó megjelenítése' : 'Jelszó elrejtése';
                btn.setAttribute('title', ujCimke);
                btn.setAttribute('aria-label', ujCimke);
                btn.setAttribute('aria-pressed', lathato ? 'false' : 'true');
                const ikon = btn.querySelector('i');
                if (ikon) ikon.className = lathato ? 'fa-solid fa-eye' : 'fa-solid fa-eye-slash';
                // A fókusz maradjon a mezőn, hogy gépelés közben is váltható legyen.
                input.focus();
            });
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
