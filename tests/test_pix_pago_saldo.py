import re
import sqlite3
import unittest
from pathlib import Path

NOTA, PEDIDO, PIX = 10, 50, 900


class PaidPixBalanceTest(unittest.TestCase):
    """Runs the paid PIX query of SBO_SP_VALIDACAO_FINANCEIRA for invoice 10 (total 100) of order 50, PIX of 100."""

    def setUp(self):
        sql = (Path(__file__).resolve().parents[1] / 'src/transactions/SBO_SP_VALIDACAO_FINANCEIRA.sql').read_text()
        query = re.search(r'pixPendente =\s+(SELECT.+?);', sql, re.S)
        self.assertIsNotNone(query)
        self.sql = sql
        self.query = query.group(1).replace(':pedidosDaNota', 'PEDIDOS')
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_function('LEAST', 2, lambda a, b: None if a is None or b is None else min(a, b))
        self.db.executescript(f'''
            CREATE TABLE PEDIDOS (Pedido INTEGER);
            CREATE TABLE ODPI (DocEntry INTEGER, DocNum INTEGER, DocTotal NUMERIC, DocStatus TEXT, CANCELED TEXT,
                               U_TX_DocTypeRef INTEGER, U_TX_DocEntryRef INTEGER);
            CREATE TABLE OINV (DocEntry INTEGER, CANCELED TEXT, DocTotal NUMERIC);
            CREATE TABLE INV9 (DocEntry INTEGER, BaseAbs INTEGER, DrawnSum NUMERIC);
            CREATE TABLE ORIN (DocEntry INTEGER, CANCELED TEXT);
            CREATE TABLE RIN1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE RIN9 (DocEntry INTEGER, BaseAbs INTEGER, DrawnSum NUMERIC);
            INSERT INTO PEDIDOS VALUES ({PEDIDO});
            INSERT INTO ODPI VALUES ({PIX}, 5150, 100, 'C', 'N', 17, {PEDIDO});
            INSERT INTO OINV VALUES ({NOTA}, 'N', 100);
        ''')

    def total(self, value):
        self.db.execute('UPDATE OINV SET DocTotal = ? WHERE DocEntry = ?', (value, NOTA))

    def second_pix(self, value):
        self.db.execute("INSERT INTO ODPI VALUES (?, 5151, ?, 'C', 'N', 17, ?)", (PIX + 1, value, PEDIDO))

    def draw(self, invoice, value, canceled='N', advance=PIX):
        """SAP takes the drawn value off DocTotal."""
        if invoice != NOTA:
            self.db.execute('INSERT INTO OINV VALUES (?, ?, 0)', (invoice, canceled))
        else:
            self.db.execute('UPDATE OINV SET DocTotal = ROUND(DocTotal - ?, 2) WHERE DocEntry = ?', (value, NOTA))
        self.db.execute('INSERT INTO INV9 VALUES (?, ?, ?)', (invoice, advance, value))

    def give_back(self, credit_note, value, canceled='N', advance=PIX):
        self.db.execute('INSERT INTO ORIN VALUES (?, ?)', (credit_note, canceled))
        self.db.execute('INSERT INTO RIN1 VALUES (?, 13, 11)', (credit_note,))
        self.db.execute('INSERT INTO RIN9 VALUES (?, ?, ?)', (credit_note, advance, value))

    def pending(self):
        return [round(required, 2) for _, required in self.db.execute(self.query, {'list_of_cols_val_tab_del': NOTA})]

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

    def test_order_138180_invoice_smaller_than_the_pix(self):
        self.db.execute('UPDATE ODPI SET DocTotal = 6757.73')
        self.draw(11, 6757.73)
        self.give_back(20, 6757.73)
        self.total(3790.02)
        self.assertEqual([3790.02], self.pending())
        for value, accepted in ((3790.02, True), (3000, False), (6757.73, False)):
            with self.subTest(value=value):
                self.db.execute('DELETE FROM INV9 WHERE DocEntry = ?', (NOTA,))
                self.total(3790.02)
                self.draw(NOTA, value)
                self.assertEqual([] if accepted else [3790.02], self.pending())

    def test_invoice_bigger_than_the_pix_uses_the_whole_balance(self):
        self.total(150)
        self.draw(NOTA, 60)
        self.assertEqual([100], self.pending())
        self.draw(NOTA, 40)
        self.assertEqual([], self.pending())

    def test_two_pix_are_limited_together_by_the_invoice(self):
        self.second_pix(100)
        self.total(150)
        self.assertEqual([150], self.pending())
        self.draw(NOTA, 100)
        self.assertEqual([150], self.pending())
        self.draw(NOTA, 50, advance=PIX + 1)
        self.assertEqual([], self.pending())

    def test_two_pix_smaller_than_the_invoice_are_both_used(self):
        self.second_pix(100)
        self.total(500)
        self.draw(NOTA, 100)
        self.assertEqual([200], self.pending())
        self.assertEqual(5151, self.db.execute(self.query, {'list_of_cols_val_tab_del': NOTA}).fetchone()[0])
        self.draw(NOTA, 100, advance=PIX + 1)
        self.assertEqual([], self.pending())

    def test_invoice_already_paid_by_another_advance(self):
        self.draw(NOTA, 100, advance=PIX + 50)
        self.assertEqual([], self.pending())

    def test_partial_draw_that_leaves_nothing_to_collect_is_accepted(self):
        self.total(60)
        self.draw(NOTA, 60)
        self.assertEqual([], self.pending())

    def test_collectible_amount_must_exceed_the_one_cent_tolerance(self):
        self.total(0.01)
        self.assertEqual([], self.pending())
        self.total(0.02)
        self.assertEqual([0.02], self.pending())

    def test_message_keeps_the_exact_contract_for_the_backend_pix_retry(self):
        expected = (
            "error := 7; error_message := "
            "'Pedido com PIX pago: a nota tem que usar o adiantamento ' || TO_NVARCHAR(:pixDocNum) || "
            "', no total de R$ ' || REPLACE(TO_NVARCHAR(CAST(ROUND(:pixExigido, 2) AS DECIMAL(19,2))), '.', ',') || "
            "' (o menor entre o saldo dos PIX do pedido e o total da nota).';"
        )
        self.assertIn(expected, ' '.join(self.sql.split()))


if __name__ == '__main__':
    unittest.main()
