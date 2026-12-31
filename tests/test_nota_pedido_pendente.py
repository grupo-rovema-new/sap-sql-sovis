import re
import sqlite3
import unittest
from pathlib import Path

NOTA, PEDIDO, OUTRO, ENTREGA = 10, 50, 51, 30
MESSAGE = 'O pedido ainda está calculando o ICMS desonerado e fica pendente até o cálculo terminar. Tente de novo depois do cálculo.'


class PendingOrderInvoiceTest(unittest.TestCase):
    """Runs the pending order rule: invoice 10 in SBO_SP_VALIDACAO_FINANCEIRA, delivery 30 in SBO_SP_VALIDACAO_VENDA."""

    def setUp(self):
        root = Path(__file__).resolve().parents[1] / 'src/transactions'
        self.venda = (root / 'SBO_SP_VALIDACAO_VENDA.sql').read_text()
        self.financeira = (root / 'SBO_SP_VALIDACAO_FINANCEIRA.sql').read_text()
        self.query, self.message = self.block(self.financeira, 13, r' AND IFNULL\(:error, 0\) = 0')
        self.delivery_query, self.delivery_message = self.block(self.venda, 15)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE OINV (DocEntry INTEGER, CANCELED TEXT);
            CREATE TABLE INV1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER, BaseLine INTEGER);
            CREATE TABLE ODLN (DocEntry INTEGER, CANCELED TEXT);
            CREATE TABLE DLN1 (DocEntry INTEGER, LineNum INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE ORDR (DocEntry INTEGER, BPLId INTEGER, U_pedido_update TEXT);
        ''')

    def block(self, sql, object_type, guard=''):
        block = re.search(rf"IF :object_type = '{object_type}' AND :transaction_type = 'A'{guard} THEN\s+IF EXISTS \((.+?)\n    \)"
                          r"\s+THEN\s+error := 89;\s+error_message :=\s+'([^']+)';", sql, re.S)
        self.assertIsNotNone(block)
        return block.groups()

    def order(self, entry=PEDIDO, branch=11, pending='1'):
        self.db.execute('INSERT INTO ORDR VALUES (?, ?, ?)', (entry, branch, pending))

    def invoice(self, *lines, canceled='N'):
        self.db.execute('INSERT INTO OINV VALUES (?, ?)', (NOTA, canceled))
        self.db.executemany('INSERT INTO INV1 VALUES (?, ?, ?, ?)', [(NOTA, *line, *(0,) * (3 - len(line))) for line in lines])

    def delivery(self, *lines, canceled='N'):
        self.db.execute('INSERT INTO ODLN VALUES (?, ?)', (ENTREGA, canceled))
        self.db.executemany('INSERT INTO DLN1 VALUES (?, ?, ?, ?)', [(ENTREGA, i, *line) for i, line in enumerate(lines)])

    def refused(self):
        return self.db.execute(self.query, {'list_of_cols_val_tab_del': NOTA}).fetchone() is not None

    def delivery_refused(self):
        return self.db.execute(self.delivery_query, {'list_of_cols_val_tab_del': ENTREGA}).fetchone() is not None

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

    def test_order_delivery_invoice_chain(self):
        self.order()
        self.delivery((17, PEDIDO))
        self.invoice((15, ENTREGA, 0))
        self.assertTrue(self.delivery_refused())
        self.assertTrue(self.refused())
        self.db.execute("UPDATE ORDR SET U_pedido_update = '0'")
        self.assertFalse(self.delivery_refused())
        self.assertFalse(self.refused())

    def test_only_the_invoiced_delivery_line_counts(self):
        self.order(pending='0')
        self.order(OUTRO)
        self.delivery((17, PEDIDO), (17, OUTRO))
        self.invoice((15, ENTREGA, 0))
        self.assertFalse(self.refused())
        self.db.execute('UPDATE INV1 SET BaseLine = 1')
        self.assertTrue(self.refused())

    def test_chain_only_on_branches_that_calculate(self):
        for branch in range(1, 21):
            with self.subTest(branch=branch):
                self.db.executescript('DELETE FROM ORDR; DELETE FROM OINV; DELETE FROM INV1; DELETE FROM ODLN; DELETE FROM DLN1;')
                self.order(branch=branch)
                self.delivery((17, PEDIDO))
                self.invoice((15, ENTREGA, 0))
                self.assertEqual([branch in (2, 4, 11, 17, 18)] * 2, [self.delivery_refused(), self.refused()])

    def test_delivery_of_a_reserve_invoice_or_without_base_is_accepted(self):
        self.order()
        self.delivery((13, PEDIDO), (-1, None))
        self.invoice((15, ENTREGA, 0), (15, ENTREGA, 1))
        self.assertFalse(self.delivery_refused())
        self.assertFalse(self.refused())

    def test_delivery_cancellation_document_is_accepted(self):
        self.order()
        self.delivery((17, PEDIDO), canceled='C')
        self.assertFalse(self.delivery_refused())

    def test_invoice_rule_runs_after_the_procedure_that_resets_the_error(self):
        chain = (Path(__file__).resolve().parents[1] / 'src/transactions/SBO_SP_TransactionNotification.sql').read_text().upper()
        reset, rule = (chain.index(f'CALL SBO_SP_{name}(') for name in ('TRANSACTIONNOTIFICATION_ROVEMA', 'VALIDACAO_FINANCEIRA'))
        self.assertLess(reset, rule)
        self.assertEqual(1, self.venda.count('error := 89;'))

    def test_pix_demand_does_not_replace_the_pending_refusal(self):
        self.assertLess(self.financeira.index('error := 89;'), self.financeira.index('pixPendente ='))
        self.assertIn('IF :qtdPixPendente > 0 AND IFNULL(:error, 0) = 0 THEN', self.financeira)

    def test_message(self):
        self.assertEqual([MESSAGE] * 2, [self.message, self.delivery_message])
        self.assertLessEqual(len(MESSAGE), 200)  # error_message nvarchar(200)
        self.assertIn('calculando o ICMS desonerado', MESSAGE)  # CalculoDesoneradoPedido.recusouPendente


if __name__ == '__main__':
    unittest.main()
