import re
import sqlite3
import unittest
from pathlib import Path

DEVOLUCAO, CANCELAMENTO, NOTA, ADIANTAMENTO = 10, 11, 100, 900
MESSAGE = 'Devolução não pode ser cancelada; para desfazer, emita uma nova nota de saída.'


class ReturnCancellationTest(unittest.TestCase):
    """Runs the cancellation query of SBO_SP_VALIDACAO_VENDA_FUTURA for return 10, cancelled by document 11."""

    def setUp(self):
        sql = (Path(__file__).resolve().parents[1] / 'src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql').read_text()
        self.block = sql.split('-- Cancelamento de devolução de venda futura', 1)[1].split('-- Frete da nota de entrega', 1)[0]
        query = re.search(r'SELECT COUNT\(\*\) INTO devolucaoVfCancelada\s+(FROM\s.+?);', self.block, re.S)
        self.assertIsNotNone(query)
        self.query = 'SELECT COUNT(*) ' + query.group(1)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE ORIN (DocEntry INTEGER, CANCELED TEXT, U_venda_futura INTEGER);
            CREATE TABLE RIN1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE RIN21 (DocEntry INTEGER, RefObjType INTEGER, RefDocEntr INTEGER);
            CREATE TABLE OINV (DocEntry INTEGER, U_venda_futura INTEGER, U_entrega_vf TEXT);
        ''')

    def give_back(self, contract=None, base=(13, NOTA), invoice=(None, None), reference=None):
        self.db.execute("INSERT INTO ORIN VALUES (?, 'N', ?)", (DEVOLUCAO, contract))
        self.db.execute('INSERT INTO RIN1 VALUES (?, ?, ?)', (DEVOLUCAO, *base))
        self.db.execute('INSERT INTO OINV VALUES (?, ?, ?)', (NOTA, *invoice))
        if reference:
            self.db.execute('INSERT INTO RIN21 VALUES (?, 13, ?)', (DEVOLUCAO, reference))

    def cancel(self):
        self.db.execute("INSERT INTO ORIN VALUES (?, 'C', NULL)", (CANCELAMENTO,))
        self.db.executemany('INSERT INTO RIN1 VALUES (?, 14, ?)', [(CANCELAMENTO, DEVOLUCAO)] * 2)

    def refused(self, entry=CANCELAMENTO, event='A'):
        return self.db.execute(self.query, {'list_of_cols_val_tab_del': entry, 'transaction_type': event}).fetchone()[0] > 0

    def assert_cancellation(self, refused):
        self.cancel()
        self.assertEqual(refused, self.refused())
        self.assertEqual(refused, self.refused(DEVOLUCAO, 'C'))

    def test_return_with_the_contract_is_refused(self):
        self.give_back(contract=613)
        self.assert_cancellation(True)

    def test_contract_only_on_the_base_invoice_is_refused(self):
        self.give_back(invoice=(613, '1'))
        self.assert_cancellation(True)

    def test_delivery_mark_without_contract_number_is_refused(self):
        self.give_back(invoice=(None, '1'))
        self.assert_cancellation(True)

    def test_return_without_base_that_references_the_delivery_is_refused(self):
        self.give_back(base=(-1, None), invoice=(613, '1'), reference=NOTA)
        self.assert_cancellation(True)

    def test_return_of_a_contract_advance_is_refused(self):
        self.give_back(contract=662, base=(203, ADIANTAMENTO))
        self.assert_cancellation(True)

    def test_normal_return_can_be_cancelled(self):
        self.give_back(contract=0, invoice=(None, '0'), reference=NOTA)
        self.assert_cancellation(False)

    def test_advance_with_the_number_of_a_delivery_is_not_the_delivery(self):
        self.give_back(base=(203, NOTA), invoice=(613, '1'))
        self.assert_cancellation(False)

    def test_new_return_is_not_a_cancellation(self):
        self.give_back(contract=613, invoice=(613, '1'))
        self.assertFalse(self.refused(DEVOLUCAO, 'A'))

    def test_event_and_message(self):
        self.assertIn("IF :object_type = '14' AND :transaction_type IN ('A','C') THEN", self.block)
        self.assertEqual(MESSAGE, re.search(r"error_message := '([^']+)'", self.block).group(1))


if __name__ == '__main__':
    unittest.main()
