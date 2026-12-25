'use strict';
const $ = id => document.getElementById(id);
const roles = {P: 'Portieri', D: 'Difensori', C: 'Centrocampisti', A: 'Attaccanti'};
const order = {P: 0, D: 1, C: 2, A: 3};
const fmt = new Intl.NumberFormat('it-IT', {maximumFractionDigits: 2});
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const isNum = value => typeof value === 'number' && Number.isFinite(value);
const num = value => isNum(value) ? fmt.format(value) : '—';
const signed = value => isNum(value) ? (value > 0 ? '+' : value < 0 ? '−' : '±') + fmt.format(Math.abs(value)) : '—';
const normalize = value => String(value ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLocaleLowerCase('it');
const nameKey = value => normalize(value).replace(/[^a-z0-9]/g, '');
const teamName = value => String(value ?? '').trim();
const views = ['players', 'teams', 'cup', 'market', 'rules'];
// Ordine sempre per ruolo P → D → C → A; dentro ogni ruolo vale il criterio scelto.
const byName = (a, b) => a.nome.localeCompare(b.nome, 'it');
const desc = field => (a, b) => (b[field] ?? -Infinity) - (a[field] ?? -Infinity);
const sorts = {
    quot: (a, b) => b.quot - a.quot || byName(a, b),
    diff: (a, b) => desc('diff')(a, b) || b.quot - a.quot || byName(a, b),
    fvm: (a, b) => desc('fvm')(a, b) || b.quot - a.quot || byName(a, b),
    fm: (a, b) => desc('fm')(a, b) || b.quot - a.quot || byName(a, b),
    name: byName,
};
const sortPlayers = criterion => (a, b) => order[a.ruolo] - order[b.ruolo] || (sorts[criterion] || sorts.quot)(a, b);
const state = {data: null, previous: null, days: [], version: '', versions: {}, rendered: new Map(), cache: new Map(),
    view: 'players', role: '', ownership: '', sort: 'quot', request: 0, controller: null, target: null};

function roleBadge(role) { return `<span class="role role-${esc(role)}" title="${esc(roles[role] || role)}">${esc(role)}</span>`; }
function trend(value, unit = '', showFlat = true) {
    if (!isNum(value) || value === 0) return isNum(value) && showFlat ? `<span class="trend flat" title="Invariato">=</span>` : '';
    const up = value > 0;
    return `<span class="trend ${up ? 'up' : 'down'}" title="${up ? 'In crescita' : 'In calo'}">${up ? '▲' : '▼'}${fmt.format(Math.abs(value))}${unit}</span>`;
}
function feedback(message, error = false) {
    $('feedback').textContent = message || '';
    $('feedback').classList.toggle('error', error);
    $('retry').hidden = !error;
}
async function json(url, signal, cache = 'no-cache') {
    const response = await fetch(url, {signal, cache});
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
}
function validate(data, day) {
    if (data.giornata !== day || !Array.isArray(data.giocatori) || !Array.isArray(data.standings) || !Array.isArray(data.cambi) || !data.rose) throw new Error('Formato dati non valido');
    if (data.cambi.some(t => !isNum(t.cambi) || !isNum(t.crediti))) throw new Error('Cambi o crediti non validi');
    if (data.giocatori.some(p => typeof p.nome !== 'string' || !Array.isArray(p.owners) || !(p.ruolo in roles))) throw new Error('Elenco giocatori non valido');
}

/* --- Caricamento ------------------------------------------------------- */
async function fetchDay(day, signal) {
    let data = state.cache.get(day);
    if (data) return data;
    const version = state.versions[day] || state.version;
    data = await json(`giornata_${day}/data_${day}.json?v=${encodeURIComponent(version)}`, signal, 'force-cache');
    validate(data, day);
    prepare(data);
    state.cache.set(day, data);
    if (state.cache.size > 4) state.cache.delete(state.cache.keys().next().value);
    return data;
}
function prepare(data) {
    // Le giornate più vecchie hanno nomi squadra con spazi finali e statistiche a 0 al posto di null.
    const legacy = !data.giocatori.some(p => 'id' in p);
    for (const row of [...data.standings, ...data.cambi, ...(data.giornataScores || [])]) row.team = teamName(row.team);
    data.rose = Object.fromEntries(Object.entries(data.rose).map(([team, roster]) => [teamName(team), roster]));
    data.giocatori.forEach(p => {
        p.owners = p.owners.map(teamName);
        if (legacy && p.owners.length) p.fm = p.mv = p.pg = null;
        if (legacy && !p.qti) p.qti = p.diff = null;
        p.key = nameKey(p.nome);
        p.search = normalize([p.nome, p.sq, ...p.owners].join(' '));
    });
}
function previousDay(day) {
    const index = state.days.indexOf(day);
    return index > 0 ? state.days[index - 1] : null;
}
async function load(day) {
    state.target = day;
    $('current-day').textContent = day;
    document.querySelectorAll('[data-day]').forEach(button => button.setAttribute('aria-pressed', String(Number(button.dataset.day) === day)));
    const request = ++state.request;
    state.controller?.abort();
    const controller = new AbortController();
    state.controller = controller;
    $('content').setAttribute('aria-busy', 'true');
    $('content').hidden = true;
    feedback(`Caricamento giornata ${day}…`);
    $('skeleton').hidden = false;
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
        const data = await fetchDay(day, controller.signal);
        const before = previousDay(day);
        // La giornata precedente serve solo per i confronti: se manca, il sito funziona lo stesso.
        const previous = before ? await fetchDay(before, controller.signal).catch(() => null) : null;
        if (request !== state.request) return;
        state.data = data;
        state.previous = previous;
        state.rendered.clear();
        $('edition').textContent = 'Archivio';
        $('edition').hidden = day === state.days.at(-1);
        render();
        feedback();
        $('content').hidden = false;
        syncUrl();
    } catch (error) {
        if (request !== state.request) return;
        feedback(`Giornata ${day} non caricata. Controlla la connessione e riprova.`, true);
        console.error(error);
    } finally {
        clearTimeout(timeout);
        if (request === state.request) {
            $('content').setAttribute('aria-busy', 'false');
            $('skeleton').hidden = true;
        }
    }
}

/* --- Confronti con la giornata precedente -------------------------------- */
function movements(team) {
    const before = state.previous?.rose[team];
    if (!before) return null;
    const now = state.data.rose[team] || [];
    const oldKeys = new Set(before.map(p => nameKey(p.nome)));
    const newKeys = new Set(now.map(p => nameKey(p.nome)));
    return {in: now.filter(p => !oldKeys.has(nameKey(p.nome))), out: before.filter(p => !newKeys.has(nameKey(p.nome)))};
}
function standingsInfo() {
    const data = state.data;
    const info = new Map(data.standings.map(t => [t.team, {pos: t.pos, pts: t.pts, move: null, day: null}]));
    const scores = data.giornataScores?.length ? new Map(data.giornataScores.map(t => [t.team, t.pts])) : null;
    let previousPos = null;
    if (state.previous) previousPos = new Map(state.previous.standings.map(t => [t.team, t.pos]));
    else if (data.history) {
        const ranked = Object.entries(data.history).filter(([, h]) => h.length > 1).sort((a, b) => b[1].at(-2) - a[1].at(-2));
        if (ranked.length === info.size) previousPos = new Map(ranked.map(([team], i) => [team, i + 1]));
    }
    const previousPts = state.previous ? new Map(state.previous.standings.map(t => [t.team, t.pts])) : null;
    for (const [team, row] of info) {
        if (previousPos?.has(team)) row.move = previousPos.get(team) - row.pos;
        row.day = scores?.get(team) ?? (data.history?.[team]?.length > 1 ? data.history[team].at(-1) - data.history[team].at(-2) : null)
            ?? (previousPts?.has(team) ? row.pts - previousPts.get(team) : null);
    }
    return info;
}

/* --- Giocatori ------------------------------------------------------------ */
function playerCard(p) {
    const owners = p.owners;
    const ownership = owners.length
        ? `${esc(owners[0])}${owners.length > 1 ? ` <span class="owner-more">+${owners.length - 1}</span>` : ''}`
        : '<span class="free">Libero</span>';
    return `<details class="player" data-player="${p.index}">
        <summary>
            ${roleBadge(p.ruolo)}
            <span class="who"><strong>${esc(p.nome)}</strong><small><span class="club">${esc(p.sq || '—')}</span> · ${ownership}</small></span>
            <span class="value">${num(p.quot)}${trend(p.diff, '', false)}</span>
        </summary>
    </details>`;
}
function playerDetails(p) {
    const metrics = [
        ['Quot.', num(p.quot)],
        ['Iniz.', num(p.qti)],
        ['Var.', signed(p.diff)],
        ['FVM', num(p.fvm)],
        ['FM', num(p.fm)],
        ['MV', num(p.mv)],
        ['PG', num(p.pg)],
    ].filter(([, value]) => value !== '—');
    const ownerDetails = p.owners.length
        ? `<ul class="owner-list">${p.owners.map(team => `<li><button type="button" class="owner-team" data-team="${esc(team)}">${esc(team)} ›</button></li>`).join('')}</ul>`
        : '';
    return `<div class="detail"><dl>${metrics.map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join('')}</dl>${ownerDetails}</div>`;
}
$('player-list').addEventListener('toggle', event => {
    const card = event.target;
    if (!card.matches('details[data-player]') || !card.open || card.querySelector('.detail')) return;
    const player = state.list?.[Number(card.dataset.player)];
    if (player) card.insertAdjacentHTML('beforeend', playerDetails(player));
}, true);
function renderHighlights() {
    const data = state.data;
    if (state.highlightsFor === data) return;
    state.highlightsFor = data;
    const [first] = data.standings;
    const cards = [];
    if (first) cards.push(`<button type="button" class="hl" data-team="${esc(first.team)}" title="Capolista"><span class="hl-icon" aria-hidden="true">🏆</span><strong>${esc(first.team)}</strong><span class="hl-sub">${num(first.pts)}</span></button>`);
    const top = data.giornataScores?.[0];
    if (top) cards.push(`<button type="button" class="hl" data-team="${esc(top.team)}" title="Migliore della giornata"><span class="hl-icon" aria-hidden="true">⭐</span><strong>${esc(top.team)}</strong><span class="hl-sub">${num(top.pts)}</span></button>`);
    $('highlights').innerHTML = cards.join('');
    $('highlights').hidden = !cards.length;
}
$('highlights').addEventListener('click', event => {
    const target = event.target.closest('[data-team],[data-view],[data-player]');
    if (!target) return;
    if (target.dataset.team) openTeam(target.dataset.team);
    else if (target.dataset.view) showView(target.dataset.view);
    else {
        $('query').value = target.dataset.player;
        selectRole('');
        selectOwnership('');
        render();
        syncUrl();
        $('count').scrollIntoView({block: 'start'});
    }
});
function updateFilterBadge() {
    const active = (state.ownership ? 1 : 0) + (state.sort !== 'quot' ? 1 : 0);
    $('filter-badge').textContent = active;
    $('filter-badge').hidden = !active;
}
$('more-filters').addEventListener('click', () => {
    const open = $('more-filters').getAttribute('aria-expanded') !== 'true';
    $('more-filters').setAttribute('aria-expanded', String(open));
    $('filters').classList.toggle('open', open);
});
function renderPlayers() {
    renderHighlights();
    updateFilterBadge();
    const query = normalize($('query').value.trim());
    const {role, ownership} = state;
    const filtered = state.data.giocatori.filter(p => (!query || p.search.includes(query)) && (!role || p.ruolo === role)
        && (!ownership || (ownership === 'free' ? !p.owners.length : p.owners.length)));
    filtered.sort(sortPlayers(state.sort));
    filtered.forEach((p, index) => { p.index = index; });
    state.list = filtered;
    $('count').textContent = `${filtered.length} ${filtered.length === 1 ? 'risultato' : 'risultati'} su ${state.data.giocatori.length}`;
    $('player-list').innerHTML = filtered.map(playerCard).join('') || '<p class="empty">Nessun risultato. Prova un altro nome o azzera i filtri.</p>';
}

/* --- Classifica e rose ---------------------------------------------------- */
function pointsSummary(team) {
    const history = state.data.history?.[team];
    if (!history || history.length < 2) return [];
    const points = history.map((v, i) => i ? v - history[i - 1] : v);
    const best = Math.max(...points);
    const avg = points.reduce((s, v) => s + v, 0) / points.length;
    return [['Media', fmt.format(Math.round(avg * 10) / 10), ''], ['Top', fmt.format(best), '']];
}
function movementList(team) {
    const moves = movements(team);
    if (!moves || (!moves.in.length && !moves.out.length)) return '';
    const item = (p, sign) => `<li class="move-${sign === '+' ? 'in' : 'out'}">${roleBadge(p.ruolo)} ${esc(p.nome)}</li>`;
    return `<div class="moves"><ul aria-label="Movimenti rispetto alla G${state.previous.giornata}">${moves.in.map(p => item(p, '+')).join('')}${moves.out.map(p => item(p, '−')).join('')}</ul></div>`;
}
function renderTeams() {
    const balances = new Map(state.data.cambi.map(item => [item.team, item]));
    const info = standingsInfo();
    const diffs = new Map(state.data.giocatori.map(p => [p.key, p.diff]));
    $('team-list').innerHTML = state.data.standings.map(team => {
        const players = state.data.rose[team.team] || [];
        const balance = balances.get(team.team) || {};
        const row = info.get(team.team);
        const value = players.reduce((sum, p) => sum + (p.qta || 0), 0);
        const roster = [...players].sort((a, b) => order[a.ruolo] - order[b.ruolo] || b.qta - a.qta || a.nome.localeCompare(b.nome, 'it'));
        const moves = movements(team.team);
        const changed = moves && (moves.in.length || moves.out.length);
        const tiles = [['Valore', num(value), ''], ['Crediti', num(balance.crediti), ''], ['Cambi', num(balance.cambi), ''], ...pointsSummary(team.team)];
        const groups = Object.keys(roles).map(role => [role, roster.filter(p => p.ruolo === role)]).filter(([, list]) => list.length);
        return `<details class="team${team.pos <= 3 ? ` podium podium-${team.pos}` : ''}" data-team="${esc(team.team)}">
            <summary><span class="position">${num(team.pos)}</span><span class="move">${trend(row.move, '', false)}</span><strong>${esc(team.team)}${changed ? ' <span class="dot" title="Ha fatto mercato"></span>' : ''}</strong><span class="team-score">${num(team.pts)} <small>pt</small>${isNum(row.day) ? `<small class="day-pts">+${fmt.format(row.day)}</small>` : ''}</span><span class="chevron" aria-hidden="true">⌄</span></summary>
            <div class="detail">
                <dl class="tiles">${tiles.map(([label, value, unit]) => `<div><dt>${label}</dt><dd>${value}${unit ? ` <small>${unit}</small>` : ''}</dd></div>`).join('')}</dl>
                ${movementList(team.team)}
                <table class="roster-table" aria-label="Rosa ${esc(team.team)}">
                    <thead><tr><th scope="col"><span class="sr-only">Calciatore</span></th><th scope="col">Quot.</th><th scope="col">Costo</th></tr></thead>
                    ${groups.map(([role, list]) => `<tbody><tr class="role-row"><th colspan="3" scope="colgroup">${roleBadge(role)}</th></tr>${list.map(p => `<tr><th scope="row"><span class="identity"><span>${esc(p.nome)} ${p.fl ? '<span class="out">Fuori lista</span>' : ''}<small>${esc(p.sq || '—')}</small></span></span></th><td>${num(p.qta)} ${trend(diffs.get(nameKey(p.nome)), '', false)}</td><td>${num(p.costo)}</td></tr>`).join('')}</tbody>`).join('')}
                </table>
            </div>
        </details>`;
    }).join('');
}
function openTeam(team) {
    showView('teams');
    const card = [...document.querySelectorAll('#team-list details[data-team]')].find(d => d.dataset.team === team);
    if (!card) return;
    card.open = true;
    card.scrollIntoView({block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
    card.querySelector('summary').focus({preventScroll: true});
}
$('player-list').addEventListener('click', event => {
    const button = event.target.closest('[data-team]');
    if (button) openTeam(button.dataset.team);
});

/* --- Coppa ---------------------------------------------------------------- */
function renderCup() {
    const cup = state.data.coppa;
    $('cup-empty').hidden = Boolean(cup);
    $('cup-body').hidden = !cup;
    if (!cup) return;
    const statusClass = s => /semifinal/i.test(s) ? 'status-semi' : /playoff/i.test(s) ? 'status-playoff' : /elimin/i.test(s) ? 'status-out' : '';
    $('cup-list').innerHTML = cup.classifica.map(t => `<tr><td>${num(t.pos)}</td><th scope="row">${esc(t.team)}</th><td>${num(t.pts)}</td><td>${num(t.gf)}</td><td>${num(t.gs)}</td><td>${signed(t.diff)}</td><td>${t.stato ? `<span class="status ${statusClass(t.stato)}">${esc(t.stato)}</span>` : ''}</td></tr>`).join('');
    $('cup-rounds').innerHTML = cup.turni.map(round => {
        const played = round.partite.some(m => m.risultato);
        return `<section class="round"><h3>Giornata ${num(round.giornata)} <small>${played ? 'Risultati' : 'Prossimo turno'}</small></h3><ul>${round.partite.map(m => `<li><span>${esc(m.casa)}</span><strong>${esc(m.risultato || 'vs')}</strong><span>${esc(m.ospite)}</span></li>`).join('')}</ul></section>`;
    }).join('');
}

/* --- Crediti e cambi ------------------------------------------------------ */
function renderMarket() {
    const before = state.previous ? new Map(state.previous.cambi.map(t => [t.team, t])) : null;
    const hasExtra = state.data.cambi.some(t => t.extra);
    $('market').classList.toggle('no-extra', !hasExtra);
    $('market-list').innerHTML = [...state.data.cambi].sort((a, b) => b.cambi - a.cambi || b.crediti - a.crediti || a.team.localeCompare(b.team, 'it')).map(t => {
        const old = before?.get(t.team);
        const used = old && old.cambi > t.cambi ? ` <small class="muted" title="Cambi usati dalla giornata precedente">−${old.cambi - t.cambi}</small>` : '';
        return `<tr><th scope="row"><button type="button" class="link" data-team="${esc(t.team)}">${esc(t.team)}</button></th><td>${num(t.cambi)}${used}</td><td>${num(t.crediti)}</td><td class="extra">${esc(t.extra || '—')}</td></tr>`;
    }).join('');
}
$('market-list').addEventListener('click', event => {
    const button = event.target.closest('[data-team]');
    if (button) openTeam(button.dataset.team);
});

/* --- Viste, filtri e URL -------------------------------------------------- */
const dataViews = {players: renderPlayers, teams: renderTeams, cup: renderCup, market: renderMarket};
function render() {
    const renderView = dataViews[state.view];
    if (!renderView || !state.data) return;
    const key = state.view === 'players' ? JSON.stringify([$('query').value.trim(), state.role, state.ownership, state.sort]) : '';
    const previous = state.rendered.get(state.view);
    if (previous?.data === state.data && previous.key === key) return;
    renderView();
    state.rendered.set(state.view, {data: state.data, key});
}
function syncUrl() {
    const params = new URLSearchParams();
    if (state.target && state.target !== state.days.at(-1)) params.set('g', state.target);
    if (state.view !== 'players') params.set('vista', state.view);
    if (state.view === 'players') {
        const query = $('query').value.trim();
        if (query) params.set('cerca', query);
        if (state.role) params.set('ruolo', state.role);
        if (state.ownership) params.set('disp', state.ownership);
        if (state.sort !== 'quot') params.set('ordina', state.sort);
    }
    const search = params.toString();
    const hash = state.view === 'rules' ? location.hash : '';
    history.replaceState(null, '', `${location.pathname}${search ? `?${search}` : ''}${hash}`);
}
document.querySelector('.tabs').addEventListener('click', event => {
    const button = event.target.closest('[data-view]');
    if (!button) return;
    showView(button.dataset.view);
});
function showView(view) {
    state.view = views.includes(view) ? view : 'players';
    const isRules = state.view === 'rules';
    $('rules').hidden = !isRules;
    $('day-picker').hidden = isRules;
    $('dashboard').hidden = isRules;
    document.querySelectorAll('.tabs [data-view]').forEach(button => {
        button.setAttribute('aria-current', button.dataset.view === state.view ? 'page' : 'false');
    });
    for (const id of Object.keys(dataViews)) $(id).hidden = id !== state.view;
    render();
    if (state.days.length) syncUrl();
}
let timer;
$('filters').addEventListener('submit', e => e.preventDefault());
$('filters').addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => { render(); syncUrl(); }, 120);
});
$('sort').addEventListener('change', () => {
    state.sort = $('sort').value;
    render();
    syncUrl();
});
$('filters').addEventListener('reset', () => {
    clearTimeout(timer);
    selectRole('');
    selectOwnership('');
    state.sort = 'quot';
    setTimeout(() => { $('sort').value = 'quot'; render(); syncUrl(); }, 0);
});
function selectRole(role) {
    state.role = role in roles ? role : '';
    document.querySelectorAll('[data-role]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.role === state.role)));
}
$('role-filters').addEventListener('click', event => {
    const button = event.target.closest('[data-role]');
    if (!button) return;
    selectRole(button.dataset.role);
    render();
    syncUrl();
});
function selectOwnership(ownership) {
    state.ownership = ['free', 'owned'].includes(ownership) ? ownership : '';
    document.querySelectorAll('[data-ownership]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.ownership === state.ownership)));
}
$('ownership-filters').addEventListener('click', event => {
    const button = event.target.closest('[data-ownership]');
    if (!button) return;
    selectOwnership(button.dataset.ownership);
    render();
    syncUrl();
});
$('days').addEventListener('click', event => {
    const button = event.target.closest('[data-day]');
    if (!button) return;
    closeDayPicker(true);
    load(Number(button.dataset.day));
});
function closeDayPicker(restoreFocus = false) {
    $('day-picker').open = false;
    if (restoreFocus) $('day-toggle').focus({preventScroll: true});
}
document.addEventListener('click', event => {
    if (!$('day-picker').contains(event.target)) closeDayPicker();
});
$('day-picker').addEventListener('keydown', event => {
    if (event.key === 'Escape') {
        event.preventDefault();
        closeDayPicker(true);
    }
});
$('day-picker').addEventListener('toggle', () => {
    if (!$('day-picker').open) return;
    $('days').querySelector('[aria-pressed=true]')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
});
$('retry').addEventListener('click', () => state.days.length ? load(state.target) : init());

let scrollTicking = false;
addEventListener('scroll', () => {
    if (scrollTicking) return;
    scrollTicking = true;
    requestAnimationFrame(() => {
        $('to-top').hidden = scrollY < 900;
        scrollTicking = false;
    });
}, {passive: true});
$('to-top').addEventListener('click', () => {
    scrollTo({top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
    $('main').focus({preventScroll: true});
});
function openRuleFromHash() {
    const rule = location.hash.startsWith('#regola-') ? document.getElementById(location.hash.slice(1)) : null;
    if (rule?.matches('details.rule')) {
        rule.open = true;
        rule.scrollIntoView({block: 'start'});
    }
}
addEventListener('hashchange', () => {
    if (location.hash.startsWith('#regola-')) {
        showView('rules');
        openRuleFromHash();
    }
});
function restoreFromUrl() {
    const params = new URLSearchParams(location.search);
    $('query').value = params.get('cerca') || '';
    selectRole(params.get('ruolo') || '');
    selectOwnership(params.get('disp') || '');
    state.sort = params.get('ordina') in sorts ? params.get('ordina') : 'quot';
    $('sort').value = state.sort;
    const view = location.hash === '#rules' || location.hash.startsWith('#regola-') ? 'rules' : params.get('vista') || 'players';
    showView(view);
    if (view === 'rules') openRuleFromHash();
    return Number(params.get('g')) || null;
}
async function init() {
    const requested = restoreFromUrl();
    feedback('Caricamento delle giornate…');
    try {
        const manifest = await json('manifest.json', AbortSignal.timeout(15000));
        if (!Array.isArray(manifest.giornate) || !manifest.giornate.length || manifest.giornate.some(n => !Number.isInteger(n) || n < 1)) throw new Error('Manifest non valido');
        state.days = [...new Set(manifest.giornate)].sort((a, b) => a - b);
        state.version = manifest.version || '';
        state.versions = manifest.versions || {};
        $('days').innerHTML = state.days.map(n => `<button type="button" data-day="${n}" aria-label="Giornata ${n}" aria-pressed="false">G${n}</button>`).join('');
        await load(state.days.includes(requested) ? requested : state.days.at(-1));
    } catch (error) {
        feedback('Non riesco a caricare le giornate. Controlla la connessione e riprova.', true);
        $('skeleton').hidden = true;
        $('content').hidden = true;
        $('content').setAttribute('aria-busy', 'false');
        console.error(error);
    }
}
init();
