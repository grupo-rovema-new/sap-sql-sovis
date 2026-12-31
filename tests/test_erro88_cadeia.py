import re
import sqlite3
import unittest

from test_recusa_anterior import erasures
from test_valor_negociado_adiantamento import NOTA, RULE, SRC, breaks_the_rule, tolerance

PEDIDO = 50
# Active calls of the main notification in production, exported on 2026-12-29. The repository lacks only the last one,
# which validates purchase invoices (18).
PRODUCTION = ['TRANSACTIONNOTIFICATION_LIBERALI', 'VALIDACAO_VENDA', 'TRANSACTIONNOTIFICATION_ROVEMA',
              'VALIDACAO_BLOQUEIO_PERIODO_CONTABIL', 'VALIDACAO_POR_UTILIZACAO', 'TRANSACTIONNOTIFICATION_KATRID',
              'VALIDACAO_PRODUCAO', 'VALIDACAO_VENDA_FUTURA', 'VALIDACAO_DUPLICIDADE_SEQ_SERIAL_SERIE',
              'VALIDACAO_DESPESA_ADICIONAL', 'VALIDACAO_FINANCEIRA', 'TRANSACTIONNOTIFICATION_AINOS',
              'VALIDACAO_CONTRATO_GUARDACHUVA']
PENDING = re.compile(r"IF :object_type = '13' AND :transaction_type = 'A' AND IFNULL\(:error, 0\) = 0 THEN\s+IF EXISTS \(([^;]+?)\n    \)"
                     r"\s+THEN\s+error := 89;", re.S)
RESET = re.compile(r"IF :object_type = '13' and \(:transaction_type = 'A'or :transaction_type = 'U'\) then\s+"
                   r"SELECT\s+count \(1\) into error(\s+FROM\s+OINV[^;]+);", re.S)


def without_comments(sql):
    return re.sub(r'--[^\n]*|/\*.*?\*/', '', sql, flags=re.S)


def sources():
    files = {}
    for file in (SRC / 'transactions').glob('*.sql'):
        sql = file.read_text(encoding='utf-8-sig')
        name = re.search(r'CREATE\s+(?:OR\s+REPLACE\s+)?PROCEDURE\s+"?(\w+)', without_comments(sql), re.I)
        files[name.group(1).upper().removeprefix('SBO_SP_')] = sql
    return files


class InvoiceChainTest(unittest.TestCase):
    """Adds invoice 10 of order 50 through production's order of calls.

    Runs in sqlite the real queries that matter for the refusal: 88 and 89, wherever they are, and the count that ROVEMA
    writes into error. The other procedures are only checked for not resetting it. AINOS declares its own local error: in
    HOMOLOG, with the same text as production, refusals 7 and 89 of FINANCEIRA reached the user through it.
    """

    def setUp(self):
        self.sql = sources()
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_function('Tolerancia_Arredondamento_Desonerado', 2, tolerance())
        self.db.executescript(f'''
            CREATE TABLE OINV (DocEntry INTEGER, DocTotal REAL, DpmAmnt REAL, TotalExpns REAL, BPLId INTEGER,
                CardCode TEXT, U_pedido_update TEXT, CANCELED TEXT, GroupNum INTEGER);
            CREATE TABLE INV1 (DocEntry INTEGER, Quantity REAL, U_preco_negociado REAL, LineTotal REAL, Usage INTEGER,
                BaseType INTEGER, BaseEntry INTEGER, BaseLine INTEGER);
            CREATE TABLE INV3 (DocEntry INTEGER, ExpnsCode INTEGER, LineTotal REAL, U_frete_negociado REAL);
            CREATE TABLE DLN1 (DocEntry INTEGER, LineNum INTEGER, BaseType INTEGER, BaseEntry INTEGER);
            CREATE TABLE ORDR (DocEntry INTEGER, BPLId INTEGER, U_pedido_update TEXT);
            CREATE TABLE OCRD (CardCode TEXT, U_fazer_fluxo_prazo TEXT);
            CREATE TABLE OUSG (ID INTEGER, FreeChrgBP TEXT);
            CREATE TABLE OBPL (DflCust TEXT, Disabled TEXT);
            INSERT INTO OUSG VALUES (9, 'N');
            INSERT INTO OCRD VALUES ('C1', '0');
            INSERT INTO ORDR VALUES ({PEDIDO}, 2, '0');
            INSERT INTO INV1 VALUES ({NOTA}, 10, 100, 1200, 9, 17, {PEDIDO}, 0);
        ''')

    def invoice(self, total, draw=0, canceled='N'):
        """The negotiated value is always 1000."""
        self.db.execute('DELETE FROM OINV')
        self.db.execute("INSERT INTO OINV VALUES (?, ?, ?, 0, 2, 'C1', '0', ?, 1)", (NOTA, total, draw, canceled))

    def run_procedure(self, name, error, event):
        sql = self.sql.get(name, '')
        key = {'list_of_cols_val_tab_del': NOTA}
        if (reset := RESET.search(sql)) and event in 'AU':
            error = 666 if self.db.execute('SELECT COUNT(1)' + reset.group(1), key).fetchone()[0] else 0
        if (pending := PENDING.search(sql)) and event == 'A' and not error and self.db.execute(pending.group(1), key).fetchone():
            error = 89
        if (rule := RULE.search(sql)) and event == 'A' and not (rule.group(1) and error) \
                and breaks_the_rule(self.db, rule.group(2) + rule.group(3)):
            error = 88
        return error

    def chain(self, event='A', earlier=None):
        """earlier: (procedure, error) refused by another rule of that procedure."""
        error = 0
        for name in PRODUCTION:
            error = self.run_procedure(name, error, event)
            if earlier and earlier[0] == name:
                error = earlier[1]
        return error

    def test_repository_calls_in_production_order(self):
        calls = re.findall(r'\bCALL\s+SBO_SP_(\w+)\s*\(', without_comments(self.sql['TRANSACTIONNOTIFICATION']), re.I)
        self.assertEqual(PRODUCTION[:-1], [c.upper() for c in calls])
        self.assertLessEqual({'VALIDACAO_VENDA', 'TRANSACTIONNOTIFICATION_ROVEMA', 'VALIDACAO_FINANCEIRA',
                              'TRANSACTIONNOTIFICATION_AINOS'}, set(self.sql))
        self.assertIsNotNone(RESET.search(self.sql['TRANSACTIONNOTIFICATION_ROVEMA']))

    def test_divergent_new_invoice_is_refused(self):
        for total, draw in ((990, 0), (0, 990), (400, 500), (1010, 0)):
            with self.subTest(total=total, draw=draw):
                self.invoice(total, draw)
                self.assertEqual(88, self.chain())

    def test_right_invoice_is_accepted(self):
        for total, draw in ((1000, 0), (1000, None), (0, 1000), (400, 600), (1000.05, 0)):
            with self.subTest(total=total, draw=draw):
                self.invoice(total, draw)
                self.assertEqual(0, self.chain())

    def test_old_invoice_can_be_changed_and_cancelled(self):
        self.invoice(990)
        for event in 'UCL':
            with self.subTest(event=event):
                self.assertEqual(0, self.chain(event))
        self.invoice(990, canceled='C')
        self.assertEqual(0, self.chain())

    def test_rule_in_venda_would_be_erased(self):
        """The defect in production: the same rule, run before ROVEMA, accepts the invoice."""
        financeira = self.sql['VALIDACAO_FINANCEIRA']
        rule = RULE.search(financeira)
        self.sql['VALIDACAO_FINANCEIRA'] = financeira.replace(rule.group(0), '')
        self.sql['VALIDACAO_VENDA'] += rule.group(0)
        self.invoice(990)
        self.assertEqual(88, self.run_procedure('VALIDACAO_VENDA', 0, 'A'))
        self.assertEqual(0, self.chain())

    def test_rule_is_evaluated_once(self):
        self.assertEqual(['VALIDACAO_FINANCEIRA'], [name for name, sql in self.sql.items() if RULE.search(sql)])
        self.assertEqual(1, self.sql['VALIDACAO_VENDA'].count('error := 88;'))  # order
        self.assertNotIn('"OINV"', self.sql['VALIDACAO_VENDA'])

    def test_earlier_refusal_keeps_priority(self):
        self.invoice(990)
        for earlier in (('VALIDACAO_VENDA_FUTURA', 7), ('TRANSACTIONNOTIFICATION_ROVEMA', 666)):
            with self.subTest(earlier=earlier):
                self.assertEqual(earlier[1], self.chain(earlier=earlier))

    def test_pending_order_comes_first_and_pix_last(self):
        self.invoice(990)
        self.db.execute("UPDATE ORDR SET U_pedido_update = '1'")
        self.assertEqual(89, self.chain())
        sql = self.sql['VALIDACAO_FINANCEIRA']
        self.assertLess(sql.index('error := 89;'), sql.index('error := 88;'))
        self.assertLess(sql.index('error := 88;'), sql.index('pixPendente ='))

    def test_nothing_after_financeira_resets_the_error(self):
        for name in PRODUCTION[PRODUCTION.index('VALIDACAO_FINANCEIRA'):-1]:
            with self.subTest(name):
                self.assertEqual({'zera': 1} if name.endswith('AINOS') else {}, erasures(self.sql[name]))
        # AINOS resets the error it declares itself, not the parameter: if the declaration goes, the reset reaches the refusal
        self.assertRegex(without_comments(self.sql['TRANSACTIONNOTIFICATION_AINOS']), r'\bAS\s+error INT;')
        main = self.sql['TRANSACTIONNOTIFICATION']
        self.assertEqual({}, erasures(main[main.index('CALL SBO_SP_VALIDACAO_FINANCEIRA'):]))


if __name__ == '__main__':
    unittest.main()
