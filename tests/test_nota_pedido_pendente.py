import re
import sqlite3
import unittest
from pathlib import Path

NOTA, PEDIDO, OUTRO = 10, 50, 51
MESSAGE = 'O pedido ainda está calculando o ICMS desonerado; aguarde alguns segundos e tente de novo.'


class PendingOrderInvoiceTest(unittest.TestCase):
    """Runs the pending order block of SBO_SP_VALIDACAO_VENDA for invoice 10."""

    def setUp(self):
        sql = (Path(__file__).resolve().parents[1] / 'src/transactions/SBO_SP_VALIDACAO_VENDA.sql').read_text()
        block = re.search(r"IF :object_type = '13' AND :transaction_type = 'A' THEN\s+IF EXISTS \((.+?)\n    \)"
                          r"\s+THEN\s+error := 89;\s+error_message :=\s+'([^']+)';", sql, re.S)
        self.assertIsNotNone(block)
        self.query, self.message = block.groups()
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE OINV (DocEntry INTEGER, CANCELED TEXT);
            CREATE TABLE INV1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE ORDR (DocEntry INTEGER, BPLId INTEGER, U_pedido_update TEXT);
        ''')

    def order(self, entry=PEDIDO, branch=11, pending='1'):
        self.db.execute('INSERT INTO ORDR VALUES (?, ?, ?)', (entry, branch, pending))

    def invoice(self, *lines, canceled='N'):
        self.db.execute('INSERT INTO OINV VALUES (?, ?)', (NOTA, canceled))
        self.db.executemany('INSERT INTO INV1 VALUES (?, ?, ?)', [(NOTA, *line) for line in lines])

    def refused(self):
        return self.db.execute(self.query, {'list_of_cols_val_tab_del': NOTA}).fetchone() is not None

    def test_pending_order_is_refused_and_accepted_after_the_calculation(self):
        self.order()
        self.invoice((17, PEDIDO))
        self.assertTrue(self.refused())
        self.db.execute("UPDATE ORDR SET U_pedido_update = '0'")
        self.assertFalse(self.refused())

    def test_one_pending_order_among_several_is_enough(self):
        self.order(pending='0')
        self.order(OUTRO)
        self.invoice((17, PEDIDO), (17, OUTRO))
        self.assertTrue(self.refused())

    def test_only_branches_that_calculate(self):
        for branch in range(1, 21):
            with self.subTest(branch=branch):
                self.db.executescript('DELETE FROM ORDR; DELETE FROM OINV; DELETE FROM INV1;')
                self.order(branch=branch)
                self.invoice((17, PEDIDO))
                self.assertEqual(branch in (2, 4, 11, 17, 18), self.refused())

    def test_order_without_the_flag_is_accepted(self):
        self.order(pending=None)
        self.invoice((17, PEDIDO))
        self.assertFalse(self.refused())

    def test_other_bases_with_the_same_number_are_accepted(self):
        self.order()
        self.invoice((-1, None), (13, PEDIDO), (15, PEDIDO), (23, PEDIDO))
        self.assertFalse(self.refused())

    def test_cancellation_document_is_accepted(self):
        self.order()
        self.invoice((17, PEDIDO), canceled='C')
        self.assertFalse(self.refused())

    def test_message(self):
        self.assertEqual(MESSAGE, self.message)


if __name__ == '__main__':
    unittest.main()
