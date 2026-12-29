import re
import unittest
from pathlib import Path


class InadimplenciaClienteBalcaoTest(unittest.TestCase):
    def test_pedido_ignora_inadimplencia_do_cliente_balcao_apos_otp(self):
        sql = (Path(__file__).resolve().parents[1] /
               'src/transactions/SBO_SP_VALIDACAO_FINANCEIRA.sql').read_text(encoding='utf-8-sig')
        pedido = sql.split("IF :object_type IN ('17') AND :transaction_type IN ('A','U') THEN", 1)[1]
        pedido = pedido.split('-- Nota de pedido que ainda espera', 1)[0]
        guard = re.compile(
            r"""^[ \t]*AND fnValidaOtpBypass\('INADIMPLENCIA', ORDR\."U_otp_liberacao"\) = 0\n"""
            r"""[ \t]*-- Consumidor Final \(cadastro generico de balcao\) nao trava por inadimplencia\n"""
            r"""[ \t]*AND ORDR\."CardCode" <> '[^'\n]+'[ \t]*$""",
            re.MULTILINE,
        )
        self.assertIsNotNone(guard.search(pedido))
