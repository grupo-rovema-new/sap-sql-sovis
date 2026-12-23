import re
import sqlite3
import unittest
from pathlib import Path


class Tn7ReservationsTest(unittest.TestCase):
    """Runs the balance query of the TN 7 on object 23: contract 1 has 100 of item A."""

    def setUp(self):
        sql = (Path(__file__).resolve().parents[1] / "src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql").read_text()
        match = re.search(r"IF EXISTS \(\s*(WITH\s+CONTRATO AS.+?< 0)\s*\) THEN", sql, re.S)
        self.assertIsNotNone(match)
        self.query = match.group(1)
        self.db = sqlite3.connect(":memory:")
        self.db.execute('CREATE TABLE "@AR_CF_LINHA" ("DocEntry" INTEGER, "U_itemCode" TEXT, "U_quantity" NUMERIC)')
        self.db.execute("INSERT INTO \"@AR_CF_LINHA\" VALUES (1, 'A', 100)")
        for header, line in (("OQUT", "QUT1"), ("ORDR", "RDR1"), ("OINV", "INV1"), ("ORIN", "RIN1")):
            self.db.execute(f'CREATE TABLE {header} ("DocEntry" INTEGER, "U_venda_futura" INTEGER, "DocStatus" TEXT, "CANCELED" TEXT)')
            self.db.execute(f'CREATE TABLE {line} ("DocEntry" INTEGER, "ItemCode" TEXT, "Quantity" NUMERIC, "OpenQty" NUMERIC, "LineStatus" TEXT)')

    def add(self, header, line, entry, quantity, open_qty, line_status="O"):
        self.db.execute(f"INSERT INTO {header} VALUES (?, 1, 'O', 'N')", (entry,))
        self.db.execute(f"INSERT INTO {line} VALUES (?, 'A', ?, ?, ?)", (entry, quantity, open_qty, line_status))

    def refused(self, entry, transaction="A"):
        return self.db.execute(self.query, {
            "v_contract_docentry": 1, "v_item_code": "A", "list_of_cols_val_tab_del": entry, "transaction_type": transaction,
        }).fetchone() is not None

    def test_partially_invoiced_order_is_not_counted_twice(self):
        self.add("ORDR", "RDR1", 1, 60, 20)
        self.add("OINV", "INV1", 2, 40, 40)
        self.add("OQUT", "QUT1", 3, 40, 40)
        self.assertFalse(self.refused(3))
        self.add("OQUT", "QUT1", 4, 1, 1)
        self.assertTrue(self.refused(4))

    def test_partially_converted_quotation_is_not_counted_twice(self):
        self.add("OQUT", "QUT1", 1, 60, 20)
        self.add("ORDR", "RDR1", 2, 40, 40)
        self.add("OQUT", "QUT1", 3, 40, 40)
        self.assertFalse(self.refused(3))
        self.assertFalse(self.refused(1, "U"))
        self.add("OQUT", "QUT1", 4, 1, 1)
        self.assertTrue(self.refused(4))

    def test_closed_line_does_not_reserve(self):
        self.add("ORDR", "RDR1", 1, 60, 60, "C")
        self.add("OQUT", "QUT1", 2, 100, 100)
        self.assertFalse(self.refused(2))

    def test_quotation_being_added_counts_whole_even_without_open_quantity(self):
        for open_qty in (0, None):
            self.db.execute("DELETE FROM OQUT")
            self.db.execute("DELETE FROM QUT1")
            self.add("OQUT", "QUT1", 1, 101, open_qty)
            self.assertTrue(self.refused(1))


if __name__ == "__main__":
    unittest.main()
