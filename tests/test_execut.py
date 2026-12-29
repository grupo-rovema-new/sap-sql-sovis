import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
import execut  # noqa: E402

VIEW = 'CREATE OR REPLACE VIEW {} AS SELECT 1 AS "N" FROM {}'


class Cursor:
    def __init__(self, falha=None, catalogo=None):
        self.falha, self.catalogo, self.comandos = falha, catalogo or {}, []

    def execute(self, sql, parametros=None):
        if self.falha and self.falha in sql:
            raise RuntimeError('texto do banco que nao pode sair no log')
        self.comandos.append(sql)

    def fetchall(self):
        return self.catalogo.get(self.comandos[-1].split('SYS.')[1].split()[0], [])


class ExecutTest(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        (self.raiz / 'src').mkdir()
        (self.raiz / 'deploy').mkdir()
        self.arquivo('retido.sql', VIEW.format('RETIDO', 'X'))
        self.reter('src/retido.sql | producao diferente\n')

    def arquivo(self, nome, sql):
        (self.raiz / 'src' / nome).write_text(sql, encoding='utf-8')

    def reter(self, texto):
        (self.raiz / execut.RETIDOS).write_text(texto, encoding='utf-8')

    def recusa(self, trecho):
        with self.assertRaisesRegex(execut.ErroDePublicacao, trecho):
            execut.carregar(self.raiz)

    def test_repository_is_valid(self):
        objetos, retidos = execut.carregar()
        self.assertTrue(objetos)
        self.assertFalse({o.arquivo for o in objetos} & set(retidos))

    def test_refuses_unsafe_files(self):
        casos = {
            'OR REPLACE': 'CREATE VIEW A AS SELECT 1 FROM DUMMY',
            'mais de um CREATE': VIEW.format('A', 'X') + '\n' + VIEW.format('A', 'X'),
            'depois do fim': VIEW.format('A', 'X') + ';\nINNER JOIN Y',
            'tire o schema': VIEW.format('SBOGRUPOROVEMA.A', 'X'),
            'nao comeca com CREATE': 'SELECT 1 FROM DUMMY',
        }
        for trecho, sql in casos.items():
            with self.subTest(trecho):
                self.arquivo('a.sql', sql)
                self.recusa(trecho)

    def test_same_object_in_two_files_is_refused(self):
        self.arquivo('a.sql', VIEW.format('A', 'X'))
        self.arquivo('b.sql', VIEW.format('"A"', 'X'))
        self.recusa('criado em dois arquivos')

    def test_held_file_is_skipped_and_needs_a_reason(self):
        (self.raiz / 'src/retido.sql').unlink()
        self.arquivo('a.sql', 'SELECT 1 FROM DUMMY')
        self.reter('# lista\nsrc/a.sql | consulta avulsa\n')
        self.assertEqual(([], {'src/a.sql': 'consulta avulsa'}), execut.carregar(self.raiz))
        self.reter('src/a.sql\n')
        self.recusa('falta o motivo')
        self.reter('src/sumiu.sql | motivo\n')
        self.recusa('inexistente')

    def test_copy_of_a_held_object_is_refused_by_its_name(self):
        procedure = 'CREATE OR REPLACE PROCEDURE {} AS BEGIN END'
        self.arquivo('h.sql', procedure.format('SBO_SP_Regra'))
        self.reter('src/h.sql | producao diferente\n')
        self.arquivo('retido.sql', VIEW.format('OUTRA', 'X'))
        for nome in ('SBO_SP_Regra', 'sbo_sp_regra', '"SBO_SP_REGRA"', '"Sbo_Sp_Regra"'):
            with self.subTest(nome):
                self.arquivo('copia.sql', '-- renomeado\n' + procedure.format(nome))
                self.recusa('src/copia.sql: cria .* retido em .* por src/h.sql')
        self.arquivo('copia.sql', procedure.format('SBO_SP_REGRA2'))
        self.assertEqual(['OUTRA', 'SBO_SP_REGRA2'], [o.nome for o in execut.carregar(self.raiz)[0]])

    def test_renamed_copy_of_a_real_held_file_is_refused(self):
        original = 'src/transactions/SBO_SP_VALIDACAO_VENDA.sql'
        shutil.copytree(RAIZ / 'src', self.raiz / 'src', dirs_exist_ok=True)
        (self.raiz / 'src/retido.sql').unlink()
        shutil.copy(RAIZ / execut.RETIDOS, self.raiz / execut.RETIDOS)
        self.assertIn(original, execut.carregar(self.raiz)[1])
        shutil.copy(RAIZ / original, self.raiz / 'src/transactions/renomeada.sql')
        self.recusa(f'renomeada.sql: cria SBO_SP_VALIDACAO_VENDA, retido em .* por {original}')

    def test_missing_or_empty_list_stops_the_publication(self):
        for vazio in ('', '# so comentario\n\n'):
            self.reter(vazio)
            self.recusa('lista vazia')
        (self.raiz / execut.RETIDOS).unlink()
        self.recusa('lista nao encontrada')

    def test_both_workflows_validate_before_publishing(self):
        def validar(nome):
            texto = (RAIZ / '.github/workflows' / nome).read_text(encoding='utf-8')
            self.assertIn('    needs: validar\n', texto)
            return re.search(r'  validar:\n(?:    .*\n|\n)+', texto).group(0).strip()
        producao = validar('producao.yml')
        self.assertIn('python3 execut.py --validar', producao)
        self.assertIn('python3 -m unittest discover -s tests', producao)
        self.assertEqual(producao, validar('homologacao.yml'))

    def test_dependency_goes_first(self):
        self.arquivo('a.sql', VIEW.format('A', 'Z'))
        self.arquivo('z.sql', VIEW.format('Z', 'OINV'))
        self.arquivo('p.sql', 'CREATE OR REPLACE PROCEDURE P AS BEGIN CALL Q(); END')
        self.arquivo('q.sql', 'CREATE OR REPLACE PROCEDURE Q AS BEGIN SELECT 1 FROM A; END')
        self.assertEqual(['Z', 'A', 'Q', 'P'], [o.nome for o in execut.carregar(self.raiz)[0]])

    def test_comment_markers_inside_text_are_kept(self):
        self.assertEqual("SELECT '--x', '/*y*/' FROM A", execut.normalizar("SELECT '--x', /* c */ '/*y*/' -- fim\nFROM A;"))

    def otp(self):
        return execut.ler_objeto(RAIZ, 'src/functions/fnValidaOtpBypass.sql')

    def test_otp_secret_comes_from_the_environment(self):
        segredo = 'x' * 32
        self.assertIn(f"v_secret := '{segredo}';", execut.com_segredo(self.otp(), {execut.VARIAVEL: segredo}))
        for ruim in ('', 'curto', "a'" * 20, execut.MARCADOR):
            with self.assertRaises(execut.ErroDePublicacao):
                execut.com_segredo(self.otp(), {execut.VARIAVEL: ruim})

    def test_missing_secret_stops_before_the_first_command(self):
        cursor = Cursor()
        view = execut.Objeto('src/a.sql', 'VIEW', 'A', VIEW.format('A', 'X'))
        with self.assertRaises(execut.ErroDePublicacao):
            execut.publicar(cursor, [view, self.otp()], {})
        self.assertEqual([], cursor.comandos)

    def test_failure_stops_and_hides_the_database_text(self):
        objetos = [execut.Objeto(f'src/{n}.sql', 'VIEW', n, VIEW.format(n, 'X')) for n in 'ABC']
        cursor = Cursor(falha='VIEW B')
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(execut.ErroDePublicacao) as erro:
            execut.publicar(cursor, objetos)
        self.assertEqual(1, len(cursor.comandos))
        self.assertIn('1 de 3', str(erro.exception))
        self.assertNotIn('texto do banco', str(erro.exception))

    def test_compare_reads_only_and_classifies(self):
        for n in 'ABC':
            self.arquivo(f'{n}.sql', VIEW.format(n, 'X') + ';')
        (self.raiz / 'src/retido.sql').unlink()
        self.arquivo('h.sql', VIEW.format('H', 'X'))
        self.reter('src/h.sql | producao diferente\n')
        cursor = Cursor(catalogo={'VIEWS': [('A', 'select 1'), ('B', 'SELECT 1  AS "N"\nFROM X -- igual'), ('H', 'x'), ('SO_LA', 'x')]})
        objetos, retidos = execut.carregar(self.raiz)
        banco = execut.ler_banco(cursor, 'S')
        self.assertEqual({'igual': ['B'], 'diferente': ['A'], 'so no repositorio': ['C'], 'sem acesso ao texto': [], 'so no banco': ['SO_LA']},
                         execut.comparar(objetos, retidos, banco, self.raiz))
        self.assertTrue(all(c.startswith('SELECT') for c in cursor.comandos))

    def test_secret_never_leaves_the_catalog_read(self):
        cursor = Cursor(catalogo={'FUNCTIONS': [('F', "v_secret := 'valor''real'; v_senha = N'outro'; x := 'fica';")]})
        texto = execut.ler_banco(cursor, 'S')[('FUNCTION', 'F')]
        self.assertNotIn('real', texto)
        self.assertNotIn('outro', texto)
        self.assertIn("'fica'", texto)


if __name__ == '__main__':
    unittest.main()
