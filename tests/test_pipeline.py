import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import openpyxl
import organizza_fanta as importer
from site_data import ROOT, check, validate, manifest



class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / 'giornata_7/data_7.json').read_text())

    def test_all_committed_days_are_consistent(self):
        self.assertTrue(check()['giornate'])

    def test_missing_roster_member_is_rejected(self):
        next(iter(self.data['rose'].values())).pop()
        with self.assertRaises(ValueError):
            validate(self.data, 7)

    def test_wrong_owner_is_rejected(self):
        self.data['giocatori'][0]['owners'] = ['Squadra inesistente']
        with self.assertRaises(ValueError):
            validate(self.data, 7)

    def test_missing_or_duplicate_player_id_is_rejected(self):
        for change in ('missing', 'duplicate'):
            with self.subTest(change=change):
                data = json.loads((ROOT / 'giornata_7/data_7.json').read_text())
                if change == 'missing':
                    del data['giocatori'][0]['id']
                else:
                    data['giocatori'][1]['id'] = data['giocatori'][0]['id']
                with self.assertRaises(ValueError):
                    validate(data, 7)

    def test_invalid_market_balances_are_rejected(self):
        for field in ('cambi', 'crediti'):
            for value in ('—', None, float('nan'), -1, True):
                with self.subTest(field=field, value=value):
                    data = json.loads((ROOT / 'giornata_7/data_7.json').read_text())
                    data['cambi'][0][field] = value
                    with self.assertRaises(ValueError):
                        validate(data, 7)

    def test_manifest_is_deterministic(self):
        self.assertEqual(manifest(), manifest())

    def test_changing_one_day_keeps_other_cache_versions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for day in (1, 2):
                folder = root / f'giornata_{day}'
                folder.mkdir()
                self.data['giornata'] = day
                (folder / f'data_{day}.json').write_text(json.dumps(self.data))
            before = manifest(root)
            self.data['standings'][0]['pts'] += 1
            (root / 'giornata_2/data_2.json').write_text(json.dumps(self.data))
            after = manifest(root)
            self.assertEqual(before['versions']['1'], after['versions']['1'])
            self.assertNotEqual(before['versions']['2'], after['versions']['2'])
            self.assertNotEqual(before['version'], after['version'])

    def test_quotes_only_update_changes_prices_and_keeps_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'giornata_7'
            folder.mkdir()
            (folder / 'data_7.json').write_text(json.dumps(self.data))
            quotes = root / 'Quotazioni.xlsx'
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = 'Tutti'
            ws.append(['Quotazioni Fantacalcio'])
            ws.append(['Id', 'R', 'RM', 'Nome', 'Squadra', 'Qt.A', 'Qt.I', 'Diff.', 'Qt.A M', 'Qt.I M', 'Diff.M', 'FVM', 'FVM M'])
            for p in self.data['giocatori']:
                ws.append([p['id'], p['ruolo'], '', p['nome'], p['sq'], p['quot'] + 1, p['qti'], p['quot'] + 1 - p['qti'], 0, 0, 0, p['fvm'], 0])
            wb.save(quotes)
            wb.close()
            with patch.object(importer, 'FANTA_DIR', root):
                importer.import_day(None, quotes, day=7)
            updated = json.loads((folder / 'data_7.json').read_text())
            self.assertEqual([p['quot'] + 1 for p in self.data['giocatori']], [p['quot'] for p in updated['giocatori']])
            self.assertEqual(updated['standings'], self.data['standings'])
            self.assertEqual(updated['cambi'], self.data['cambi'])
            self.assertFalse(list(folder.glob('*.csv')))

    def test_quotes_only_update_follows_new_listone(self):
        free = [p for p in self.data['giocatori'] if not p['owners']]
        gone, kept = free[0], free[1]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'giornata_7'
            folder.mkdir()
            (folder / 'data_7.json').write_text(json.dumps(self.data))
            quotes = root / 'Quotazioni.xlsx'
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = 'Tutti'
            header = ['Id', 'R', 'RM', 'Nome', 'Squadra', 'Qt.A', 'Qt.I', 'Diff.', 'Qt.A M', 'Qt.I M', 'Diff.M', 'FVM', 'FVM M']
            ws.append(['Quotazioni'])
            ws.append(header)
            for p in self.data['giocatori']:
                if p is not gone:
                    ws.append([p['id'], p['ruolo'], '', p['nome'], p['sq'], p['quot'], p['qti'], p['quot'] - p['qti'], 0, 0, 0, p['fvm'], 0])
            ws.append([999999, 'A', '', 'Nuovo Arrivo', 'Roma', 5, 5, 0, 0, 0, 0, 1, 0])
            ceduti = wb.create_sheet('Ceduti')
            ceduti.append(['Ceduti'])
            ceduti.append(header)
            ceduti.append([gone['id'], gone['ruolo'], '', gone['nome'], gone['sq'], 1, 1, 0, 0, 0, 0, 1, 0])
            wb.save(quotes)
            wb.close()
            with patch.object(importer, 'FANTA_DIR', root):
                importer.import_day(None, quotes, day=7)
            updated = json.loads((folder / 'data_7.json').read_text())
        names = {p['nome']: p for p in updated['giocatori']}
        self.assertIn('Nuovo Arrivo', names)
        self.assertNotIn(gone['nome'], names)
        self.assertEqual(names[kept['nome']]['fm'], kept['fm'])
        self.assertEqual(updated['rose'], self.data['rose'])
        self.assertEqual(updated['counts'][''], len(self.data['giocatori']))

    def test_day_does_not_use_season_as_matchday(self):
        wb = openpyxl.Workbook()
        self.assertEqual(importer.extract_giornata_number(Path('Risultati_7ª_2026_2027.xlsx'), wb), 7)
        with self.assertRaises(ValueError):
            importer.extract_giornata_number(Path('Risultati_2026_2027.xlsx'), wb)
        wb.close()

    def test_invalid_workbook_preserves_existing_data_and_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            results, quotes = root / 'Risultati_8.xlsx', root / 'Quotazioni.xlsx'
            wb = openpyxl.Workbook()
            wb.save(results)
            ws = wb.active
            ws.append(['header'])
            ws.append(['header'])
            ws.append([1, 'P', '', 'Mario', 'Roma', 10, 10, 0])
            wb.save(quotes)
            wb.close()
            (root / 'manifest.json').write_text('{"giornate":[]}')
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            with patch.object(importer, 'FANTA_DIR', root):
                with self.assertRaises(ValueError):
                    importer.import_day(results, quotes, day=8)
            self.assertEqual(before, {p.name: p.read_bytes() for p in root.iterdir()})


if __name__ == '__main__':
    unittest.main()
