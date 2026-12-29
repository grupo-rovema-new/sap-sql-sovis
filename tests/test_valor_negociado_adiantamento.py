import re
import sqlite3
import unittest
from pathlib import Path

NOTA = 10


SRC = Path(__file__).resolve().parents[1] / 'src'
RULE = re.compile(r"IF :object_type = '13' AND :transaction_type = 'A'( AND IFNULL\(:error, 0\) = 0)? THEN\s+(SELECT[^;]+?)\n    INTO\n"
                  r"[^;]+?(\n    FROM \"OINV\"[^;]+?);\s+IF valorNegociado IS NOT NULL\s+AND ABS\(ROUND\(valorNegociado, 2\)"
                  r" - ROUND\(totalDocumento, 2\)\) > :toleranciaResiduo\s+THEN\s+error := 88;", re.S)


def tolerance():
    function = (SRC / 'functions/teolerancia_arredondamento_desonerado.sql').read_text()
    body = re.search(r'tolerancia := (.+?);', function, re.S).group(1)
    base, per_unit, per_line = (float(n) for n in re.findall(r'\d+\.\d+', body))
    return lambda quantity, lines: base + per_unit * (quantity or 0) + per_line * lines


def breaks_the_rule(db, query):
    expected, found, allowed = db.execute(query, {'list_of_cols_val_tab_del': NOTA}).fetchone()
    return expected is not None and abs(round(expected, 2) - round(found, 2)) > allowed


class NegotiatedValueTest(unittest.TestCase):
    """Runs the negotiated value query of SBO_SP_VALIDACAO_FINANCEIRA for invoice 10."""

    def setUp(self):
        block = RULE.search((SRC / 'transactions/SBO_SP_VALIDACAO_FINANCEIRA.sql').read_text())
        self.assertIsNotNone(block)
        self.query = block.group(2) + block.group(3)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_function('Tolerancia_Arredondamento_Desonerado', 2, tolerance())
        self.db.executescript('''
            CREATE TABLE OINV (DocEntry INTEGER, DocTotal REAL, DpmAmnt REAL, TotalExpns REAL, BPLId INTEGER,
                CardCode TEXT, U_pedido_update TEXT, CANCELED TEXT);
            CREATE TABLE INV1 (DocEntry INTEGER, Quantity REAL, U_preco_negociado REAL, LineTotal REAL, Usage INTEGER);
            CREATE TABLE INV3 (DocEntry INTEGER, ExpnsCode INTEGER, LineTotal REAL, U_frete_negociado REAL);
            CREATE TABLE OUSG (ID INTEGER, FreeChrgBP TEXT);
            CREATE TABLE OBPL (DflCust TEXT, Disabled TEXT);
            INSERT INTO OUSG VALUES (9, 'N');
        ''')

    def refused(self, total, draw, *lines, freight=0, pending='0', canceled='N'):
        """lines: (quantity, negotiated price)."""
        self.db.executescript('DELETE FROM OINV; DELETE FROM INV1; DELETE FROM INV3;')
        self.db.execute("INSERT INTO OINV VALUES (?, ?, ?, ?, 2, 'C1', ?, ?)", (NOTA, total, draw, freight, pending, canceled))
        # LineTotal carries the exempted ICMS, so it is not the negotiated value
        self.db.executemany('INSERT INTO INV1 VALUES (?, ?, ?, ?, 9)',
                            [(NOTA, q, price, q * price * 1.2) for q, price in lines])
        if freight:
            self.db.execute('INSERT INTO INV3 VALUES (?, 1, ?, ?)', (NOTA, freight, freight))
        return breaks_the_rule(self.db, self.query)

    def test_invoice_fully_paid_by_the_advance(self):
        self.assertFalse(self.refused(0, 2890.54, (20, 144.527)))

    def test_with_freight(self):
        self.assertFalse(self.refused(0, 3790.02, (26, 123.65444), freight=575))

    def test_several_lines(self):
        self.assertFalse(self.refused(0, 1300, (10, 50), (4, 200), freight=0))

    def test_partial_draw(self):
        self.assertFalse(self.refused(400, 600, (10, 100)))

    def test_without_advance(self):
        self.assertFalse(self.refused(1000, 0, (10, 100)))
        self.assertFalse(self.refused(1000, None, (10, 100)))

    def test_real_divergence_is_still_refused(self):
        self.assertTrue(self.refused(990, 0, (10, 100)))
        self.assertTrue(self.refused(0, 990, (10, 100)))
        self.assertTrue(self.refused(1000, 100, (10, 100)))

    def test_tolerance_is_the_same_with_and_without_advance(self):
        # 10 units, 1 line: 0.05 + 0.001 + 0.02 = 0.071
        for total, draw in ((1000.07, 0), (0, 1000.07)):
            self.assertFalse(self.refused(total, draw, (10, 100)))
        for total, draw in ((1000.08, 0), (0, 1000.08)):
            self.assertTrue(self.refused(total, draw, (10, 100)))

    def test_cancellation_document_of_an_old_invoice_is_accepted(self):
        self.assertTrue(self.refused(990, 0, (10, 100)))
        self.assertFalse(self.refused(990, 0, (10, 100), canceled='C'))

    def test_pending_calculation_is_still_skipped(self):
        self.assertFalse(self.refused(0, 0, (10, 100), pending='1'))

    def test_same_formula_as_the_order_rule(self):
        """The order rule stays in SBO_SP_VALIDACAO_VENDA: only the tables, the advance and the cancellation filter differ."""
        order = re.search(r"IF :object_type = '17' AND :transaction_type IN \('A','U'\) THEN\s+(SELECT[^;]+?)\n    INTO\n[^;]+?"
                          r"(\n    FROM \"ORDR\"[^;]+?);", (SRC / 'transactions/SBO_SP_VALIDACAO_VENDA.sql').read_text(), re.S)
        invoice = self.query.replace('cab."DocTotal" + COALESCE(cab."DpmAmnt", 0)', 'cab."DocTotal"')
        invoice = invoice.replace("""      AND cab."CANCELED" <> 'C'\n""", '')
        for table, other in (('OINV', 'ORDR'), ('INV1', 'RDR1'), ('INV3', 'RDR3')):
            invoice = invoice.replace(table, other)
        self.assertEqual(order.group(1) + order.group(2), invoice)


if __name__ == '__main__':
    unittest.main()
