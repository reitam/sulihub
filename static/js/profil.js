// Profilválasztó (Kaneo #169): „Ki vagy?” – kliensoldali, eszközönként tárolt
// kezdőnézet. Nem belépés és nem jogosultsági határ: a profil csak a szűrők
// alapértékét állítja, a testvérek adatai továbbra is elérhetők.
(function () {
    'use strict';

    const STORAGE_KEY = 'sulihubProfil';
    const STORAGE_VER = 1;
    const SELECTS = [
        '#filterDiak', '#hianyzasFilterDiak', '#orarendFilterDiak',
        '#naptarFilterDiak', '#uzenetFilterDiak', '#rewardFilterDiak', '#riportDiak',
        '#osszesitoDiak'
    ];
    // A gyermek-választó chipek sorai (Áttekintés, Ma, Események) — gyerek-profilnál
    // csak a saját chip marad látható (#169).
    const CHIP_ROWS = ['#dashboardDiakChips', '#maDiakChips', '#filterDiakChips'];

    let memoria = null;
    let aktiv = '';

    function esc(value) {
        return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) {
            return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
        });
    }

    function nevek() {
        return $('#profilKartyak .profil-kartya').map(function () {
            return $(this).attr('data-diak') || '';
        }).get().filter(function (nev) { return nev !== ''; });
    }

    function ervenyes(nev) {
        return nev === '' || nevek().indexOf(nev) !== -1;
    }

    function olvas() {
        try {
            const raw = window.localStorage.getItem(STORAGE_KEY);
            if (!raw) return memoria;
            const obj = JSON.parse(raw);
            if (!obj || obj.v !== STORAGE_VER || typeof obj.diak !== 'string') {
                return memoria;
            }
            return obj.diak;
        } catch (e) {
            return memoria;
        }
    }

    function ment(nev) {
        memoria = nev || '';
        try {
            window.localStorage.setItem(STORAGE_KEY, JSON.stringify({
                v: STORAGE_VER, diak: memoria
            }));
        } catch (e) { /* privát mód / tiltott localStorage: memóriabeli érték marad */ }
    }

    function torol() {
        memoria = null;
        try { window.localStorage.removeItem(STORAGE_KEY); } catch (e) { /* nem kritikus */ }
    }

    function avatarHtml(nev) {
        const c = avatarColor(nev);
        return '<span class="avatar" style="background:' + c[0] + ';color:' + c[1] +
               '" aria-hidden="true">' + esc(avatarInitials(nev)) + '</span>';
    }

    function setSelects(nev) {
        SELECTS.forEach(function (sel) {
            const $s = $(sel);
            if (!$s.length) return;
            if (nev === '') {
                if ($s.find('option[value=""]').length) $s.val('');
                return;
            }
            const van = $s.find('option').filter(function () {
                return this.value === nev;
            }).length > 0;
            if (van) $s.val(nev);
        });
    }

    function setChips(nev) {
        $('.chip-diak').removeClass('active').filter(function () {
            return ($(this).attr('data-diak') || '') === nev;
        }).addClass('active');
    }

    // Gyerek-profilnál a gyermek-választó zárolva van (#169): a legördülők
    // letiltva, a chip-sorokban csak a saját gyermek chipje marad látható.
    // Szülői nézetben minden a régi: a választókkal szabadon lehet operálni.
    function setLock(nev) {
        const zar = nev !== '';
        SELECTS.forEach(function (sel) {
            const $s = $(sel);
            if (!$s.length) return;
            $s.prop('disabled', zar);
            if (zar) {
                $s.attr('title', 'A profilhoz rögzítve – váltás a fejléc avatarjával');
            } else {
                $s.removeAttr('title');
            }
        });
        CHIP_ROWS.forEach(function (row) {
            const $row = $(row);
            if (!$row.length) return;
            $row.find('.chip-diak').each(function () {
                const sajat = ($(this).attr('data-diak') || '') === nev;
                $(this).toggleClass('d-none', zar && !sajat);
            });
        });
    }

    function updateHeader() {
        const $av = $('#profilAvatar');
        if ($av.length) {
            $av.html(aktiv ? avatarHtml(aktiv) : '<i class="fa-solid fa-users"></i>');
        }
        // A fejléc-gombon a kiválasztott profil neve is látszik (#169), hogy
        // egyértelmű legyen, hol lehet váltani; mobilon a CSS elrejti.
        const nevEl = document.getElementById('profilNev');
        if (nevEl) {
            nevEl.textContent = aktiv || 'Szülői nézet';
        }
        const btn = document.getElementById('profilKapcsoloBtn');
        if (btn) {
            const szoveg = aktiv ? ('Profil: ' + aktiv + ' – váltás')
                                 : 'Szülői nézet – váltás';
            btn.setAttribute('title', szoveg);
            btn.setAttribute('aria-label', szoveg);
        }
        $('#profilMenu .profil-menu-item').each(function () {
            const nev = $(this).attr('data-diak') || '';
            $(this).find('.profil-pipa').toggleClass('d-none', nev !== aktiv);
        });
    }

    function setUjUzenet(nev) {
        // Profil-módban a gyerek profil csak adatnézet: a szülői küldéshez
        // váltson Szülői nézetre. Fiók-módban ezt a szerver/template kezeli.
        const btn = document.getElementById('btnUjUzenet');
        if (btn) btn.classList.toggle('d-none', !!nev);
    }

    function apply(nev, ertesit) {
        aktiv = nev || '';
        document.body.dataset.profil = aktiv;
        setUjUzenet(aktiv);
        setSelects(aktiv);
        setChips(aktiv);
        setLock(aktiv);
        updateHeader();
        if (ertesit) {
            document.dispatchEvent(new CustomEvent('sulihub:profilvaltas', {
                detail: {diak: aktiv}
            }));
        }
    }

    function removeDiakParam() {
        try {
            const url = new URL(window.location.href);
            if (url.searchParams.has('diak')) {
                url.searchParams.delete('diak');
                history.replaceState(null, '', url.pathname + url.search + url.hash);
            }
        } catch (e) { /* régi böngésző / fájl:// – nem kritikus */ }
    }

    function valaszt(nev) {
        if (!ervenyes(nev)) nev = '';
        ment(nev);
        removeDiakParam();
        apply(nev, true);
        hideModal();
    }

    function showModal() {
        const el = document.getElementById('profilModal');
        if (el) bootstrap.Modal.getOrCreateInstance(el).show();
    }

    function hideModal() {
        const el = document.getElementById('profilModal');
        if (el && el.classList.contains('show')) {
            bootstrap.Modal.getOrCreateInstance(el).hide();
        }
    }

    function initKartyak() {
        $('#profilKartyak .profil-kartya').each(function () {
            const nev = $(this).attr('data-diak') || '';
            const c = avatarColor(nev);
            $(this).find('.profil-kartya-avatar')
                .text(avatarInitials(nev))
                .css({background: c[0], color: c[1]});
            $(this).attr('title', nev);
        });
    }

    function buildMenu() {
        const $menu = $('#profilMenu').empty();
        const lista = nevek();
        if (lista.length > 8) {
            $menu.append(
                '<li><div class="profil-menu-szuro">' +
                '<input type="search" id="profilMenuSzuro" class="form-control form-control-sm" ' +
                'placeholder="Keresés név szerint…" autocomplete="off" ' +
                'aria-label="Profil keresése név szerint"></div></li>');
        }
        $menu.append('<li><h6 class="dropdown-header">Ki használja?</h6></li>');
        lista.forEach(function (nev) {
            $menu.append(
                '<li><button type="button" class="dropdown-item profil-menu-item" ' +
                'data-diak="' + esc(nev) + '">' + avatarHtml(nev) +
                '<span class="text-truncate">' + esc(nev) + '</span>' +
                '<i class="fa-solid fa-check profil-pipa ms-auto d-none" aria-hidden="true"></i>' +
                '</button></li>');
        });
        $menu.append('<li><hr class="dropdown-divider"></li>');
        $menu.append(
            '<li><button type="button" class="dropdown-item profil-menu-item" data-diak="">' +
            '<i class="fa-solid fa-users text-primary" aria-hidden="true"></i>' +
            '<span class="text-truncate">Szülői nézet (minden gyermek)</span>' +
            '<i class="fa-solid fa-check profil-pipa ms-auto d-none" aria-hidden="true"></i>' +
            '</button></li>');
        $menu.append(
            '<li><button type="button" class="dropdown-item" id="profilValasztas">' +
            '<i class="fa-solid fa-sliders text-secondary" aria-hidden="true"></i> ' +
            'Profil kiválasztása…</button></li>');
    }

    $(function () {
        // A profil-UI csak ≥2 aktív diáknál létezik; 0–1 diáknál a mai felület marad.
        if (!document.getElementById('profilModal')) {
            document.body.dataset.profil = '';
            return;
        }
        const lista = nevek();
        if (lista.length < 2) {
            document.body.dataset.profil = '';
            return;
        }

        initKartyak();
        buildMenu();

        // A ?diak= ideiglenes nézet: nem írja a tárolót, csak erre a betöltésre szól.
        // Gyerek-profilnál viszont NEM nyithat más gyerekre (#169): ilyenkor a
        // tárolt profil érvényesül, a paramétert eldobjuk.
        let linkNev = '';
        try {
            linkNev = new URLSearchParams(window.location.search).get('diak') || '';
        } catch (e) { /* nem kritikus */ }
        const tarolt = olvas();
        if (linkNev && lista.indexOf(linkNev) !== -1) {
            if (tarolt === null || tarolt === '' || tarolt === linkNev) {
                apply(linkNev, false);
                return;
            }
            removeDiakParam();
        }

        if (tarolt !== null) {
            if (tarolt === '' || lista.indexOf(tarolt) !== -1) {
                apply(tarolt, false);
                return;
            }
            torol();   // átnevezett/inaktív/törölt gyerek: újraválasztás
        }

        apply('', false);
        showModal();
    });

    // ── Eseménykezelők ─────────────────────────────────────────────────────
    $('#profilMenu').on('click', '.profil-menu-item', function (e) {
        e.preventDefault();
        valaszt($(this).attr('data-diak') || '');
    });

    $('#profilMenu').on('click', '#profilValasztas', function (e) {
        e.preventDefault();
        showModal();
    });

    $('#profilMenu').on('input', '#profilMenuSzuro', function () {
        const q = this.value.toLocaleLowerCase();
        $('#profilMenu .profil-menu-item[data-diak]:not([data-diak=""])').each(function () {
            const nev = ($(this).attr('data-diak') || '').toLocaleLowerCase();
            $(this).toggleClass('d-none', q !== '' && nev.indexOf(q) === -1);
        });
    });

    $('#profilKartyak').on('click', '.profil-kartya', function () {
        valaszt($(this).attr('data-diak') || '');
    });

    $('#profilSzuloi').on('click', function () {
        valaszt('');
    });

    $('#profilSzuro').on('input', function () {
        const q = this.value.toLocaleLowerCase();
        $('#profilKartyak .profil-kartya').each(function () {
            const nev = ($(this).attr('data-diak') || '').toLocaleLowerCase();
            $(this).toggleClass('d-none', q !== '' && nev.indexOf(q) === -1);
        });
    });
})();
