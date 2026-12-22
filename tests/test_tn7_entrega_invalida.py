import re
import sqlite3
import unittest
from pathlib import Path


class Tn7EligibilityTest(unittest.TestCase):
    def setUp(self):
        sql = (Path(__file__).resolve().parents[1] / 'src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql').read_text()
        block = sql.split('IF :notaEntrega IS NOT NULL THEN', 1)[1]
        cancel = re.search(r'(SELECT COUNT\(\*\)) INTO entregaCancelada\s+(FROM .+?);', block, re.S)
        limit = re.search(r'ELSEIF (:totalApropriado > 0 AND .*?) THEN', block, re.S)
        self.assertIsNotNone(cancel)
        self.assertIsNotNone(limit)
        self.cancel_query = cancel.group(1) + ' ' + cancel.group(2)
        self.limit_query = 'SELECT CASE WHEN ' + limit.group(1) + ' THEN 1 ELSE 0 END'
        self.assertIn('IF :entregaCancelada > 0 THEN', block)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE OINV (DocEntry INTEGER, CANCELED TEXT)')
        self.db.execute("INSERT INTO OINV VALUES (1, 'N')")

    def exceeds(self, invoice, returns, appropriated):
        return self.db.execute(self.limit_query, {'totalEntrega': invoice, 'totalDevolvido': returns,
                                                   'totalApropriado': appropriated}).fetchone()[0]

    def test_full_return_refuses_even_one_cent(self):
        self.assertEqual(1, self.exceeds(100, 100, 0.01))

    def test_net_value_and_shortfall_are_allowed(self):
        self.assertEqual(0, self.exceeds(100, 40, 60))
        self.assertEqual(0, self.exceeds(100, 0, 100))
        self.assertEqual(0, self.exceeds(100, 40, 59.90))

    def test_surplus_is_refused_even_by_one_cent(self):
        self.assertEqual(1, self.exceeds(100, 40, 60.01))
        self.assertEqual(1, self.exceeds(100, 0, 100.10))
        self.assertEqual(1, self.exceeds(100, 0, 200))

    def test_returns_one_cent_above_invoice(self):
        self.assertEqual(1, self.exceeds(100, 100.01, 0.01))
        self.assertEqual(0, self.exceeds(100, 100.01, 0))

    def test_cancelled_invoice_is_refused(self):
        self.assertEqual(0, self.db.execute(self.cancel_query, {'notaEntrega': 1}).fetchone()[0])
        self.db.execute("UPDATE OINV SET CANCELED = 'Y'")
        self.assertEqual(1, self.db.execute(self.cancel_query, {'notaEntrega': 1}).fetchone()[0])


if __name__ == '__main__':
    unittest.main()
