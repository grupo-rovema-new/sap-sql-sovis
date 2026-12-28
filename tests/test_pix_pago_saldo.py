import re
import sqlite3
import unittest
from pathlib import Path

NOTA, PEDIDO, PIX = 10, 50, 900


class PaidPixBalanceTest(unittest.TestCase):
    """Runs the paid PIX query of SBO_SP_VALIDACAO_FINANCEIRA for invoice 10 of order 50, PIX of 100."""

    def setUp(self):
        sql = (Path(__file__).resolve().parents[1] / 'src/transactions/SBO_SP_VALIDACAO_FINANCEIRA.sql').read_text()
        query = re.search(r'pixPendente =\s+(SELECT.+?);', sql, re.S)
        self.assertIsNotNone(query)
        self.query = query.group(1).replace(':pedidosDaNota', 'PEDIDOS')
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript(f'''
            CREATE TABLE PEDIDOS (Pedido INTEGER);
            CREATE TABLE ODPI (DocEntry INTEGER, DocNum INTEGER, DocTotal NUMERIC, DocStatus TEXT, CANCELED TEXT,
                               U_TX_DocTypeRef INTEGER, U_TX_DocEntryRef INTEGER);
            CREATE TABLE OINV (DocEntry INTEGER, CANCELED TEXT);
            CREATE TABLE INV9 (DocEntry INTEGER, BaseAbs INTEGER, DrawnSum NUMERIC);
            CREATE TABLE ORIN (DocEntry INTEGER, CANCELED TEXT);
            CREATE TABLE RIN1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE RIN9 (DocEntry INTEGER, BaseAbs INTEGER, DrawnSum NUMERIC);
            INSERT INTO PEDIDOS VALUES ({PEDIDO});
            INSERT INTO ODPI VALUES ({PIX}, 5150, 100, 'C', 'N', 17, {PEDIDO});
            INSERT INTO OINV VALUES ({NOTA}, 'N');
        ''')

    def draw(self, invoice, value, canceled='N'):
        if invoice != NOTA:
            self.db.execute('INSERT INTO OINV VALUES (?, ?)', (invoice, canceled))
        self.db.execute('INSERT INTO INV9 VALUES (?, ?, ?)', (invoice, PIX, value))

    def give_back(self, credit_note, value, canceled='N', advance=PIX):
        self.db.execute('INSERT INTO ORIN VALUES (?, ?)', (credit_note, canceled))
        self.db.execute('INSERT INTO RIN1 VALUES (?, 13, 11)', (credit_note,))
        self.db.execute('INSERT INTO RIN9 VALUES (?, ?, ?)', (credit_note, advance, value))

    def pending(self):
        return [balance for _, balance in self.db.execute(self.query, {'list_of_cols_val_tab_del': NOTA})]

    def test_invoice_without_draw_is_refused_and_full_draw_is_accepted(self):
        self.assertEqual([100], self.pending())
        self.draw(NOTA, 100)
        self.assertEqual([], self.pending())

    def test_pix_used_by_another_invoice_is_not_demanded(self):
        self.draw(11, 100)
        self.assertEqual([], self.pending())

    def test_returned_draw_frees_the_pix(self):
        self.draw(11, 100)
        self.give_back(20, 100)
        self.assertEqual([100], self.pending())
        self.draw(NOTA, 100)
        self.assertEqual([], self.pending())

    def test_partial_return_frees_only_its_part(self):
        self.draw(11, 100)
        self.give_back(20, 40)
        self.assertEqual([40], self.pending())
        self.draw(NOTA, 40)
        self.assertEqual([], self.pending())

    def test_cancelled_return_and_other_advance_free_nothing(self):
        self.draw(11, 100)
        self.give_back(20, 100, canceled='Y')
        self.give_back(21, 100, advance=PIX + 1)
        self.assertEqual([], self.pending())

    def test_returned_advance_is_not_demanded(self):
        self.draw(11, 100)
        self.give_back(20, 100)
        self.db.execute("INSERT INTO ORIN VALUES (30, 'N')")
        self.db.execute('INSERT INTO RIN1 VALUES (30, 203, ?)', (PIX,))
        self.assertEqual([], self.pending())


if __name__ == '__main__':
    unittest.main()
