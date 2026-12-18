#!/usr/bin/env python3
"""
organizza_fanta.py — Importa Risultati e Quotazioni direttamente in JSON validato.

Uso:
  python3 organizza_fanta.py                  # Importa una giornata dai Download, senza pubblicare
  python3 organizza_fanta.py percorso.xlsx    # Elabora un file specifico
"""
import sys
import re
import json
import shutil
import tempfile
import subprocess
from zipfile import BadZipFile
from pathlib import Path
import openpyxl
import parsing

DOWNLOADS_DIR = Path.home() / "Downloads"
FANTA_DIR = Path(__file__).resolve().parent


def extract_giornata_number(filepath: Path, wb: openpyxl.Workbook) -> int:
    """Ricava il numero della giornata dal nome del file o dal foglio."""
    match = re.search(r'risultati[ _-]*(\d{1,2})(?:[ªa _.-]|$)', filepath.name, re.I)
    if not match:
        match = re.search(r'(\d{1,2})\s*[ªa]\s*(?:giornata)?', str(wb.worksheets[0].cell(1, 1).value or ''), re.I)
    if not match or not 1 <= int(match.group(1)) <= 99:
        raise ValueError('Giornata non riconosciuta. Usa --day N o Risultati_Nª_2026_2027.xlsx')
    return int(match.group(1))


# Import, preview and publication are separate operations.
def publish(day):
    folder = f'giornata_{day}'
    paths = ['manifest.json'] + [str(p.relative_to(FANTA_DIR)) for p in sorted((FANTA_DIR / folder).iterdir()) if p.suffix in ('.json', '.csv')]
    def git(*args, capture=False):
        return subprocess.run(['git', *args], cwd=FANTA_DIR, check=True, text=True, capture_output=capture)
    branch = git('branch', '--show-current', capture=True).stdout.strip()
    if branch != 'main':
        raise ValueError('Pubblicazione consentita da main. I dati locali sono pronti.')
    staged = git('diff', '--cached', '--name-only', capture=True).stdout.splitlines()
    if staged:
        raise ValueError('Ci sono file già in stage: completa quel commit prima di pubblicare i dati.')
    git('add', '--', *paths)
    changed = git('diff', '--cached', '--name-only', capture=True).stdout.strip()
    if changed:
        git('commit', '-m', f'Aggiornamento dati Giornata {day}', '--only', '--', *paths)
    git('push', 'origin', 'main')
    print('Push completato. Controlla il deploy nella scheda Actions di GitHub.')


def previous_day_data(day):
    from site_data import days
    earlier = [d for d in days(FANTA_DIR) if d < day]
    if not earlier:
        return None
    return json.loads((FANTA_DIR / f'giornata_{earlier[-1]}' / f'data_{earlier[-1]}.json').read_text(encoding='utf-8'))


def import_day(results, quotes, day=None, dry_run=False):
    from site_data import validate, atomic_json, manifest, days
    wb = qwb = None
    try:
        if results:
            wb = openpyxl.load_workbook(results, data_only=True)
            day = day or extract_giornata_number(results, wb)
        else:
            available = days(FANTA_DIR)
            if not available:
                raise ValueError('Importa prima un file risultati.')
            day = day or available[-1]
        output = FANTA_DIR / f'giornata_{day}'
        if not results and not output.is_dir():
            raise ValueError('La giornata da aggiornare non esiste.')
        if quotes is None:
            archived = list(output.glob('Quotazioni*.xlsx'))
            if len(archived) == 1:
                quotes = archived[0]
        if quotes is None:
            raise ValueError('Serve un listone quotazioni esplicito o già archiviato per questa giornata.')
        print(f'  → Listone: {Path(quotes).name}')
        qwb = openpyxl.load_workbook(quotes, data_only=True)
        listone = parsing.parse_listone(qwb, day)
        warnings = []
        if wb:
            print(f'  → Risultati: {Path(results).name}')
            parsed = parsing.parse_results(wb, listone)
            warnings = parsed.pop('warnings')
            data = parsing.build(parsed, listone, day)
        else:
            data = json.loads((output / f'data_{day}.json').read_text(encoding='utf-8'))
            validate(data, day)
            data = parsing.apply_listone(data, listone, day)
        validate(data, day)
        print('\n'.join(parsing.summary(data, previous_day_data(day), warnings)))
        print('Dati validi.')
        if dry_run:
            print('Simulazione completata: nessun dato o file sorgente modificato.')
            return day
        with tempfile.TemporaryDirectory(prefix='.import_', dir=FANTA_DIR) as temp:
            staging = Path(temp) / 'new'
            staging.mkdir()
            atomic_json(staging / f'data_{day}.json', data)
            # Keep the original downloads. Copy only the exact files used in this import.
            shutil.copy2(quotes, staging / f'Quotazioni_{day}ª_2026_2027.xlsx')
            if results:
                shutil.copy2(results, staging / f'Risultati_{day}ª_2026_2027.xlsx')
            backup = Path(temp) / 'previous'
            if output.exists():
                shutil.copytree(output, backup)
            output.mkdir(exist_ok=True)
            try:
                for source in staging.iterdir():
                    source.replace(output / source.name)
                atomic_json(FANTA_DIR / 'manifest.json', manifest(FANTA_DIR))
            except Exception:
                shutil.rmtree(output)
                if backup.exists():
                    shutil.copytree(backup, output)
                raise
            print(f'Dati salvati in {output}.')
            return day
    finally:
        for book in (wb, qwb):
            if book:
                book.close()


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Importa e valida una giornata Fantanucleo. Pubblicazione solo con --publish.')
    parser.add_argument('results', nargs='?', type=Path, help='Excel risultati (facoltativo per aggiornare solo le quotazioni)')
    parser.add_argument('--quotes', type=Path, help='Excel quotazioni da associare')
    parser.add_argument('--day', type=int, choices=range(1, 100), metavar='N')
    parser.add_argument('--downloads', type=Path, default=DOWNLOADS_DIR)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--dry-run', action='store_true', help='Valida senza modificare i dati')
    action.add_argument('--publish', action='store_true', help='Importa, committa i dati e fa push su main')
    args = parser.parse_args()
    try:
        results, quotes = args.results, args.quotes
        # Explicit inputs bypass discovery of unrelated results in Downloads.
        if results is None and quotes is None:
            candidates = [p for p in args.downloads.glob('*.xlsx') if 'risultati' in p.name.lower()]
            if len(candidates) > 1:
                raise ValueError('Più file risultati trovati: indica esplicitamente quello da importare.')
            results = candidates[0] if candidates else None
        if quotes is None:
            candidates = list(args.downloads.glob('Quotazioni_Fantacalcio*.xlsx'))
            if len(candidates) > 1:
                raise ValueError('Più listoni trovati: selezionane uno con --quotes.')
            quotes = candidates[0] if candidates else None
        if results is None and quotes is None:
            raise ValueError('Nessun Excel trovato. Indica i percorsi dei file o usa --downloads.')
        for path in (results, quotes):
            if path and not path.is_file():
                raise ValueError(f'File non trovato: {path}')
        day = import_day(results, quotes, args.day, args.dry_run)
        if args.publish:
            publish(day)
        elif not args.dry_run:
            print('Anteprima: python3 -m http.server 8000 --bind 127.0.0.1. Aggiungi --publish per pubblicare.')
        return 0
    except (ValueError, OSError, KeyError, BadZipFile, openpyxl.utils.exceptions.InvalidFileException, subprocess.CalledProcessError) as error:
        print(f'Errore: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
