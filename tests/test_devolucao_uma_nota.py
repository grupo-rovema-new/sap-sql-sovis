import re
import sqlite3
import unittest
from pathlib import Path


class ReturnInvoiceTest(unittest.TestCase):
    def setUp(self):
        sql = (Path(__file__).resolve().parents[1] / 'src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql').read_text()
        block = sql.split('-- Nota única na devolução de venda futura', 1)[1]
        self.rules = re.findall(
            r"IF ([^\n]+) THEN\n\tIF EXISTS \((.*?)\n\t\) THEN\s+error := (\d+);\s+error_message := '([^']+)';",
            block,
            re.S,
        )
        self.assertEqual(2, len(self.rules))
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE ORIN (DocEntry INTEGER PRIMARY KEY, CANCELED TEXT, U_venda_futura INTEGER);
            CREATE TABLE RIN1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE RIN21 (DocEntry INTEGER, RefObjType INTEGER, RefDocEntr INTEGER);
            CREATE TABLE OINV (DocEntry INTEGER PRIMARY KEY, U_venda_futura INTEGER, U_entrega_vf TEXT);
            INSERT INTO OINV VALUES (100, NULL, NULL), (101, 0, '0');
        ''')

    def add_return(self, lines=(), references=(), contract=None, canceled='N', entry=10):
        self.db.execute('INSERT INTO ORIN VALUES (?, ?, ?)', (entry, canceled, contract))
        self.db.executemany('INSERT INTO RIN1 VALUES (?, ?, ?)', [(entry, *line) for line in lines])
        self.db.executemany('INSERT INTO RIN21 VALUES (?, ?, ?)', [(entry, *ref) for ref in references])

    def validate(self, object_type, event, entry, error=0, message='Ok'):
        params = {'object_type': object_type, 'transaction_type': event, 'list_of_cols_val_tab_del': entry, 'error': error}
        for guard, query, code, refusal in self.rules:
            if self.db.execute(f'SELECT ({guard}) AND EXISTS ({query})', params).fetchone()[0]:
                self.assertLessEqual(len(refusal), 200)
                return int(code), refusal
        return error, message

    def assert_return_error(self, expected, events='AU', entry=10):
        for event in events:
            with self.subTest(event=event):
                self.assertEqual(expected, self.validate('14', event, entry)[0])

    def test_two_contract_invoices(self):
        self.db.execute('UPDATE OINV SET U_venda_futura = 1')
        self.add_return(lines=((13, 100), (13, 101)))
        self.assert_return_error(7)

    def test_delivery_flag_alone_on_one_of_two_invoices(self):
        self.db.execute("UPDATE OINV SET U_entrega_vf = '1' WHERE DocEntry = 101")
        self.add_return(lines=((13, 100),), references=((13, 101),))
        self.assert_return_error(7)

    def test_linking_non_vf_return_with_two_invoice_references_to_a_contract(self):
        self.add_return(references=((13, 100), (13, 101)))
        self.assert_return_error(0)
        self.db.execute('UPDATE ORIN SET U_venda_futura = 1')
        self.assert_return_error(7)

    def test_one_invoice_in_base_and_reference(self):
        self.add_return(lines=((13, 100),), references=((13, 100), (14, 101)), contract=1)
        self.assert_return_error(0)

    def test_two_lines_of_one_invoice(self):
        self.db.execute('UPDATE OINV SET U_venda_futura = 1 WHERE DocEntry = 100')
        self.add_return(lines=((13, 100), (13, 100)))
        self.assert_return_error(0)
        self.assertEqual((0, 'Ok'), self.validate('13', 'U', 100))

    def test_two_non_vf_invoices(self):
        self.add_return(lines=((13, 100), (13, 101)), references=((13, 100),), contract=0)
        self.assert_return_error(0)

    def test_contract_advance_return_ignores_base_type_203(self):
        self.add_return(lines=((203, 100), (203, 101)), contract=1)
        self.assert_return_error(0)

    def test_line_based_on_advance_is_not_avulsa(self):
        self.add_return(lines=((13, 100), (203, 101)), contract=1)
        self.assert_return_error(0)

    def test_cancellation_and_cancelled_return_are_ignored(self):
        for entry, status in ((10, 'C'), (11, 'Y')):
            self.add_return(lines=((13, 100), (13, 101)), contract=1, canceled=status, entry=entry)
            self.assert_return_error(0, entry=entry)

    def test_mixed_based_and_unbased_lines_without_a_reference(self):
        self.add_return(lines=((13, 100), (-1, None)))
        self.assert_return_error(0)
        self.assertEqual((0, 'Ok'), self.validate('13', 'U', 100))
        self.db.execute('UPDATE OINV SET U_venda_futura = 1 WHERE DocEntry = 100')
        self.assert_return_error(7)
        self.assertEqual(7, self.validate('13', 'U', 100)[0])

    def test_mixed_based_and_unbased_lines_with_a_matching_reference(self):
        self.add_return(lines=((13, 100), (-1, -1)), references=((13, 100),), contract=1)
        self.assert_return_error(7)

    def test_legacy_unbased_return_can_be_updated(self):
        self.db.execute('UPDATE OINV SET U_venda_futura = 1 WHERE DocEntry = 100')
        self.add_return(lines=((-1, None),), references=((13, 100),), contract=1)
        self.assert_return_error(0, events='U')

    def test_contract_invoice_update_with_an_active_multi_invoice_return(self):
        self.db.execute('UPDATE OINV SET U_venda_futura = 1 WHERE DocEntry = 100')
        self.add_return(lines=((13, 101),), references=((13, 100),))
        self.assertEqual(7, self.validate('13', 'U', 100)[0])
        self.assertEqual(0, self.validate('13', 'A', 100)[0])

    def test_delivery_invoice_update_with_only_delivery_flag_and_an_active_multi_invoice_return(self):
        self.db.execute("UPDATE OINV SET U_entrega_vf = '1' WHERE DocEntry = 100")
        self.add_return(lines=((13, 100),), references=((13, 101),))
        self.assertEqual(7, self.validate('13', 'U', 100)[0])

    def test_non_vf_invoice_update_with_an_active_multi_invoice_return(self):
        self.add_return(lines=((13, 100), (13, 101)))
        for entry in (100, 101):
            with self.subTest(entry=entry):
                self.assertEqual((0, 'Ok'), self.validate('13', 'U', entry))

    def test_vf_invoice_update_with_a_single_invoice_return(self):
        self.db.execute('UPDATE OINV SET U_venda_futura = 1 WHERE DocEntry = 100')
        self.add_return(lines=((13, 100), (13, 100), (203, 101)))
        self.add_return(lines=((13, 101),), entry=11)
        self.assertEqual((0, 'Ok'), self.validate('13', 'U', 100))

    def test_vf_invoice_update_with_cancelled_multi_invoice_returns(self):
        self.db.execute('UPDATE OINV SET U_venda_futura = 1 WHERE DocEntry = 100')
        self.add_return(lines=((13, 100), (13, 101)), canceled='Y')
        self.add_return(lines=((13, 100), (13, 101)), canceled='C', entry=11)
        self.assertEqual((0, 'Ok'), self.validate('13', 'U', 100))

    def test_vf_invoice_update_with_cancelled_mixed_returns(self):
        self.db.execute('UPDATE OINV SET U_venda_futura = 1 WHERE DocEntry = 100')
        self.add_return(lines=((13, 100), (-1, None)), canceled='Y')
        self.add_return(lines=((13, 100), (-1, -1)), canceled='C', entry=11)
        self.assertEqual((0, 'Ok'), self.validate('13', 'U', 100))

    def test_vf_invoice_update_with_same_invoice_in_base_and_reference(self):
        self.db.execute('UPDATE OINV SET U_venda_futura = 1 WHERE DocEntry = 100')
        self.add_return(lines=((13, 100),), references=((13, 100), (14, 101)))
        self.assertEqual((0, 'Ok'), self.validate('13', 'U', 100))

    def test_earlier_error_keeps_its_code_and_message(self):
        self.add_return(lines=((13, 100), (13, 101)), contract=1)
        self.db.execute('UPDATE OINV SET U_venda_futura = 1 WHERE DocEntry = 100')
        for object_type, event, entry in (('14', 'A', 10), ('14', 'U', 10), ('13', 'U', 100)):
            with self.subTest(object_type=object_type, event=event):
                self.assertEqual((88, 'Erro anterior'), self.validate(object_type, event, entry, 88, 'Erro anterior'))
