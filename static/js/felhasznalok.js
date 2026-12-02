(function () {
    'use strict';
    const SZEREP_BADGE = {admin: 'text-bg-danger', szulo: 'text-bg-primary', gyerek: 'text-bg-success'};
    let fiokok = [];
    let modal = null;

    const $ = (id) => document.getElementById(id);
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => (
        {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

    function hibak(szoveg) {
        const el = $('fiokHiba');
        el.textContent = szoveg || '';
        el.classList.toggle('d-none', !szoveg);
        if (szoveg) window.scrollTo({top: 0, behavior: 'smooth'});
    }

    function siker(szoveg) {
        const el = $('fiokSiker');
        el.textContent = szoveg || '';
        el.classList.toggle('d-none', !szoveg);
        if (szoveg) setTimeout(() => el.classList.add('d-none'), 4000);
    }

    function modalHiba(szoveg) {
        const el = $('fiokModalHiba');
        el.textContent = szoveg || '';
        el.classList.toggle('d-none', !szoveg);
    }

    function initBetu(nev) {
        return (nev || '?').split(/\s+/).filter(Boolean).slice(0, 2)
            .map((s) => s[0].toUpperCase()).join('');
    }

    function sor(u) {
        const badge = SZEREP_BADGE[u.szerep] || 'text-bg-secondary';
        return '<tr class="' + (u.aktiv ? '' : 'fiok-inaktív') + '">'
            + '<td><span class="fiok-avatar me-2">' + esc(initBetu(u.nev)) + '</span>'
            + '<span class="fw-semibold">' + esc(u.nev) + '</span></td>'
            + '<td class="text-muted">' + esc(u.felhasznalonev) + '</td>'
            + '<td><span class="badge ' + badge + '">' + esc(u.szerep_nev) + '</span></td>'
            + '<td>' + (u.diak_nev ? esc(u.diak_nev) : '<span class="text-muted">–</span>') + '</td>'
            + '<td>' + (u.aktiv
                ? '<span class="badge text-bg-success-subtle text-success-emphasis border border-success-subtle">aktív</span>'
                : '<span class="badge text-bg-secondary">inaktív</span>') + '</td>'
            + '<td class="text-muted small">' + esc(u.utolso_belepes || '–') + '</td>'
            + '<td class="text-end text-nowrap">'
            + '<button class="btn btn-sm btn-outline-dark me-1" data-szerkeszt="' + u.id + '" title="Szerkesztés">'
            + '<i class="fa-solid fa-pen"></i></button>'
            + '<button class="btn btn-sm btn-outline-secondary me-1" data-jelszo="' + u.id + '" title="Jelszó beállítása">'
            + '<i class="fa-solid fa-key"></i></button>'
            + '<button class="btn btn-sm btn-outline-' + (u.aktiv ? 'danger' : 'success') + '" data-aktiv="' + u.id + '"'
            + ' title="' + (u.aktiv ? 'Deaktiválás' : 'Aktiválás') + '">'
            + '<i class="fa-solid fa-' + (u.aktiv ? 'user-slash' : 'user-check') + '"></i></button>'
            + '</td></tr>';
    }

    function render() {
        const szuro = $('fiokSzuro').value;
        const lista = fiokok.filter((u) => !szuro || u.szerep === szuro);
        $('fiokTabla').innerHTML = lista.length
            ? lista.map(sor).join('')
            : '<tr><td colspan="7" class="text-center text-muted py-4">Nincs megjeleníthető fiók.</td></tr>';
    }

    async function betolt() {
        try {
            const res = await fetch('/api/felhasznalok', {credentials: 'same-origin'});
            if (!res.ok) throw new Error('HTTP ' + res.status);
            const data = await res.json();
            fiokok = data.felhasznalok || [];
            hibak('');
            render();
        } catch (e) {
            hibak('A fiókok betöltése nem sikerült: ' + e.message);
        }
    }

    function diakValaszto() {
        const gyerek = $('fiokSzerep').value === 'gyerek';
        $('fiokDiak').disabled = !gyerek;
        if (!gyerek) $('fiokDiak').value = '';
    }

    function nyit(szerkeszt = null) {
        modalHiba('');
        $('fiokId').value = szerkeszt ? szerkeszt.id : '';
        $('fiokModalCim').textContent = szerkeszt ? 'Fiók szerkesztése' : 'Új fiók';
        $('fiokSzerep').value = szerkeszt ? szerkeszt.szerep : 'gyerek';
        $('fiokNev').value = szerkeszt ? szerkeszt.nev : '';
        $('fiokFelhasznalonev').value = szerkeszt ? szerkeszt.felhasznalonev : '';
        $('fiokDiak').value = szerkeszt ? (szerkeszt.diak_nev || '') : '';
        $('fiokAktiv').checked = szerkeszt ? !!szerkeszt.aktiv : true;
        $('fiokJelszo').value = '';
        $('fiokJelszoCim').textContent = szerkeszt ? 'Új jelszó (elhagyható)' : 'Jelszó';
        $('fiokJelszoSugo').textContent = szerkeszt
            ? 'Csak akkor írd be, ha jelszót szeretnél adni. Legalább 8 karakter.'
            : 'Legalább 8 karakter.';
        diakValaszto();
        modal.show();
    }

    function modalisHibaUzenet(e) {
        let uzenet = 'Mentés nem sikerült: ' + e.message;
        if (e && e.body) uzenet = e.body;
        modalHiba(uzenet);
    }

    async function mentes() {
        const id = $('fiokId').value;
        const test = {
            szerep: $('fiokSzerep').value,
            nev: $('fiokNev').value.trim(),
            felhasznalonev: $('fiokFelhasznalonev').value.trim(),
            diak_nev: $('fiokDiak').value,
            aktiv: $('fiokAktiv').checked,
        };
        const jelszo = $('fiokJelszo').value;
        if (!test.nev || !test.felhasznalonev) return modalHiba('A név és a felhasználónév kötelező.');
        if (test.szerep === 'gyerek' && !test.diak_nev) return modalHiba('Diák-fióknál válassz diákot.');
        if (!id && jelszo.length < 8) return modalHiba('Új fióknál a jelszó legalább 8 karakter.');
        if (jelszo) test.jelszo = jelszo;
        try {
            const res = await fetch(id ? ('/api/felhasznalok/' + id) : '/api/felhasznalok', {
                method: id ? 'PUT' : 'POST',
                headers: {'Content-Type': 'application/json'},
                credentials: 'same-origin',
                body: JSON.stringify(test),
            });
            const adat = await res.json().catch(() => ({}));
            if (!res.ok) return modalisHiba(adat.error || ('HTTP ' + res.status));
            modal.hide();
            siker(id ? 'A fiók mentve.' : 'Az új fiók létrehozva.');
            betolt();
        } catch (e) {
            modalisHiba('Hálózati hiba: ' + e.message);
        }
    }

    let jelszoModal = null;
    let jelszoUid = null;

    function jelszoBeallit(uid) {
        const u = fiokok.find((x) => String(x.id) === String(uid));
        jelszoUid = uid;
        $('jelszoResetNev').textContent = u ? u.nev : String(uid);
        $('jelszoResetInput').value = '';
        $('jelszoResetHiba').classList.add('d-none');
        jelszoModal.show();
        setTimeout(() => $('jelszoResetInput').focus(), 300);
    }

    async function jelszoMentes() {
        const uj = $('jelszoResetInput').value;
        if (uj.length < 8) {
            $('jelszoResetHiba').textContent = 'A jelszó legalább 8 karakter legyen.';
            $('jelszoResetHiba').classList.remove('d-none');
            return;
        }
        try {
            const res = await fetch('/api/felhasznalok/' + jelszoUid + '/jelszo', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                credentials: 'same-origin',
                body: JSON.stringify({jelszo: uj}),
            });
            const adat = await res.json().catch(() => ({}));
            if (!res.ok) {
                $('jelszoResetHiba').textContent = adat.error || ('HTTP ' + res.status);
                $('jelszoResetHiba').classList.remove('d-none');
                return;
            }
            jelszoModal.hide();
            siker('A jelszó beállítva; a fiók más eszközön lévő munkamenetei kilépnek.');
        } catch (e) {
            $('jelszoResetHiba').textContent = 'Hálózati hiba: ' + e.message;
            $('jelszoResetHiba').classList.remove('d-none');
        }
    }

    async function aktivValt(uid) {
        const u = fiokok.find((x) => String(x.id) === String(uid));
        if (!u) return;
        try {
            const res = await fetch('/api/felhasznalok/' + uid, {
                method: 'PUT',
                headers: {'Content-Type': 'application/json'},
                credentials: 'same-origin',
                body: JSON.stringify({aktiv: !u.aktiv}),
            });
            const adat = await res.json().catch(() => ({}));
            if (!res.ok) return hibak(adat.error || ('HTTP ' + res.status));
            siker(!u.aktiv ? 'A fiók aktiválva.' : 'A fiók deaktiválva.');
            betolt();
        } catch (e) {
            hibak('Hálózati hiba: ' + e.message);
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        modal = new bootstrap.Modal(document.getElementById('fiokModal'));
        jelszoModal = new bootstrap.Modal(document.getElementById('jelszoResetModal'));
        $('ujFiokBtn').addEventListener('click', () => nyit());
        $('fiokSzuro').addEventListener('change', render);
        $('fiokSzerep').addEventListener('change', diakValaszto);
        $('fiokMentesBtn').addEventListener('click', mentes);
        $('jelszoResetMentes').addEventListener('click', jelszoMentes);
        $('jelszoResetInput').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); jelszoMentes(); }
        });
        $('fiokTabla').addEventListener('click', function (e) {
            const gomb = e.target.closest('button');
            if (!gomb) return;
            if (gomb.dataset.szerkeszt) nyit(fiokok.find((u) => String(u.id) === gomb.dataset.szerkeszt));
            else if (gomb.dataset.jelszo) jelszoBeallit(gomb.dataset.jelszo);
            else if (gomb.dataset.aktiv) aktivValt(gomb.dataset.aktiv);
        });
        betolt();
    });
})();
