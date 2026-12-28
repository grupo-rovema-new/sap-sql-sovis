import re
import sqlite3
import unittest
from pathlib import Path

REPORTS = Path(__file__).resolve().parents[1] / "src/views/venda-futura"


def first_query(name):
    """First statement of the report, with the HANA-only syntax replaced for SQLite."""
    sql = re.sub(r"--.*", "", (REPORTS / f"{name}.sql").read_text()).split(";")[0]
    sql = sql.replace(", ROUND_HALF_DOWN", "").replace("FROM DUMMY", "")
    return re.sub(r"STRING_AGG\(.+?\)\s+AS \"Devolucoes\"", "'' AS \"Devolucoes\"", sql, flags=re.S)


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.create_function("TO_NVARCHAR", -1, lambda *a: None if a[0] is None else str(a[0]))
        self.db.executescript("""
            CREATE TABLE "@AR_CONTRATO_FUTURO" ("DocEntry", "DocNum", "U_valorFrete", "U_status");
            CREATE TABLE "@AR_CF_LINHA" ("DocEntry", "U_quantity", "U_precoNegociado");
            CREATE TABLE OINV ("DocEntry", "DocNum", "Serial", "DocDate", "CreateDate", "CreateTS", "CANCELED", "DocTotal" REAL,
                "U_venda_futura" TEXT, "U_entrega_vf", "U_vf_estornada", "CardCode", "CardName", "BPLId", "SlpCode");
            CREATE TABLE ORIN ("DocEntry", "DocNum", "Serial", "DocDate", "CreateDate", "CreateTS", "CANCELED", "DocTotal" REAL,
                "U_venda_futura" TEXT, "U_entrega_vf", "SeqCode");
            CREATE TABLE INV1 ("DocEntry", "LineNum", "Quantity" REAL, "U_preco_negociado" REAL, "PriceBefDi" REAL, "LineTotal" REAL);
            CREATE TABLE RIN1 ("DocEntry", "BaseType", "BaseEntry", "BaseLine", "Quantity" REAL, "U_preco_negociado" REAL,
                "PriceBefDi" REAL, "LineTotal" REAL, "Usage", "ItemCode");
            CREATE TABLE INV3 ("DocEntry", "ExpnsCode", "LineTotal" REAL, "U_frete_negociado" REAL);
            CREATE TABLE RIN3 ("DocEntry", "ExpnsCode", "LineTotal" REAL, "U_frete_negociado" REAL);
            CREATE TABLE ODPI ("DocEntry", "CANCELED", "U_TX_DocEntryRef", "DocTotal" REAL, "Comments", "JrnlMemo");
            CREATE TABLE OBPL ("BPLId", "BPLName");
            CREATE TABLE OSLP ("SlpCode", "SlpName");
        """)

    def insert(self, table, **values):
        columns = ", ".join(f'"{c}"' for c in values)
        self.db.execute(f'INSERT INTO "{table}" ({columns}) VALUES ({", ".join("?" * len(values))})', tuple(values.values()))

    def contract(self, freight, *lines):
        self.insert("@AR_CONTRATO_FUTURO", DocEntry=161, DocNum=161, U_valorFrete=freight, U_status="aberto")
        for quantity, price in lines:
            self.insert("@AR_CF_LINHA", DocEntry=161, U_quantity=quantity, U_precoNegociado=price)

    def invoice(self, entry, lines, freight=0, expense=None, canceled="N", date="2026-10-01"):
        self.insert("OINV", DocEntry=entry, DocNum=entry, DocDate=date, CreateDate=date, CreateTS=entry, CANCELED=canceled,
                    DocTotal=sum(q * p for q, p in lines) + freight, U_venda_futura="161", U_entrega_vf="1")
        for line, (quantity, price) in enumerate(lines):
            self.insert("INV1", DocEntry=entry, LineNum=line, Quantity=quantity, U_preco_negociado=price, LineTotal=quantity * price)
        self.insert("INV3", DocEntry=entry, ExpnsCode=1, LineTotal=expense or freight, U_frete_negociado=freight if expense else None)

    def give_back(self, entry, lines, freight=0, total=None, date="2026-10-01", base_type=13):
        """Lines are (invoice, line, quantity, price)."""
        self.insert("ORIN", DocEntry=entry, DocNum=entry, DocDate=date, CreateDate=date, CreateTS=entry, CANCELED="N",
                    DocTotal=sum(q * p for _, _, q, p in lines) + freight if total is None else total, U_venda_futura="161")
        for invoice, line, quantity, price in lines:
            self.insert("RIN1", DocEntry=entry, BaseType=base_type, BaseEntry=invoice, BaseLine=line, Quantity=quantity,
                        U_preco_negociado=price, LineTotal=quantity * price)
        self.insert("RIN3", DocEntry=entry, ExpnsCode=1, LineTotal=freight)

    def credit(self, entry, returned, total):
        self.insert("ODPI", DocEntry=entry, CANCELED="N", U_TX_DocEntryRef=returned, DocTotal=total,
                    Comments="Reconhecimento de adiantamento de devolucao da VF [161]")


class FreightDivergenceTest(ReportTest):
    def rows(self):
        sql = first_query("divergencia de faturamento por entrega")
        return {row["Documento"]: row for row in self.db.execute(sql)}

    def check(self, document, expected, situation):
        row = self.rows()[document]
        self.assertEqual((expected, situation), (row["FreteEsperado"], row["SituacaoFrete"]))

    def test_freight_follows_quantity_not_value(self):
        self.contract(100, (5, 1000), (5, 10))
        self.invoice(1, [(5, 10)], freight=50)
        self.check(1, 50, "OK")

    def test_next_delivery_absorbs_the_previous_deviation(self):
        self.contract(100, (10, 10))
        self.invoice(1, [(5, 10)], freight=60)
        self.invoice(2, [(5, 10)], freight=40)
        self.check(1, 50, "DIVERGENTE")
        self.check(2, 40, "OK")

    def test_no_freight_left_expects_zero(self):
        self.contract(100, (10, 10))
        self.invoice(1, [(5, 10)], freight=100)
        self.invoice(2, [(5, 10)], freight=0)
        self.check(2, 0, "OK")

    def test_return_gives_back_the_freight_of_its_invoice(self):
        self.contract(100, (10, 10))
        self.invoice(1, [(5, 10)], freight=60)
        self.give_back(2, [(1, 0, 5, 10)], freight=60)
        self.invoice(3, [(10, 10)], freight=100)
        self.check(2, -60, "OK")
        self.check(3, 100, "OK")

    def test_cancelled_invoice_counts_only_until_its_cancellation(self):
        self.contract(100, (10, 10))
        self.invoice(1, [(5, 10)], freight=60, canceled="Y")
        self.invoice(2, [(2, 10)], freight=16)
        self.invoice(3, [(5, 10)], freight=60, canceled="C")
        self.invoice(4, [(8, 10)], freight=84)
        self.assertEqual({2, 4}, set(self.rows()))
        self.check(2, 16, "OK")
        self.check(4, 84, "OK")

    def test_returned_advance_is_not_a_delivery(self):
        self.contract(100, (10, 10))
        self.give_back(1, [(9, 0, 500, 1)], base_type=203)
        self.invoice(2, [(10, 10)], freight=100)
        self.assertEqual({2}, set(self.rows()))
        self.check(2, 100, "OK")

    def test_negotiated_freight_replaces_the_increased_expense(self):
        self.contract(450, (10, 10))
        self.invoice(1, [(10, 10)], freight=450, expense=555.56)
        self.check(1, 450, "OK")
        self.assertEqual(0, self.rows()[1]["DiferencaProdutos"])

    def test_old_invoice_and_return_without_base_are_not_called_divergent(self):
        self.contract(100, (10, 10))
        self.invoice(1, [(5, 10)], freight=30, date="2026-08-01")
        self.give_back(2, [(None, None, 5, 10)], freight=30, base_type=-1)
        self.check(1, 50, "ANTERIOR A REGRA ATUAL")
        self.check(2, None, "SEM NOTA BASE")


class DuplicatedReturnTest(ReportTest):
    def setUp(self):
        super().setUp()
        self.contract(0, (20, 10))
        self.invoice(1, [(10, 10), (10, 10)])

    def diagnosis(self):
        rows = self.db.execute(first_query("devolucao duplicada por nota")).fetchall()
        return {row["NotaDocNum"]: row["Diagnostico"] for row in rows}

    def test_partial_returns_with_one_credit_each_are_not_duplicated(self):
        self.give_back(2, [(1, 0, 4, 10)])
        self.give_back(3, [(1, 0, 6, 10)])
        self.credit(8, 2, 40)
        self.credit(9, 3, 60)
        self.assertTrue(self.diagnosis()[1].startswith("CONFERIR"))

    def test_value_above_the_invoice_is_duplicated_beyond_rounding(self):
        self.give_back(2, [(1, 0, 10, 10)])
        self.give_back(3, [(1, 1, 10, 10)], total=100.10)
        self.assertTrue(self.diagnosis()[1].startswith("CONFERIR"))
        self.db.execute('UPDATE ORIN SET "DocTotal" = 100.11 WHERE "DocEntry" = 3')
        self.assertIn("acima do valor", self.diagnosis()[1])

    def test_quantity_above_one_line_is_duplicated_even_within_the_value(self):
        self.give_back(2, [(1, 0, 6, 10)])
        self.give_back(3, [(1, 0, 6, 10)])
        self.assertIn("acima da quantidade", self.diagnosis()[1])

    def test_two_credits_for_the_same_return_are_duplicated(self):
        self.give_back(2, [(1, 0, 4, 10)])
        self.give_back(3, [(1, 0, 6, 10)])
        self.credit(8, 2, 40)
        self.credit(9, 2, 40)
        self.assertIn("mais de um adiantamento", self.diagnosis()[1])

    def test_single_return_is_listed_only_with_two_credits(self):
        self.give_back(2, [(1, 0, 4, 10)])
        self.credit(8, 2, 40)
        self.assertEqual({}, self.diagnosis())
        self.credit(9, 2, 40)
        self.assertIn("mais de um adiantamento", self.diagnosis()[1])

    def test_return_of_two_invoices_counts_only_the_part_of_each(self):
        self.invoice(4, [(10, 10)])
        self.give_back(2, [(1, 0, 10, 10), (4, 0, 10, 10)])
        self.give_back(3, [(1, 1, 10, 10)])
        self.assertTrue(self.diagnosis()[1].startswith("CONFERIR"))


if __name__ == "__main__":
    unittest.main()
