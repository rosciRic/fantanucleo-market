import json
import unittest
from pathlib import Path
import openpyxl
import parsing
from site_data import ROOT, validate

LISTONE_HEADER = ['Id', 'R', 'RM', 'Nome', 'Squadra', 'Qt.A', 'Qt.I', 'Diff.', 'Qt.A M', 'Qt.I M', 'Diff.M', 'FVM', 'FVM M']


def listone(rows, ceduti=()):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Tutti'
    ws.append(['Quotazioni'])
    ws.append(LISTONE_HEADER)
    for r in rows:
        ws.append(r)
    if ceduti:
        ws = wb.create_sheet('Ceduti')
        ws.append(['Ceduti'])
        ws.append(LISTONE_HEADER)
        for r in ceduti:
            ws.append(r)
    return wb


def row(pid, role, name, club, qta=10, qti=8):
    return [pid, role, '', name, club, qta, qti, qta - qti, qta, qti, qta - qti, 50, 50]


class Values(unittest.TestCase):
    def test_numbers_accept_excel_variants(self):
        self.assertEqual(parsing.number(12.0, 'x', integer=True), 12)
        self.assertEqual(parsing.number('12', 'x', integer=True), 12)
        self.assertEqual(parsing.number('12,5', 'x'), 12.5)
        self.assertIsNone(parsing.number(None, 'x', allow_empty=True))
        for bad in ('abc', None, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parsing.number(bad, 'x', integer=True)
        with self.assertRaises(ValueError):
            parsing.number(12.5, 'x', integer=True)

    def test_name_key_ignores_accents_spacing_and_marks(self):
        self.assertEqual(parsing.key('Kone M.'), parsing.key('Konè M.'))
        self.assertEqual(parsing.key("Mc Tominay"), parsing.key('McTominay'))
        self.assertEqual(parsing.key('Vaz *'), parsing.key('Vaz'))


class Listone(unittest.TestCase):
    def test_all_bad_rows_are_reported_together(self):
        wb = listone([row(1, 'P', 'Uno', 'Roma'), [2, 'X', '', 'Due', 'Roma', 5, 5, 0], [3, 'D', '', 'Tre', 'Roma', 'n.d.', 5, 0]])
        with self.assertRaises(parsing.ParseError) as ctx:
            parsing.parse_listone(wb, 5)
        self.assertEqual(len(ctx.exception.problems), 2)
        self.assertIn('Due', str(ctx.exception))
        self.assertIn('Tre', str(ctx.exception))

    def test_first_day_uses_initial_price(self):
        data = parsing.parse_listone(listone([row(1, 'A', 'Uno', 'Roma', qta=20, qti=15)]), 1)
        self.assertEqual(data['by_id'][1]['quot'], 15)
        data = parsing.parse_listone(listone([row(1, 'A', 'Uno', 'Roma', qta=20, qti=15)]), 2)
        self.assertEqual(data['by_id'][1]['quot'], 20)

    def test_homonyms_are_resolved_by_club_or_reported(self):
        data = parsing.parse_listone(listone([row(1, 'A', 'Martinez', 'Inter'), row(2, 'P', 'Martinez', 'Como')]), 5)
        self.assertEqual(parsing.lookup(data, 'Martinez', 'Como')[0]['id'], 2)
        player, error = parsing.lookup(data, 'Martinez')
        self.assertIsNone(player)
        self.assertIn('ambiguo', error)

    def test_ceduti_are_found_but_flagged(self):
        data = parsing.parse_listone(listone([row(1, 'A', 'Uno', 'Roma')], ceduti=[row(9, 'D', 'Vaz', 'Roma')]), 5)
        self.assertTrue(parsing.lookup(data, 'Vaz *')[0]['ceduto'])


class Results(unittest.TestCase):
    def test_empty_credit_cell_is_an_error_not_a_column_shift(self):
        rows = [
            (None, None, None, 'CAMBI DA FARE ', 'CREDITI', 'Cambi extra'),
            (None, None, 'Tanagro', 4, None, 'si'),
        ]
        with self.assertRaises(parsing.ParseError) as ctx:
            parsing.parse_cambi(rows)
        self.assertIn('crediti mancante', str(ctx.exception))

    def test_extra_column_is_read_by_header(self):
        rows = [(None, None, None, 'CAMBI DA FARE ', 'CREDITI', 'Cambi extra'), (None, None, 'Tanagro ', 4, 0, 2)]
        self.assertEqual(parsing.parse_cambi(rows), [{'team': 'Tanagro', 'cambi': 4, 'crediti': 0, 'extra': '2'}])

    def test_roster_roles_come_from_listone(self):
        players = [row(i, role, f'G{i}', 'Roma') for i, role in enumerate('P' * 3 + 'D' * 7 + 'C' * 8 + 'A' * 5, 1)]
        data = parsing.parse_listone(listone(players), 5)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['Squadra A', 'costo'])
        # Un attaccante finisce per errore tra i portieri: il ruolo resta quello del listone.
        order = [23] + list(range(2, 23)) + [1]
        for i in order:
            ws.append([f'G{i}', 1])
        ws.append(['totale', 23])
        rosters, warnings = parsing.parse_rose(ws, data)
        roles = {p['nome']: p['ruolo'] for p in rosters['Squadra A']}
        self.assertEqual(roles['G23'], 'A')
        self.assertEqual(roles['G1'], 'P')
        self.assertEqual(len(warnings), 2)

    def test_incomplete_roster_is_rejected(self):
        data = parsing.parse_listone(listone([row(1, 'P', 'Uno', 'Roma')]), 5)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['Squadra A', 'costo'])
        ws.append(['Uno', 1])
        ws.append(['Sconosciuto', 1])
        ws.append(['totale', 2])
        with self.assertRaises(parsing.ParseError) as ctx:
            parsing.parse_rose(ws, data)
        self.assertIn('Sconosciuto non trovato', str(ctx.exception))
        self.assertIn('2 calciatori invece di 23', str(ctx.exception))


FIXTURES = Path(__file__).resolve().parent / 'fixtures/excel'


class RealWorkbooks(unittest.TestCase):
    """Excel veri della G15 (senza il bilancio): se il formato cambia, il test fallisce anche in CI."""

    def test_real_workbooks_rebuild_the_published_day(self):
        L = parsing.parse_listone(openpyxl.load_workbook(FIXTURES / 'Quotazioni_15.xlsx', data_only=True), 15)
        results = parsing.parse_results(openpyxl.load_workbook(FIXTURES / 'Risultati_15.xlsx', data_only=True), L)
        self.assertEqual(results.pop('warnings'), [])
        data = parsing.build(results, L, 15)
        validate(data, 15)
        self.assertEqual(data, json.loads((ROOT / 'giornata_15/data_15.json').read_text()))
        owned = [p for p in data['giocatori'] if p['owners']]
        self.assertTrue(all(p['fm'] is None and p['fvm'] is not None for p in owned))
        self.assertEqual(len(data['history']), 18)
        self.assertEqual(len(data['coppa']['classifica']), 18)


if __name__ == '__main__':
    unittest.main()
