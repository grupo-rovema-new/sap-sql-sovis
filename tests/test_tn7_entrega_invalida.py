import re
import sqlite3
import unittest
from pathlib import Path


class Tn7EntregaInvalidaTest(unittest.TestCase):
    def setUp(self):
        sql = (Path(__file__).resolve().parents[1] / "src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql").read_text()
        block = sql.split("IF :notaEntrega IS NOT NULL THEN", 1)[1]
        match = re.search(r"(SELECT COUNT\(\*\)) INTO entregaInvalida\s+(FROM .+?);", block, re.S)
        self.assertIsNotNone(match)
        self.query = match.group(1) + " " + match.group(2)
        self.assertIn("IF :entregaInvalida > 0 THEN", block)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE OINV (DocEntry INTEGER, CANCELED TEXT);
            CREATE TABLE ORIN (DocEntry INTEGER, CANCELED TEXT);
            CREATE TABLE RIN1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            INSERT INTO OINV VALUES (1, 'N');
        ''')

    def invalid(self):
        return self.db.execute(self.query, {"notaEntrega": 1}).fetchone()[0]

    def test_active_invoice_without_return_is_eligible(self):
        self.assertEqual(0, self.invalid())

    def test_cancelled_invoice_is_refused(self):
        self.db.execute("UPDATE OINV SET CANCELED = 'Y'")
        self.assertEqual(1, self.invalid())

    def test_any_active_return_for_invoice_is_refused(self):
        self.db.execute("INSERT INTO ORIN VALUES (2, 'N')")
        self.db.executemany("INSERT INTO RIN1 VALUES (2, ?, ?)", [(13, 1), (13, 1)])
        self.assertEqual(1, self.invalid())

    def test_cancelled_returns_and_unrelated_lines_are_ignored(self):
        self.db.executemany("INSERT INTO ORIN VALUES (?, ?)", [(2, 'Y'), (3, 'C'), (4, 'N'), (5, 'N')])
        self.db.executemany("INSERT INTO RIN1 VALUES (?, ?, ?)", [(2, 13, 1), (3, 13, 1), (4, 13, 2), (5, 14, 1)])
        self.assertEqual(0, self.invalid())


if __name__ == "__main__":
    unittest.main()
