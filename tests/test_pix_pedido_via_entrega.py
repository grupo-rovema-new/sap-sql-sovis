import re
import sqlite3
import unittest
from pathlib import Path

NOTA, ENTREGA, PEDIDO, PIX, CONTRATO = 10, 30, 50, 900, 318
SRC = Path(__file__).resolve().parents[1] / 'src/transactions'


class OrderPixThroughDeliveryTest(unittest.TestCase):
    """FINANCEIRA and VENDA_FUTURA together, for contract invoice 10 made from delivery 30 of order 50 (PIX 900)."""

    def setUp(self):
        financeira = (SRC / 'SBO_SP_VALIDACAO_FINANCEIRA.sql').read_text()
        venda_futura = (SRC / 'SBO_SP_VALIDACAO_VENDA_FUTURA.sql').read_text()
        orders = re.search(r'pedidosDaNota =\s+(SELECT.+?);', financeira, re.S).group(1)
        pending = re.search(r'pixPendente =\s+(SELECT.+?);', financeira, re.S).group(1)
        self.financeira = pending.replace(':pedidosDaNota', f'({orders})')
        draw = re.search(r'(SELECT COUNT\(\*\)) INTO entregaComAdiantamento\s+(FROM\s.+?);', venda_futura, re.S)
        self.venda_futura = ' '.join(draw.groups())
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_function('LEAST', 2, min)
        self.db.executescript(f'''
            CREATE TABLE OINV (DocEntry INTEGER, CANCELED TEXT, DocTotal NUMERIC, U_venda_futura INTEGER, U_entrega_vf TEXT);
            CREATE TABLE INV1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER, BaseLine INTEGER);
            CREATE TABLE DLN1 (DocEntry INTEGER, LineNum INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE INV9 (DocEntry INTEGER, BaseAbs INTEGER, DrawnSum NUMERIC);
            CREATE TABLE ODPI (DocEntry INTEGER, DocNum INTEGER, DocTotal NUMERIC, DocStatus TEXT, CANCELED TEXT,
                               U_TX_DocTypeRef INTEGER, U_TX_DocEntryRef INTEGER, U_venda_futura INTEGER);
            CREATE TABLE ORIN (DocEntry INTEGER, CANCELED TEXT);
            CREATE TABLE RIN1 (DocEntry INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE RIN9 (DocEntry INTEGER, BaseAbs INTEGER, DrawnSum NUMERIC);
            INSERT INTO OINV VALUES ({NOTA}, 'N', 100, {CONTRATO}, '1');
            INSERT INTO INV1 VALUES ({NOTA}, 15, {ENTREGA}, 0);
            INSERT INTO DLN1 VALUES ({ENTREGA}, 0, 17, {PEDIDO});
            INSERT INTO ODPI VALUES ({PIX}, 5150, 100, 'C', 'N', 17, {PEDIDO}, NULL);
            INSERT INTO ODPI VALUES ({PIX + 1}, 5151, 100, 'C', 'N', 17, {PEDIDO + 1}, NULL);
            INSERT INTO ODPI VALUES ({PIX + 2}, 5152, 100, 'C', 'N', NULL, NULL, {CONTRATO});
        ''')

    def draw(self, advance):
        self.db.execute('DELETE FROM INV9')
        self.db.execute('INSERT INTO INV9 VALUES (?, ?, 100)', (NOTA, advance))
        self.db.execute('UPDATE OINV SET DocTotal = 0')

    def refusals(self):
        """(PIX that FINANCEIRA demands, VENDA_FUTURA refuses the draw)"""
        key = {'list_of_cols_val_tab_del': NOTA}
        return ([number for number, _ in self.db.execute(self.financeira, key)],
                self.db.execute(self.venda_futura, key).fetchone()[0] > 0)

    def test_the_origin_order_pix_is_demanded_and_then_accepted_by_both(self):
        self.assertEqual(([5150], False), self.refusals())
        self.draw(PIX)
        self.assertEqual(([], False), self.refusals())

    def test_another_order_pix_or_the_contract_advance_is_still_refused(self):
        for advance in (PIX + 1, PIX + 2):
            with self.subTest(advance):
                self.draw(advance)
                self.assertTrue(self.refusals()[1])


if __name__ == '__main__':
    unittest.main()
