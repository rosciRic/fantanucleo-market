"""Validation, deterministic manifest and static Pages artifact (standard library)."""
import hashlib
import json
import math
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROLES = {'P', 'D', 'C', 'A'}


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate(data, day):
    if data.get('giornata') != day:
        raise ValueError(f'G{day}: numero giornata incoerente')
    standings, balances, rosters, players = (data[k] for k in ('standings', 'cambi', 'rose', 'giocatori'))
    teams = {r['team'] for r in standings}
    if len(standings) != 18 or len(teams) != 18 or len(balances) != 18 or {r['team'] for r in balances} != teams or set(rosters) != teams:
        raise ValueError(f'G{day}: classifica, rose e cambi devono contenere le stesse 18 squadre')
    if sorted(r['pos'] for r in standings) != list(range(1, 19)):
        raise ValueError(f'G{day}: posizioni classifica non valide')
    for row in standings:
        if not row['team'].strip() or not isinstance(row['pts'], (int, float)) or not math.isfinite(row['pts']):
            raise ValueError(f'G{day}: squadra o punteggio non valido')
    for row in balances:
        for field in ('cambi', 'crediti'):
            value = row[field]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"G{day}: {field} non validi per {row['team']}")
    expected = {}
    for team, roster in rosters.items():
        names = [p['nome'].casefold() for p in roster]
        if len(roster) != 23 or len(set(names)) != 23:
            raise ValueError(f'G{day}: rosa incompleta o duplicata: {team}')
        for p in roster:
            if p['ruolo'] not in ROLES:
                raise ValueError(f"Ruolo non valido: {p['nome']}")
            for field in ('qta', 'costo'):
                if not isinstance(p[field], (int, float)) or not math.isfinite(p[field]) or p[field] < 0:
                    raise ValueError(f"Valore rosa non valido: {p['nome']} / {field}")
            if not p['fl']:
                expected.setdefault(p['nome'].casefold(), set()).add(team)
    seen, ids = set(), set()
    for p in players:
        key = p['nome'].casefold()
        if not key or key in seen or p['ruolo'] not in ROLES:
            raise ValueError(f"Giocatore duplicato o non valido: {p['nome']}")
        seen.add(key)
        if not isinstance(p.get('id'), int) or p['id'] in ids:
            raise ValueError(f"Id mancante o duplicato: {p['nome']}")
        ids.add(p['id'])
        if len(p['owners']) != len(set(p['owners'])) or set(p['owners']) != expected.get(key, set()):
            raise ValueError(f"Possessori incoerenti: {p['nome']}")
        for field in ('quot', 'fm', 'mv', 'pg', 'fvm'):
            # Le statistiche possono mancare (null): l'Excel le fornisce solo per gli svincolati.
            if field != 'quot' and p.get(field) is None:
                continue
            if not finite(p.get(field)):
                raise ValueError(f"Valore non numerico: {p['nome']} / {field}")
    if not players or not set(expected).issubset(seen):
        raise ValueError(f'G{day}: database incompleto')
    scores = data.get('giornataScores')
    if scores and ({r['team'] for r in scores} != teams or not all(finite(r['pts']) for r in scores)):
        raise ValueError(f'G{day}: classifica di giornata non valida')
    history = data.get('history')
    if history is not None:
        if set(history) != teams or not all(isinstance(v, list) and v and all(finite(x) for x in v) for v in history.values()):
            raise ValueError(f'G{day}: storico punti non valido')
    coppa = data.get('coppa')
    if coppa is not None:
        involved = {r['team'] for r in coppa['classifica']}
        involved |= {t for rnd in coppa['turni'] for m in rnd['partite'] for t in (m['casa'], m['ospite'])}
        if not involved <= teams:
            raise ValueError(f'G{day}: squadre di coppa sconosciute')
    counts = {'': len(players), **{r: sum(p['ruolo'] == r for p in players) for r in ROLES}}
    if counts != data['counts']:
        raise ValueError(f'G{day}: contatori incoerenti')


def atomic_json(path, data):
    path = Path(path)
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')), encoding='utf-8')
    temporary.replace(path)


def days(root=ROOT):
    return sorted(int(p.name.split('_')[1]) for p in root.iterdir() if p.is_dir() and re.fullmatch(r'giornata_[1-9]\d*', p.name) and (p / f'data_{p.name.split("_")[1]}.json').is_file())


def manifest(root=ROOT):
    numbers = days(root)
    digest = hashlib.sha256()
    versions = {}
    for day in numbers:
        path = root / f'giornata_{day}/data_{day}.json'
        content = path.read_bytes()
        validate(json.loads(content), day)
        digest.update(content)
        versions[str(day)] = hashlib.sha256(content).hexdigest()[:20]
    return {'giornate': numbers, 'version': digest.hexdigest()[:20], 'versions': versions}


def check(root=ROOT):
    current = json.loads((root / 'manifest.json').read_text())
    if not current['giornate'] or current['giornate'] != days(root):
        raise ValueError('Manifest e giornate disponibili non corrispondono')
    expected = manifest(root)
    if current.get('version') != expected['version'] or current.get('versions') != expected['versions']:
        raise ValueError('Versione manifest obsoleta: esegui python3 site_data.py --manifest')
    return current


def build(root=ROOT):
    current = check(root)
    output = root / '_site'
    if output.exists():
        shutil.rmtree(output)
    output.mkdir()
    for name in ('app.js', 'style.css', 'manifest.json', 'site.webmanifest', 'icon.svg', 'icon-180.png', 'icon-192.png', 'icon-512.png'):
        shutil.copy2(root / name, output / name)
    # Versione degli asset dal loro contenuto: la cache del browser si aggiorna da sola.
    page = (root / 'index.html').read_text(encoding='utf-8')
    for name in ('app.js', 'style.css'):
        version = hashlib.sha256((root / name).read_bytes()).hexdigest()[:12]
        if f'{name}?v=dev' not in page:
            raise ValueError(f'index.html deve riferire {name}?v=dev')
        page = page.replace(f'{name}?v=dev', f'{name}?v={version}')
    (output / 'index.html').write_text(page, encoding='utf-8')
    (output / '.nojekyll').touch()
    for day in current['giornate']:
        folder = output / f'giornata_{day}'
        folder.mkdir()
        shutil.copy2(root / folder.name / f'data_{day}.json', folder)
    print(f'Build completata: {len(current["giornate"])} giornate in {output}')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', action='store_true', help='Crea il sito statico in _site/')
    parser.add_argument('--manifest', action='store_true', help='Valida i JSON e aggiorna manifest.json')
    args = parser.parse_args()
    if args.manifest:
        atomic_json(ROOT / 'manifest.json', manifest(ROOT))
        print('Manifest aggiornato.')
    elif args.build:
        build()
    else:
        check()
        print('Dati e manifest validi.')
