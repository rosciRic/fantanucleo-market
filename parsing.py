"""Lettura dei due Excel (Risultati + Quotazioni) e costruzione del JSON pubblico.

Ogni funzione legge le colonne dalle intestazioni, non da posizioni fisse, e
raccoglie gli errori riga per riga invece di fermarsi al primo.
"""
import re
import unicodedata

ROLES = ('P', 'D', 'C', 'A')
ROSTER_SLOTS = (('P', 3), ('D', 7), ('C', 8), ('A', 5))
ROSTER_SIZE = sum(n for _, n in ROSTER_SLOTS)


class ParseError(ValueError):
    """Errore di lettura con l'elenco dei problemi trovati."""

    def __init__(self, where, problems):
        self.problems = list(problems)
        shown = '\n  - '.join(self.problems[:15])
        more = f'\n  … e altri {len(self.problems) - 15}' if len(self.problems) > 15 else ''
        super().__init__(f'{where}:\n  - {shown}{more}')


def text(value):
    return str(value).strip() if value is not None else ''


def key(name):
    """Chiave di confronto per i nomi: senza accenti, spazi, punti, apostrofi o asterischi."""
    folded = unicodedata.normalize('NFD', text(name).replace('*', ''))
    folded = ''.join(c for c in folded if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]', '', folded.casefold())


def clean_name(name):
    return re.sub(r'\s+', ' ', text(name).replace('*', '')).strip()


def team_name(name):
    return re.sub(r'\s+', ' ', text(name)).strip()


def number(value, field, integer=False, allow_empty=False):
    """Converte un valore Excel in numero. Accetta 12, 12.0, '12', '12,5'."""
    if value is None or text(value) in ('', '-', '—'):
        if allow_empty:
            return None
        raise ValueError(f'{field} mancante')
    if isinstance(value, bool):
        raise ValueError(f'{field} non numerico: {value!r}')
    if isinstance(value, (int, float)):
        result = value
    else:
        try:
            result = float(text(value).replace(',', '.'))
        except ValueError:
            raise ValueError(f'{field} non numerico: {value!r}') from None
    if integer:
        if float(result) != int(result):
            raise ValueError(f'{field} non intero: {value!r}')
        return int(result)
    return int(result) if float(result).is_integer() else float(result)


def header_index(row, *labels):
    """Indice della prima colonna la cui intestazione corrisponde a una delle etichette."""
    cells = [text(c).casefold().rstrip('.') for c in row]
    for label in labels:
        label = label.casefold().rstrip('.')
        for i, cell in enumerate(cells):
            if cell == label:
                return i
    for label in labels:
        label = label.casefold().rstrip('.')
        for i, cell in enumerate(cells):
            if label in cell:
                return i
    return None


def find_row(rows, predicate, start=0):
    for i in range(start, len(rows)):
        if predicate(rows[i]):
            return i
    return None


def row_has(row, needle):
    needle = needle.casefold()
    return any(needle in text(c).casefold() for c in row)


# --- Listone quotazioni -----------------------------------------------------

def parse_listone(wb, day):
    """Restituisce i giocatori del listone, compresi i ceduti (fuori Serie A)."""
    players, problems = [], []
    sheets = [('Tutti', False), ('Ceduti', True)]
    if 'Tutti' not in wb.sheetnames:
        sheets = [(wb.sheetnames[0], False)]
    for sheet_name, ceduto in sheets:
        if sheet_name not in wb.sheetnames:
            continue
        rows = list(wb[sheet_name].iter_rows(values_only=True))
        h = find_row(rows, lambda r: header_index(r, 'Nome') is not None and header_index(r, 'Qt.A') is not None)
        if h is None:
            problems.append(f'foglio {sheet_name}: intestazione con Nome e Qt.A non trovata')
            continue
        head = rows[h]
        col = {
            'id': header_index(head, 'Id'), 'ruolo': header_index(head, 'R'), 'nome': header_index(head, 'Nome'),
            'sq': header_index(head, 'Squadra'), 'qta': header_index(head, 'Qt.A'), 'qti': header_index(head, 'Qt.I'),
            'diff': header_index(head, 'Diff.', 'Diff'), 'fvm': header_index(head, 'FVM'),
        }
        missing = [k for k in ('id', 'ruolo', 'nome', 'sq', 'qta', 'qti') if col[k] is None]
        if missing:
            problems.append(f'foglio {sheet_name}: colonne mancanti {", ".join(missing)}')
            continue
        for n, r in enumerate(rows[h + 1:], h + 2):
            if not r or all(c is None for c in r) or r[col['nome']] is None:
                continue
            name = clean_name(r[col['nome']])
            try:
                ruolo = text(r[col['ruolo']]).upper()
                if ruolo not in ROLES:
                    raise ValueError(f'ruolo non valido {ruolo!r}')
                qta = number(r[col['qta']], 'Qt.A', integer=True)
                qti = number(r[col['qti']], 'Qt.I', integer=True)
                players.append({
                    'id': number(r[col['id']], 'Id', integer=True),
                    'nome': name,
                    'ruolo': ruolo,
                    'sq': text(r[col['sq']]),
                    # La prima giornata usa la quotazione iniziale.
                    'quot': qti if day == 1 else qta,
                    'qti': qti,
                    'diff': (number(r[col['diff']], 'Diff', integer=True) if col['diff'] is not None else qta - qti),
                    'fvm': (number(r[col['fvm']], 'FVM', integer=True, allow_empty=True) if col['fvm'] is not None else None),
                    'ceduto': ceduto or '*' in text(r[col['nome']]),
                })
            except ValueError as error:
                problems.append(f'{sheet_name} riga {n} ({name or "senza nome"}): {error}')
    if problems:
        raise ParseError('Listone quotazioni non valido', problems)
    if not any(not p['ceduto'] for p in players):
        raise ParseError('Listone quotazioni non valido', ['nessun giocatore trovato'])
    by_id, by_key, dup = {}, {}, []
    for p in players:
        if p['id'] in by_id:
            if by_id[p['id']]['ceduto'] and not p['ceduto']:
                by_id[p['id']] = p
            elif not p['ceduto']:
                dup.append(f"Id {p['id']} ripetuto ({p['nome']})")
            continue
        by_id[p['id']] = p
    for p in by_id.values():
        by_key.setdefault(key(p['nome']), []).append(p)
    if dup:
        raise ParseError('Listone quotazioni non valido', dup)
    return {'by_id': by_id, 'by_key': by_key}


def lookup(listone, name, sq=None):
    """Trova un giocatore per nome; con omonimi usa il club per scegliere."""
    matches = listone['by_key'].get(key(name), [])
    if len(matches) > 1 and sq:
        matches = [p for p in matches if key(p['sq']) == key(sq)] or matches
    if len(matches) > 1:
        active = [p for p in matches if not p['ceduto']]
        matches = active if len(active) == 1 else matches
    if len(matches) == 1:
        return matches[0], None
    if not matches:
        return None, f'{clean_name(name)} non trovato nel listone'
    return None, f'{clean_name(name)} ambiguo nel listone ({", ".join(p["sq"] for p in matches)})'


# --- File risultati ----------------------------------------------------------

def sheet_by_name(wb, part, required=True):
    names = [s for s in wb.sheetnames if part in s.casefold()]
    if len(names) == 1:
        return wb[names[0]]
    if required:
        raise ParseError('File risultati non valido', [f'foglio "{part}" mancante o ambiguo ({", ".join(wb.sheetnames)})'])
    return None


def parse_standing(rows, title):
    """Classifica con intestazione POS. / SQUADRA / punti, sotto il titolo indicato."""
    t = find_row(rows, lambda r: row_has(r, title))
    if t is None:
        return None
    h = find_row(rows, lambda r: header_index(r, 'POS') is not None and header_index(r, 'SQUADRA') is not None, t)
    if h is None:
        raise ParseError(title.title(), ['intestazione POS. / SQUADRA non trovata'])
    pos_col, team_col = header_index(rows[h], 'POS'), header_index(rows[h], 'SQUADRA')
    pts_col = team_col + 1
    result, problems = [], []
    for n, r in enumerate(rows[h + 1:], h + 2):
        if not isinstance(r[pos_col], (int, float)) or not team_name(r[team_col]):
            if result:
                break
            continue
        try:
            result.append({'pos': number(r[pos_col], 'posizione', integer=True), 'team': team_name(r[team_col]),
                           'pts': number(r[pts_col], 'punti')})
        except ValueError as error:
            problems.append(f'riga {n}: {error}')
    if problems:
        raise ParseError(title.title(), problems)
    return result


def parse_cambi(rows):
    h = find_row(rows, lambda r: row_has(r, 'CAMBI DA FARE'))
    if h is None:
        raise ParseError('Cambi', ['tabella "CAMBI DA FARE" non trovata'])
    head = rows[h]
    c_col = header_index(head, 'CAMBI DA FARE')
    cr_col = header_index(head, 'CREDITI')
    x_col = header_index(head, 'Cambi extra', 'extra')
    if cr_col is None:
        raise ParseError('Cambi', ['colonna CREDITI non trovata'])
    team_col = c_col - 1
    result, problems = [], []
    for n, r in enumerate(rows[h + 1:], h + 2):
        name = team_name(r[team_col]) if team_col < len(r) else ''
        if not name:
            if result:
                break
            continue
        try:
            extra = r[x_col] if x_col is not None and x_col < len(r) else None
            result.append({'team': name, 'cambi': number(r[c_col], 'cambi', integer=True),
                           'crediti': number(r[cr_col], 'crediti'), 'extra': text(extra)})
        except ValueError as error:
            problems.append(f'riga {n} ({name}): {error}')
    if problems:
        raise ParseError('Cambi', problems)
    return result


def parse_coppa(rows):
    t = find_row(rows, lambda r: row_has(r, 'CLASSIFICA COPPA'))
    if t is None:
        return None
    head = rows[t + 1]
    pts = header_index(head, 'Punti')
    gf, gs, df = header_index(head, 'gol fatti'), header_index(head, 'gol subiti'), header_index(head, 'diff')
    standings = []
    if pts is not None:
        for r in rows[t + 2:]:
            if not isinstance(r[1], (int, float)) or not team_name(r[2]):
                if standings:
                    break
                continue
            standings.append({'pos': int(r[1]), 'team': team_name(r[2]), 'pts': number(r[pts], 'punti coppa'),
                              'gf': number(r[gf], 'gol fatti', allow_empty=True) if gf is not None else None,
                              'gs': number(r[gs], 'gol subiti', allow_empty=True) if gs is not None else None,
                              'diff': number(r[df], 'diff', allow_empty=True) if df is not None else None,
                              'stato': text(r[df + 1]) if df is not None and df + 1 < len(r) else ''})
    # Turni: un'etichetta "Giornata N" seguita da righe casa / trasferta / risultato.
    rounds, current = [], None
    for r in rows[t:]:
        for c, cell in enumerate(r):
            label = re.fullmatch(r'\s*giornata\s+(\d+)\s*', text(cell), re.I)
            if label:
                current = {'giornata': int(label.group(1)), 'col': c, 'partite': []}
                rounds.append(current)
        if current:
            c = current['col']
            home = team_name(r[c]) if c < len(r) else ''
            away = team_name(r[c + 1]) if c + 1 < len(r) else ''
            if home and away and not re.match(r'giornata', home, re.I) and home.casefold() not in ('vincitore coppa', 'finalista'):
                score = text(r[c + 2]) if c + 2 < len(r) else ''
                current['partite'].append({'casa': home, 'ospite': away, 'risultato': '' if score in ('-', '') else score})
    for rnd in rounds:
        rnd.pop('col')
    return {'classifica': standings, 'turni': [r for r in rounds if r['partite']]}


def parse_history(wb, teams):
    """Punti cumulati per giornata (foglio con una riga 1, 2, 3 … e una riga per squadra)."""
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        if not rows or not rows[0] or rows[0][1] != 1:
            continue
        history = {}
        for r in rows[1:]:
            name = team_name(r[0]) if r else ''
            if not name:
                break
            values = [v for v in r[1:] if isinstance(v, (int, float))]
            history[name] = values
        if set(history) == set(teams):
            return history
    return None


def parse_rose(ws, listone):
    """Rose: blocchi di colonne nome/costo con intestazione squadra + 'costo', chiusi da 'totale'."""
    rows = list(ws.iter_rows(values_only=True))
    rosters, problems, warnings = {}, [], []
    i = 0
    while i < len(rows):
        r = rows[i]
        starts = [c for c in range(len(r) - 1) if team_name(r[c]) and text(r[c + 1]).casefold() == 'costo']
        if not starts:
            i += 1
            continue
        end = i + 1
        for c in starts:
            team = team_name(r[c])
            players, n = [], i + 1
            while n < len(rows) and text(rows[n][c]).casefold() != 'totale':
                cell = rows[n][c]
                if text(cell):
                    players.append((n + 1, cell, rows[n][c + 1]))
                n += 1
                if n - i > ROSTER_SIZE + 5:
                    break
            end = max(end, n)
            if len(players) != ROSTER_SIZE:
                problems.append(f'{team}: {len(players)} calciatori invece di {ROSTER_SIZE}')
            slots = [role for role, count in ROSTER_SLOTS for _ in range(count)]
            roster = []
            for idx, (row_n, raw, cost) in enumerate(players):
                info, error = lookup(listone, raw)
                if error:
                    problems.append(f'{team} riga {row_n}: {error}')
                    continue
                try:
                    costo = number(cost, 'costo', integer=True)
                except ValueError as e:
                    problems.append(f'{team} riga {row_n} ({clean_name(raw)}): {e}')
                    continue
                expected = slots[idx] if idx < len(slots) else None
                if expected and info['ruolo'] != expected:
                    warnings.append(f'{team}: {info["nome"]} è {info["ruolo"]} nel listone ma è nello spazio dei {expected}')
                roster.append({'id': info['id'], 'nome': info['nome'], 'ruolo': info['ruolo'], 'costo': costo,
                               'fl': info['ceduto'] or '*' in text(raw)})
            if team in rosters:
                problems.append(f'squadra ripetuta nelle rose: {team}')
            rosters[team] = roster
        i = end + 1
    if problems:
        raise ParseError('Rose non valide', problems)
    return rosters, warnings


def parse_svincolati(ws, listone):
    rows = list(ws.iter_rows(values_only=True))
    h = find_row(rows, lambda r: header_index(r, 'Nome') is not None and header_index(r, '#') is not None)
    if h is None:
        raise ParseError('Svincolati', ['intestazione con # e Nome non trovata'])
    head = rows[h]
    col = {k: header_index(head, *labels) for k, labels in {
        'id': ('#',), 'nome': ('Nome',), 'fuori': ('Fuori lista',), 'pg': ('PGv', 'PG'), 'mv': ('MV',), 'fm': ('FM',),
    }.items()}
    result, problems = {}, []
    for n, r in enumerate(rows[h + 1:], h + 2):
        if not r or r[col['id']] is None:
            continue
        name = clean_name(r[col['nome']])
        if not isinstance(r[col['id']], (int, float)):
            # Righe aggiunte a mano senza Id: il nome è nella prima colonna, statistiche assenti.
            # Chi non è nel listone non entra comunque nel database del sito.
            info, error = lookup(listone, r[col['id']])
            if not error:
                result.setdefault(info['id'], {'pg': None, 'mv': None, 'fm': None, 'fl': '*' in text(r[col['nome']])})
            continue
        try:
            pid = number(r[col['id']], 'Id', integer=True)
            info = listone['by_id'].get(pid)
            if info is None:
                info, error = lookup(listone, name)
                if error:
                    raise ValueError(error)
            fuori = '*' in text(r[col['fuori']]) if col['fuori'] is not None else False
            result[info['id']] = {
                'pg': number(r[col['pg']], 'PG', integer=True, allow_empty=True) if col['pg'] is not None else None,
                'mv': number(r[col['mv']], 'MV', allow_empty=True) if col['mv'] is not None else None,
                'fm': number(r[col['fm']], 'FM', allow_empty=True) if col['fm'] is not None else None,
                'fl': fuori or '*' in text(r[col['nome']]),
            }
        except ValueError as error:
            problems.append(f'riga {n} ({name}): {error}')
    if problems:
        raise ParseError('Svincolati', problems)
    return result


def parse_results(wb, listone):
    rows = list(sheet_by_name(wb, 'risultat').iter_rows(values_only=True))
    standings = parse_standing(rows, 'CLASSIFICA GENERALE')
    if not standings:
        raise ParseError('File risultati non valido', ['classifica generale non trovata'])
    teams = [t['team'] for t in standings]
    rose, warnings = parse_rose(sheet_by_name(wb, 'rose'), listone)
    return {
        'warnings': warnings,
        'standings': standings,
        'giornata_scores': parse_standing(rows, 'CLASSIFICA DI GIORNATA') or [],
        'cambi': parse_cambi(rows),
        'coppa': parse_coppa(rows),
        'history': parse_history(wb, teams),
        'rose': rose,
        'svincolati': parse_svincolati(sheet_by_name(wb, 'svincolat'), listone),
    }


# --- JSON pubblico -----------------------------------------------------------

def canonical_teams(results):
    """Allinea i nomi squadra (spazi o maiuscole diverse tra i fogli) a quelli della classifica."""
    names = {key(t['team']): t['team'] for t in results['standings']}
    problems = []

    def fix(name, where):
        found = names.get(key(name))
        if not found:
            problems.append(f'{where}: squadra "{name}" non presente in classifica')
            return name
        return found

    for row in results['giornata_scores'] + results['cambi']:
        row['team'] = fix(row['team'], 'classifica/cambi')
    results['rose'] = {fix(t, 'rose'): r for t, r in results['rose'].items()}
    if results['history']:
        results['history'] = {fix(t, 'storico'): v for t, v in results['history'].items()}
    if results['coppa']:
        for row in results['coppa']['classifica']:
            row['team'] = fix(row['team'], 'coppa')
        for rnd in results['coppa']['turni']:
            for m in rnd['partite']:
                m['casa'], m['ospite'] = fix(m['casa'], 'coppa'), fix(m['ospite'], 'coppa')
    if problems:
        raise ParseError('Nomi squadra incoerenti', problems)


def build(results, listone, day):
    canonical_teams(results)
    by_id = listone['by_id']
    owners = {}
    rose = {}
    for team, roster in results['rose'].items():
        rose[team] = []
        for p in roster:
            info = by_id.get(p['id']) or {'sq': p.get('sq', ''), 'quot': p.get('qta', 0)}
            rose[team].append({'id': p['id'], 'nome': p['nome'], 'ruolo': p['ruolo'], 'sq': info['sq'],
                               'costo': p['costo'], 'qta': info['quot'], 'fl': p['fl']})
            if not p['fl']:
                owners.setdefault(p['id'], []).append(team)
    stats = results['svincolati']
    giocatori = []
    for pid, info in by_id.items():
        free = stats.get(pid)
        if info['ceduto'] or (free and free['fl']):
            continue
        giocatori.append({
            'id': pid, 'nome': info['nome'], 'ruolo': info['ruolo'], 'sq': info['sq'],
            'quot': info['quot'], 'qti': info['qti'], 'diff': info['diff'], 'fvm': info['fvm'],
            'fm': free['fm'] if free else None, 'mv': free['mv'] if free else None, 'pg': free['pg'] if free else None,
            'owners': owners.get(pid, []), 'isSvincolato': pid not in owners,
        })
    missing = [by_id[pid]['nome'] for pid in owners if not any(g['id'] == pid for g in giocatori)]
    if missing:
        raise ParseError('Giocatori in rosa assenti dal database', missing)
    counts = {'': len(giocatori), **{r: sum(g['ruolo'] == r for g in giocatori) for r in ROLES}}
    data = {
        'giornata': day,
        'counts': counts,
        'standings': results['standings'],
        'giornataScores': results['giornata_scores'],
        'cambi': results['cambi'],
        'rose': rose,
        'giocatori': giocatori,
    }
    if results['history']:
        data['history'] = results['history']
    if results['coppa'] and results['coppa']['classifica']:
        data['coppa'] = results['coppa']
    return data


def apply_listone(data, listone, day):
    """Ricostruisce una giornata già importata con un nuovo listone.

    Classifica, cambi, rose e statistiche degli svincolati restano quelli della giornata;
    l'elenco giocatori segue il nuovo listone: entrano i nuovi, escono i ceduti.
    """
    by_id, problems = listone['by_id'], []

    def find(player):
        info = by_id.get(player.get('id'))
        if info:
            return info
        info, error = lookup(listone, player['nome'], player.get('sq'))
        if error and not player.get('fl'):
            problems.append(error)
        return info

    rose = {}
    for team, roster in data['rose'].items():
        rose[team] = []
        for p in roster:
            info = find(p)
            if info:
                rose[team].append({'id': info['id'], 'nome': info['nome'], 'ruolo': info['ruolo'], 'costo': p['costo'],
                                   'fl': bool(p.get('fl')) or info['ceduto']})
            elif p.get('fl'):
                # Fuori lista e assente dal nuovo listone: resta in rosa con i dati che aveva.
                rose[team].append({'id': p.get('id'), 'nome': p['nome'], 'ruolo': p['ruolo'], 'costo': p['costo'],
                                   'fl': True, 'sq': p.get('sq', ''), 'qta': p.get('qta', 0)})
    if problems:
        raise ParseError('Giocatori in rosa non trovati nel nuovo listone', problems)
    stats = {}
    for g in data['giocatori']:
        if g['owners']:
            continue
        info = by_id.get(g.get('id')) or lookup(listone, g['nome'], g.get('sq'))[0]
        if info:
            stats[info['id']] = {'pg': g.get('pg'), 'mv': g.get('mv'), 'fm': g.get('fm'), 'fl': False}
    results = {
        'standings': data['standings'], 'giornata_scores': data.get('giornataScores', []), 'cambi': data['cambi'],
        'coppa': data.get('coppa'), 'history': data.get('history'), 'rose': rose, 'svincolati': stats,
    }
    return build(results, listone, day)


def summary(data, previous, warnings=()):
    """Righe di riepilogo leggibili: movimenti rispetto alla giornata precedente."""
    lines = [f'Avviso: {w}' for w in warnings] + [f"G{data['giornata']}: {len(data['giocatori'])} giocatori, {len(data['rose'])} rose, "
             f"{sum(1 for g in data['giocatori'] if not g['owners'])} svincolati."]
    if data.get('coppa'):
        lines.append(f"Coppa: {len(data['coppa']['classifica'])} squadre, {len(data['coppa']['turni'])} turni.")
    if not data.get('history'):
        lines.append('Attenzione: storico punti (Foglio1) non trovato o incompleto.')
    if not previous:
        return lines
    lines.append(f"Confronto con G{previous['giornata']}:")
    old_cambi = {t['team']: t for t in previous['cambi']}
    any_move = False
    for team in sorted(data['rose']):
        now = {key(p['nome']): p['nome'] for p in data['rose'][team]}
        before = {key(p['nome']): p['nome'] for p in previous['rose'].get(team, [])}
        inn = [now[k] for k in now.keys() - before.keys()]
        out = [before[k] for k in before.keys() - now.keys()]
        old = old_cambi.get(team, {})
        cur = next((t for t in data['cambi'] if t['team'] == team), {})
        delta = ''
        if old and (old.get('cambi') != cur.get('cambi') or old.get('crediti') != cur.get('crediti')):
            delta = f" · cambi {old.get('cambi')}→{cur.get('cambi')}, crediti {old.get('crediti')}→{cur.get('crediti')}"
        if inn or out or delta:
            any_move = True
            lines.append(f"  {team}: +{', '.join(sorted(inn)) or '—'} / −{', '.join(sorted(out)) or '—'}{delta}")
    if not any_move:
        lines.append('  nessun movimento nelle rose.')
    return lines
