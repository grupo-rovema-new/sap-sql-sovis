import re
import sqlite3
import unittest
from pathlib import Path


class Tn7ReturnsTest(unittest.TestCase):
    def setUp(self):
        self.sql = (Path(__file__).resolve().parents[1] / "src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql").read_text()
        self.db = sqlite3.connect(":memory:")
        self.db.executescript('''
            CREATE TABLE ORIN (DocEntry INTEGER, CANCELED TEXT, DocTotal NUMERIC);
            CREATE TABLE RIN1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE RIN21 (DocEntry INTEGER, RefObjType INTEGER, RefDocEntr INTEGER);
        ''')

    def value(self, variable):
        block = self.sql.split("IF :notaEntrega IS NOT NULL THEN", 1)[1]
        match = re.search(r"(SELECT [^;]+?) INTO " + variable + r"\s+(FROM .+?);", block, re.S)
        self.assertIsNotNone(match)
        return self.db.execute(match.group(1) + " " + match.group(2), {"notaEntrega": 1}).fetchone()[0]

    def test_active_return_counted_once_and_cancelled_ignored(self):
        self.db.executemany("INSERT INTO ORIN VALUES (?, ?, ?)", [(1, "N", 40), (2, "Y", 90), (3, "N", 12)])
        self.db.executemany("INSERT INTO RIN1 VALUES (?, ?, ?)", [(1, 13, 1), (1, 13, 1), (2, 13, 1), (3, 13, 2)])
        self.assertEqual(40, self.value("totalDevolvido"))
        self.assertEqual(0, self.value("devolucoesAmbiguas"))
        self.assertIn(":totalApropriado > :totalEntrega - :totalDevolvido + 0.10", self.sql)

    def test_indirect_reference_without_base_is_not_ignored(self):
        self.db.execute("INSERT INTO ORIN VALUES (1, 'N', 30)")
        self.db.execute("INSERT INTO RIN1 VALUES (1, NULL, NULL)")
        self.db.execute("INSERT INTO RIN21 VALUES (1, 13, 1)")
        self.assertEqual(30, self.value("totalDevolvido"))
        self.assertEqual(1, self.value("devolucoesAmbiguas"))

    def test_mixed_base_or_unbased_return_is_ambiguous(self):
        self.db.executemany("INSERT INTO ORIN VALUES (?, ?, ?)", [(1, "N", 40), (2, "N", 30)])
        self.db.executemany("INSERT INTO RIN1 VALUES (?, ?, ?)", [(1, 13, 1), (1, 13, 2), (2, 13, 1), (2, None, None)])
        self.assertEqual(2, self.value("devolucoesAmbiguas"))
        self.assertIn("ELSEIF :devolucoesAmbiguas > 0 THEN", self.sql)


if __name__ == "__main__":
    unittest.main()
