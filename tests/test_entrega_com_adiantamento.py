import re
import sqlite3
import unittest
from pathlib import Path

ENTREGA, PEDIDO, ADIANTAMENTO, ODLN = 1, 50, 900, 30


class DeliveryDrawingAdvanceTest(unittest.TestCase):
    def setUp(self):
        sql = (Path(__file__).resolve().parents[1] / 'src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql').read_text()
        self.block = sql.split('-- Adiantamento abatido na própria nota de entrega', 1)[1].split('-- Cobrança em entrega', 1)[0]
        query = re.search(r'(SELECT COUNT\(\*\)) INTO entregaComAdiantamento\s+(FROM\s.+?);', self.block, re.S)
        self.assertIsNotNone(query)
        self.query = query.group(1) + ' ' + query.group(2)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE OINV (DocEntry INTEGER, CANCELED TEXT, U_venda_futura INTEGER, U_entrega_vf TEXT);
            CREATE TABLE INV1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER, BaseLine INTEGER);
            CREATE TABLE DLN1 (DocEntry INTEGER, LineNum INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE INV9 (DocEntry INTEGER, BaseAbs INTEGER);
            CREATE TABLE ODPI (DocEntry INTEGER, U_venda_futura INTEGER, U_TX_DocTypeRef INTEGER, U_TX_DocEntryRef INTEGER);
        ''')

    def refused(self, canceled='N', contract=318, delivery='1', advance=(318, None, None), draws=True, via_delivery=False):
        self.db.execute('INSERT INTO OINV VALUES (?, ?, ?, ?)', (ENTREGA, canceled, contract, delivery))
        base = (15, ODLN) if via_delivery else (17, PEDIDO)
        self.db.executemany('INSERT INTO INV1 VALUES (?, ?, ?, ?)', [(ENTREGA, *base, 0), (ENTREGA, *base, 1)])
        if via_delivery:
            self.db.executemany('INSERT INTO DLN1 VALUES (?, ?, 17, ?)', [(ODLN, 0, PEDIDO), (ODLN, 1, PEDIDO), (ODLN, 2, PEDIDO + 1)])
        self.db.execute('INSERT INTO ODPI VALUES (?, ?, ?, ?)', (ADIANTAMENTO, *advance))
        if draws:
            self.db.execute('INSERT INTO INV9 VALUES (?, ?)', (ENTREGA, ADIANTAMENTO))
        return self.db.execute(self.query, {'list_of_cols_val_tab_del': ENTREGA}).fetchone()[0] > 0

    def test_delivery_drawing_contract_advance_is_refused(self):
        self.assertTrue(self.refused())

    def test_advance_without_contract_is_refused_too(self):
        self.assertTrue(self.refused(contract=353, advance=(None, None, None)))

    def test_pix_of_another_order_is_refused(self):
        self.assertTrue(self.refused(contract=353, advance=(None, 17, PEDIDO + 1)))

    def test_reference_to_another_document_type_is_not_the_order_pix(self):
        self.assertTrue(self.refused(advance=(None, 23, PEDIDO)))

    def test_paid_pix_of_the_invoiced_order_is_allowed(self):
        self.assertFalse(self.refused(advance=(None, 17, PEDIDO)))

    def test_pix_of_the_origin_order_through_a_delivery(self):
        cases = {
            'origin order PIX': ((None, 17, PEDIDO), False),
            'another order PIX, on a delivery line not invoiced': ((None, 17, PEDIDO + 1), True),
            'contract advance without the order reference': ((318, None, None), True),
            'reference to the delivery number': ((None, 17, ODLN), True),
            'reference to another document type': ((None, 23, PEDIDO), True),
        }
        for name, (advance, expected) in cases.items():
            with self.subTest(name):
                self.db.executescript('DELETE FROM OINV; DELETE FROM INV1; DELETE FROM DLN1; DELETE FROM ODPI; DELETE FROM INV9;')
                self.assertEqual(expected, self.refused(advance=advance, via_delivery=True))

    def test_delivery_without_draw_is_allowed(self):
        self.assertFalse(self.refused(draws=False))

    def test_portal_appropriation_is_allowed(self):
        self.assertFalse(self.refused(delivery='0'))
        self.db.execute('UPDATE OINV SET U_entrega_vf = NULL')
        self.assertEqual(0, self.db.execute(self.query, {'list_of_cols_val_tab_del': ENTREGA}).fetchone()[0])

    def test_normal_sale_is_allowed(self):
        self.assertFalse(self.refused(contract=None, delivery='0', advance=(None, None, None)))

    def test_cancellation_document_is_allowed(self):
        self.assertFalse(self.refused(canceled='C'))

    def test_only_on_add_with_the_agreed_message(self):
        self.assertIn("IF :object_type = '13' AND :transaction_type = 'A' THEN", self.block)
        message = re.search(r"error_message := '([^']+)';", self.block).group(1)
        self.assertEqual('Adiantamento não pode ser usado diretamente pelos documentos', message)


if __name__ == '__main__':
    unittest.main()
