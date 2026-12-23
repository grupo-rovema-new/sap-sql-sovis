import re
import sqlite3
import unittest
from pathlib import Path

VIEWS = Path(__file__).resolve().parents[1] / "src/views/comercial"


class ContractPaymentStatusTest(unittest.TestCase):
    """Runs VW_OP_CONTRATO_VF_BASE for contract 1."""

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript("""
            CREATE TABLE "@AR_CONTRATO_FUTURO" ("DocEntry", "U_orderDocEntry", "U_cardCode", "U_cardName", "U_dataCriacao",
                "U_valorFrete", "U_valorProdutos", "U_status", "U_vendedor", "U_filial");
            CREATE TABLE ORDR ("DocEntry", "DocTotal", "DpmAmnt", "GroupNum", "PeyMethod");
            CREATE TABLE OSLP ("SlpCode", "SlpName");
            CREATE TABLE OBPL ("BPLId", "BPLName");
            CREATE TABLE OCTG ("GroupNum", "PymntGroup");
            CREATE TABLE OPYM ("PayMethCod", "Descript");
            CREATE TABLE ODPI ("DocEntry", "U_venda_futura", "DocStatus", "CANCELED", "DocDueDate");
            CREATE TABLE ORIN ("DocEntry", "U_venda_futura", "SeqCode", "CANCELED");
            CREATE TABLE RIN1 ("DocEntry", "BaseEntry", "BaseType");
            INSERT INTO "@AR_CONTRATO_FUTURO" ("DocEntry", "U_status") VALUES (1, 'aberto');
        """)
        self.db.executescript((VIEWS / "VW_OP_CONTRATO_VF_BASE.sql").read_text().replace("CREATE OR REPLACE VIEW", "CREATE VIEW"))

    def advance(self, entry, status, due="2000-01-01", canceled="N"):
        self.db.execute("INSERT INTO ODPI VALUES (?, 1, ?, ?, ?)", (entry, status, canceled, due))

    def give_back(self, entry, canceled="N"):
        self.db.execute("INSERT INTO ORIN VALUES (?, 1, 1, ?)", (entry + 100, canceled))
        self.db.execute("INSERT INTO RIN1 VALUES (?, ?, 203)", (entry + 100, entry))

    def status(self):
        rows = self.db.execute('SELECT "StatusPagamentoContrato" FROM VW_OP_CONTRATO_VF_BASE').fetchall()
        self.assertEqual(1, len(rows))
        return rows[0][0]

    def test_returned_advance_does_not_hide_the_paid_one(self):
        self.advance(1, "C")
        self.give_back(1)
        self.advance(2, "C")
        self.assertEqual("Pago", self.status())

    def test_contract_without_valid_advance_is_not_paid(self):
        self.assertEqual("Nao Pago", self.status())
        self.advance(1, "C")
        self.give_back(1)
        self.advance(2, "O", canceled="Y")
        self.assertEqual("Nao Pago", self.status())

    def test_open_advance_keeps_the_contract_pending(self):
        self.advance(1, "C")
        self.advance(2, "O", due="2999-01-01")
        self.assertEqual("Nao Pago", self.status())
        self.advance(3, "O")
        self.assertEqual("Vencido", self.status())

    def test_cancelled_credit_note_does_not_return_the_advance(self):
        self.advance(1, "O")
        self.give_back(1, canceled="Y")
        self.assertEqual("Vencido", self.status())


class BillingReturnReferenceTest(unittest.TestCase):
    """Runs each RIN21 join of FATURAMENTO_SUSTENNUTRI with one document of number 50."""

    def joins(self):
        sql = (VIEWS / "FATURAMENTO_SUSTENNUTRI.sql").read_text()
        joins = re.findall(r'LEFT JOIN RIN21 T5 ON\s+(.+?)\nLEFT JOIN', sql, re.S)
        self.assertEqual(3, len(joins))
        return zip(joins, (13, 13, 17))

    def kept(self, join, own_type, reference_type):
        db = sqlite3.connect(":memory:")
        db.execute('CREATE TABLE DOC ("DocNum", "ObjType")')
        db.execute('CREATE TABLE RIN21 ("RefDocNum", "RefObjType")')
        db.execute("INSERT INTO DOC VALUES (50, ?)", (str(own_type),))
        db.execute("INSERT INTO RIN21 VALUES (50, ?)", (str(reference_type),))
        return db.execute(f'SELECT 1 FROM DOC T0 LEFT JOIN RIN21 T5 ON {join} WHERE T5."RefDocNum" IS NULL').fetchone() is not None

    def test_only_a_reference_to_the_same_kind_of_document_removes_the_row(self):
        for join, own_type in self.joins():
            self.assertFalse(self.kept(join, own_type, own_type))
            for other in {13, 15, 17, 203} - {own_type}:
                self.assertTrue(self.kept(join, own_type, other), (own_type, other))


if __name__ == "__main__":
    unittest.main()
