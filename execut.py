"""Publica os objetos de src/ no HANA.

    python3 execut.py --validar     confere os arquivos, sem conectar
    python3 execut.py --comparar    diz o que a publicacao mudaria, sem alterar nada
    python3 execut.py --exportar D  grava em D o texto atual dos objetos do banco (uso local do administrador)
    python3 execut.py               valida e publica

Nada e apagado do banco: objeto que so existe la continua la. Cada CREATE confirma sozinho (DDL), entao nao
ha volta automatica: por isso tudo que da para conferir e conferido antes do primeiro comando.

O repositorio e publico: --comparar mostra so nomes, nunca o texto do banco. Nao publique a pasta do --exportar.
"""
import argparse
import os
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
RETIDOS = 'deploy/nao-publicar.txt'
MARCADOR = '${TRAVA_OTP_SECRET}'
VARIAVEL = 'TRAVA_OTP_SECRET'
CATALOGO = {'VIEW': ('VIEWS', 'VIEW_NAME'), 'PROCEDURE': ('PROCEDURES', 'PROCEDURE_NAME'), 'FUNCTION': ('FUNCTIONS', 'FUNCTION_NAME')}
CABECALHO = re.compile(r'\s*CREATE\s+(OR\s+REPLACE\s+)?(VIEW|PROCEDURE|FUNCTION)\s+(?:"([^"]+)"|([A-Za-z_]\w*))', re.I)
CRIACAO = re.compile(r'\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:VIEW|PROCEDURE|FUNCTION)\s+(?:(?:"[^"]+"|[A-Za-z_]\w*)\s*\.\s*)?(?:"([^"]+)"|([A-Za-z_]\w*))', re.I)
ATRIBUICAO_SENSIVEL = re.compile(r"(\b\w*(?:secret|segredo|senha|password|token)\w*\s*:?=\s*)N?'(?:[^']|'')*'", re.I)
ORDEM = {'FUNCTION': 0, 'VIEW': 1, 'PROCEDURE': 2}


class ErroDePublicacao(Exception):
    pass


class Objeto:
    def __init__(self, arquivo, tipo, nome, sql):
        self.arquivo, self.tipo, self.nome, self.sql = arquivo, tipo, nome, sql
        self.chave = (tipo, nome)


def sem_comentarios(sql):
    """Tira comentarios e mantem os textos entre aspas, onde -- e /* nao sao comentario."""
    partes = re.compile(r"""('(?:[^']|'')*'|"(?:[^"]|"")*")|--[^\n]*|/\*.*?\*/""", re.S)
    return partes.sub(lambda m: m.group(1) or ' ', sql)


def normalizar(sql):
    return re.sub(r'\s+', ' ', mascarar(sem_comentarios(sql))).strip().rstrip(';').strip()


def mascarar(sql):
    return ATRIBUICAO_SENSIVEL.sub(r"\1'***'", sql)


def corpo(tipo, sql):
    """SYS.VIEWS pode guardar so o SELECT: compara a view a partir dele."""
    texto = normalizar(sql)
    if tipo == 'VIEW':
        return re.sub(r'^CREATE\s.*?\sAS\s', '', texto, count=1, flags=re.I).strip()
    return re.sub(r'^CREATE\s+OR\s+REPLACE\s', 'CREATE ', texto, flags=re.I)


def ler_retidos(raiz=RAIZ):
    retidos = {}
    caminho = raiz / RETIDOS
    if not caminho.is_file():
        raise ErroDePublicacao(f'{RETIDOS}: lista nao encontrada. Sem ela, objeto retido seria publicado')
    for linha in caminho.read_text(encoding='utf-8').splitlines():
        if not linha.strip() or linha.startswith('#'):
            continue
        arquivo, separador, motivo = (p.strip() for p in linha.partition('|'))
        if not separador or not motivo:
            raise ErroDePublicacao(f'{RETIDOS}: falta o motivo em "{arquivo}"')
        if not (raiz / arquivo).is_file():
            raise ErroDePublicacao(f'{RETIDOS}: arquivo inexistente "{arquivo}"')
        retidos[arquivo] = motivo
    if not retidos:
        raise ErroDePublicacao(f'{RETIDOS}: lista vazia. Sem ela, objeto retido seria publicado')
    return retidos


def nomes_retidos(retidos, raiz):
    """Nome (sem diferenca de maiuscula) de cada objeto criado por arquivo retido: copia ou arquivo renomeado tambem fica retido."""
    nomes = {}
    for arquivo in retidos:
        sql = sem_comentarios((raiz / arquivo).read_text(encoding='utf-8-sig'))
        for entre_aspas, simples in CRIACAO.findall(sql):
            nomes[(entre_aspas or simples).upper()] = arquivo
    return nomes


def ler_objeto(raiz, arquivo):
    sql = (raiz / arquivo).read_text(encoding='utf-8-sig')
    limpo = sem_comentarios(sql)
    cabecalho = CABECALHO.match(limpo)
    if not cabecalho:
        raise ErroDePublicacao(f'{arquivo}: nao comeca com CREATE de view, procedure ou function. Consulta avulsa vai em {RETIDOS}')
    if limpo[cabecalho.end():].lstrip().startswith('.'):
        raise ErroDePublicacao(f'{arquivo}: tire o schema do nome. Com ele, a homologacao altera a producao')
    if not cabecalho.group(1):
        raise ErroDePublicacao(f'{arquivo}: use CREATE OR REPLACE')
    if len(re.findall(r'\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:VIEW|PROCEDURE|FUNCTION)\b', limpo, re.I)) > 1:
        raise ErroDePublicacao(f'{arquivo}: mais de um CREATE no mesmo arquivo')
    tipo = cabecalho.group(2).upper()
    if tipo == 'VIEW' and ';' in re.sub(r"'(?:[^']|'')*'", '', limpo).rstrip().rstrip(';'):
        raise ErroDePublicacao(f'{arquivo}: texto depois do fim da view')
    return Objeto(arquivo, tipo, cabecalho.group(3) or cabecalho.group(4).upper(), sql)


def dependencias(objeto, por_nome):
    limpo = re.sub(r"'(?:[^']|'')*'", ' ', sem_comentarios(objeto.sql))
    nomes = re.findall(r'\b(?:FROM|JOIN|CALL)\s+(?:"([^"]+)"|([A-Za-z_]\w*))|(?:"([^"]+)"|\b([A-Za-z_]\w*))\s*\(', limpo, re.I)
    usados = {a or b.upper() or c or d.upper() for a, b, c, d in nomes}
    return sorted((o for n in usados for o in por_nome.get(n, []) if o is not objeto), key=lambda o: o.arquivo)


def ordenar(objetos):
    """Dependencia antes de quem usa; o resto em ordem fixa (tipo e caminho), para toda execucao ser igual."""
    por_nome, ordenados, visitados = {}, [], set()
    for o in objetos:
        por_nome.setdefault(o.nome, []).append(o)

    def visitar(o):
        if o.arquivo in visitados:
            return
        visitados.add(o.arquivo)
        for d in dependencias(o, por_nome):
            visitar(d)
        ordenados.append(o)

    for o in sorted(objetos, key=lambda o: (ORDEM[o.tipo], o.arquivo)):
        visitar(o)
    return ordenados


def carregar(raiz=RAIZ):
    """Objetos a publicar, em ordem, e os retidos. Junta todos os erros numa mensagem so."""
    retidos, objetos, erros, vistos = ler_retidos(raiz), [], [], {}
    nomes = nomes_retidos(retidos, raiz)
    for caminho in sorted((raiz / 'src').rglob('*.sql')):
        arquivo = caminho.relative_to(raiz).as_posix()
        if arquivo in retidos:
            continue
        try:
            objeto = ler_objeto(raiz, arquivo)
        except (ErroDePublicacao, UnicodeDecodeError) as erro:
            erros.append(str(erro))
            continue
        if objeto.nome.upper() in nomes:
            erros.append(f'{arquivo}: cria {objeto.nome}, retido em {RETIDOS} por {nomes[objeto.nome.upper()]}')
        if objeto.chave in vistos:
            erros.append(f'{objeto.nome}: criado em dois arquivos, {vistos[objeto.chave]} e {arquivo}')
        vistos[objeto.chave] = arquivo
        objetos.append(objeto)
    if erros:
        raise ErroDePublicacao('\n'.join(erros))
    return ordenar(objetos), retidos


def com_segredo(objeto, ambiente=os.environ):
    if MARCADOR not in objeto.sql:
        return objeto.sql
    segredo = ambiente.get(VARIAVEL, '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{32,100}', segredo):
        raise ErroDePublicacao(f'{objeto.arquivo}: defina {VARIAVEL} com 32 a 100 letras, numeros, - ou _')
    return objeto.sql.replace(MARCADOR, segredo)


def conectar():
    from hdbcli import dbapi
    return dbapi.connect(
        address=os.environ['ADDRESS'],
        port=os.environ['PORT'],
        user=os.environ['USER'],
        password=os.environ['PASSWORD'],
        databaseName=os.environ['DATABASENAME'],
        instanceNumber=os.environ['INSTANCENUMBER'],
        currentSchema=os.environ['CURRENTSCHEMA'])


def ler_banco(cursor, esquema):
    banco = {}
    for tipo, (tabela, coluna) in CATALOGO.items():
        cursor.execute(f'SELECT {coluna}, DEFINITION FROM SYS.{tabela} WHERE SCHEMA_NAME = ?', (esquema,))
        for nome, definicao in cursor.fetchall():
            texto = definicao.read() if hasattr(definicao, 'read') else definicao
            banco[(tipo, nome)] = mascarar(str(texto or ''))
    return banco


def comparar(objetos, retidos, banco, raiz=RAIZ):
    situacao = {'igual': [], 'diferente': [], 'so no repositorio': [], 'sem acesso ao texto': [], 'so no banco': []}
    conhecidos = set()
    for o in objetos:
        conhecidos.add(o.chave)
        if o.chave not in banco:
            situacao['so no repositorio'].append(o.nome)
        elif not banco[o.chave].strip():
            situacao['sem acesso ao texto'].append(o.nome)
        else:
            igual = corpo(o.tipo, o.sql) == corpo(o.tipo, banco[o.chave])
            situacao['igual' if igual else 'diferente'].append(o.nome)
    for arquivo in retidos:
        try:
            conhecidos.add(ler_objeto(raiz, arquivo).chave)
        except ErroDePublicacao:
            pass
    situacao['so no banco'] = [nome for tipo, nome in sorted(banco) if (tipo, nome) not in conhecidos]
    return situacao


def exportar(banco, pasta):
    for (tipo, nome), texto in sorted(banco.items()):
        destino = Path(pasta) / tipo.lower() / (re.sub(r'[^\w.-]', '_', nome) + '.sql')
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, encoding='utf-8')


def publicar(cursor, objetos, ambiente=os.environ):
    comandos = [(o, com_segredo(o, ambiente)) for o in objetos]
    for i, (objeto, sql) in enumerate(comandos, 1):
        try:
            cursor.execute(sql)
        except Exception as erro:
            codigo = getattr(erro, 'errorcode', type(erro).__name__)
            raise ErroDePublicacao(f'{objeto.arquivo}: o HANA recusou (codigo {codigo}). '
                                   f'{i - 1} de {len(comandos)} objetos ja foram publicados e continuam publicados.') from None
        print(f'[{i}/{len(comandos)}] {objeto.arquivo}')


def main(argumentos=None):
    opcoes = argparse.ArgumentParser(description='Publica os objetos de src/ no HANA')
    grupo = opcoes.add_mutually_exclusive_group()
    grupo.add_argument('--validar', action='store_true')
    grupo.add_argument('--comparar', action='store_true')
    grupo.add_argument('--exportar', metavar='PASTA')
    opcoes = opcoes.parse_args(argumentos)

    objetos, retidos = carregar()
    print(f'{len(objetos)} objetos a publicar, {len(retidos)} arquivos retidos em {RETIDOS}')
    if opcoes.validar:
        return
    somente_leitura = opcoes.comparar or opcoes.exportar
    if not somente_leitura:
        for o in objetos:
            com_segredo(o)
    conexao = conectar()
    try:
        cursor = conexao.cursor()
        if not somente_leitura:
            publicar(cursor, objetos)
            return
        banco = ler_banco(cursor, os.environ['CURRENTSCHEMA'])
        if opcoes.exportar:
            exportar(banco, opcoes.exportar)
            print(f'{len(banco)} objetos gravados')
            return
        for nome, itens in comparar(objetos, retidos, banco).items():
            print(f'\n{nome}: {len(itens)}')
            for item in itens:
                print(f'  {item}')
    finally:
        conexao.close()


if __name__ == '__main__':
    try:
        main()
    except ErroDePublicacao as erro:
        sys.exit(f'ERRO\n{erro}')
