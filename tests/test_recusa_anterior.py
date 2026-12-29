import re
import unittest
from collections import Counter
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / 'src/transactions'
ERASES = {
    'zera': r'\berror\s*:=\s*0\b',
    'conta em error': r'\bINTO\s+error\b',
    'variavel local error': r'\bDECLARE\s+error\b',
    'parametro OUT': r'\bOUT\s+"?\w*error\w*"?\s',
}
# Known offenders. All of them are held from publishing (deploy/nao-publicar.txt) and stay as they are until their text is
# compared with production. Do not add a new one: count into a local variable and only set error when refusing.
KNOWN = {
    'SBO_SP_TransactionNotification.sql': {'zera': 1, 'conta em error': 1},
    'SBO_SP_POSTTRANSACTIONNOTICE.sql': {'zera': 1},
    'SBO_SP_TransactionNotification_Rovema.sql': {'conta em error': 1},
    'SBO_SP_TransactionNotification_Ainos.sql': {'zera': 1},
    'TransNotificationValidate.sql': {'parametro OUT': 2},
}


def erasures(sql):
    code = re.sub(r"'(?:[^']|\'\')*'|--[^\n]*|/\*.*?\*/", ' ', sql, flags=re.S)
    return {name: n for name, n in Counter({k: len(re.findall(p, code, re.I)) for k, p in ERASES.items()}).items() if n}


class EarlierRefusalTest(unittest.TestCase):
    """SBO_SP_TransactionNotification passes the same error to every procedure: resetting it accepts a refused document."""

    def test_no_new_rule_erases_an_earlier_refusal(self):
        found = {f.name: e for f in sorted(SRC.glob('*.sql')) if (e := erasures(f.read_text(encoding='utf-8-sig')))}
        self.assertEqual(KNOWN, found)

    def test_detector(self):
        for sql in ('error := 0;', 'SELECT COUNT(1) INTO error FROM A', 'select 1 into\n error, x', 'DECLARE error INT;', 'OUT error int'):
            with self.subTest(sql):
                self.assertTrue(erasures(sql))
        for sql in ('error := 7;', 'INOUT error int,', '-- error := 0', "x := 'error := 0'", 'INTO errorCount', 'IF :error = 0 THEN'):
            with self.subTest(sql):
                self.assertFalse(erasures(sql))


if __name__ == '__main__':
    unittest.main()
