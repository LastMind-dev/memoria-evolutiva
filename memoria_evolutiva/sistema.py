"""sistema — mapa do banco, das rotas, das telas e dos comandos, extraído do código.

POR QUE EXISTE: `cobertura-codigo` prova que cada arquivo foi LIDO (hash), não que o
sistema foi DESCRITO. Um agente que atende usuário precisa saber quais tabelas, rotas e
telas existem — e a documentação escrita à mão precisa de uma régua para saber o que
ainda falta descrever. Este módulo entrega as duas coisas:

  1. o MAPA (derivado, reprodutível): `mapa-banco`, `mapa-rotas`, `mapa-telas`,
     `mapa-comandos` em `docs/gerado/`, e o manifesto `mapa-sistema-v1.json`;
  2. a COBERTURA: para cada item do mapa, se algum documento canônico o cita em
     código (`` `nome` ``). O que não é citado entra em `cobertura-sistema` e pode ser
     congelado na catraca (contador `mapa_sem_documento`).

O QUE ELE NÃO FAZ: descrever. O significado de uma tabela ou de uma tela é documento
escrito e verificado (FDD, LLD, glossário). O mapa diz O QUE existe; o documento diz
PARA QUE serve. É a mesma divisão do resto do método: derivado nunca é editado à mão,
e o que exige julgamento nunca é gerado.

LEITURA ESTÁTICA, sem executar o projeto e sem conectar em banco: funciona no CI, numa
cópia sem `vendor/` e sem `.env`. O preço é declarado no próprio mapa — o que a leitura
estática não resolve (tabela criada fora do repositório, rota montada em tempo de
execução) fica de fora, e o documento gerado diz isso.

FONTES RECONHECIDAS (ordenadas; a saída é reprodutível):
  banco    · `Schema::create/table` em PHP (o `up()` e os métodos que ele chama; nome de
             tabela literal, em constante, propriedade ou `foreach` sobre lista literal),
             `CREATE TABLE` e `COMMENT ON` em .sql ou embutidos em PHP, e models com
             `protected $table`. Definição em pasta de teste entra com origem `teste`
  rotas    · `routes/*.php` no estilo Laravel, com prefixo e nome herdados de grupos
  telas    · `resources/views/**/*.blade.php` e quem as chama com `view('...')`; páginas
             de Inertia em `resources/js/pages/` e quem as chama com `Inertia::render`
  comandos · `protected $signature = '...'`
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from . import diagnosticar
from .lib import acervo, barras, comeca_com, config, frontmatter, markdowns, raiz, relativo

SCHEMA = "mapa-sistema-v1"
MAPAS = ("tabelas", "rotas", "telas", "comandos")

# Chamadas de Blueprint que NÃO criam coluna.
_NAO_COLUNA = {
    "index", "unique", "primary", "foreign", "spatialIndex", "fullText", "rawIndex",
    "dropColumn", "dropColumns", "dropIndex", "dropUnique", "dropPrimary", "dropForeign",
    "dropTimestamps", "dropSoftDeletes", "dropConstrainedForeignId", "dropMorphs",
    "renameColumn", "renameIndex", "comment", "engine", "charset", "collation",
    "temporary", "after", "change", "dropIfExists", "drop", "rename",
}
# Chamadas sem nome de coluna no argumento, e as colunas que criam.
_IMPLICITAS = {
    "id": [("id", "bigIncrements")],
    "timestamps": [("created_at", "timestamp"), ("updated_at", "timestamp")],
    "timestampsTz": [("created_at", "timestampTz"), ("updated_at", "timestampTz")],
    "nullableTimestamps": [("created_at", "timestamp"), ("updated_at", "timestamp")],
    "softDeletes": [("deleted_at", "timestamp")],
    "softDeletesTz": [("deleted_at", "timestampTz")],
    "rememberToken": [("remember_token", "string")],
}
_SQL_NAO_COLUNA = {
    "constraint", "primary", "foreign", "unique", "check", "key", "index", "like",
    "exclude", "partition", "fulltext", "spatial",
}
_VERBOS = ("get", "post", "put", "patch", "delete", "options", "any", "match",
           "resource", "apiResource", "view", "redirect")


# ═══════════════════════════════════════════════════════════ leitura das fontes

def _ler(rel: str) -> str:
    try:
        return (Path(raiz()) / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _fontes(sufixos: tuple[str, ...]) -> list[str]:
    """Arquivos do repositório por extensão — a MESMA seleção do diagnóstico (respeita
    o .gitignore e fica fora do acervo), para o mapa nunca ler mais que a cobertura."""
    return [str(i["arquivo"]) for i in diagnosticar.inventario_projeto()
            if str(i["arquivo"]).lower().endswith(sufixos)]


def _linha(texto: str, pos: int) -> int:
    return texto.count("\n", 0, pos) + 1


def sem_comentarios(texto: str, sql: bool = False) -> str:
    """Apaga comentários preservando posições e quebras de linha (as linhas citadas no
    mapa continuam certas). Respeita aspas: `'http://x'` não é comentário."""
    out = list(texto)
    i, n = 0, len(texto)
    while i < n:
        ch = texto[i]
        if ch in "'\"":
            j = i + 1
            while j < n and texto[j] != ch:
                j += 2 if texto[j] == "\\" else 1
            i = j + 1
            continue
        dois = texto[i:i + 2]
        if dois == "/*":
            j = texto.find("*/", i + 2)
            j = n if j == -1 else j + 2
        elif (dois == "--" and sql) or (dois == "//" and not sql) or (ch == "#" and not sql
                                                                      and dois != "#["):
            j = texto.find("\n", i)
            j = n if j == -1 else j
        else:
            i += 1
            continue
        for k in range(i, j):
            if out[k] != "\n":
                out[k] = " "
        i = j
    return "".join(out)


def _fecha(texto: str, abre: int, par: str = "{}") -> int:
    """Posição do fechamento que casa com `texto[abre]`, pulando strings. -1 se não fecha."""
    a, f = par
    prof, i, n = 0, abre, len(texto)
    while i < n:
        ch = texto[i]
        if ch in "'\"":
            j = i + 1
            while j < n and texto[j] != ch:
                j += 2 if texto[j] == "\\" else 1
            i = j + 1
            continue
        if ch == a:
            prof += 1
        elif ch == f:
            prof -= 1
            if prof == 0:
                return i
        i += 1
    return -1


# ═══════════════════════════════════════════════════════════ banco

def _nome_tabela(bruto: str) -> tuple[str, str]:
    """`fgsimples.tbparorig` → (`tbparorig`, `fgsimples`). Aspas e crases saem."""
    limpo = re.sub(r"[`\"\[\]]", "", bruto).strip()
    esquema, _, nome = limpo.rpartition(".")
    return nome.lower(), esquema.lower()


def _tabela(tabelas: dict, bruto: str) -> dict:
    nome, esquema = _nome_tabela(bruto)
    t = tabelas.setdefault(nome, {
        "nome": nome, "esquemas": set(), "colunas": {}, "fontes": set(),
        "origens": set(), "modelos": set(), "comentario": "",
    })
    if esquema:
        t["esquemas"].add(esquema)
    return t


def _coluna(t: dict, nome: str, tipo: str, nulo: bool | None = None,
            comentario: str = "") -> None:
    nome = nome.strip("`\"[] ").lower()
    if not re.fullmatch(r"[a-z_][a-z0-9_$]*", nome):
        return
    c = t["colunas"].setdefault(nome, {"nome": nome, "tipo": "", "nulo": None, "comentario": ""})
    if tipo and not c["tipo"]:
        c["tipo"] = re.sub(r"\s+", " ", tipo).strip()[:60]
    if nulo is not None and c["nulo"] is None:
        c["nulo"] = nulo
    if comentario and not c["comentario"]:
        c["comentario"] = re.sub(r"\s+", " ", comentario).strip()[:160]


_RX_SCHEMA = re.compile(r"Schema::(?:connection\([^)]*\)->)?(create|table)\(\s*([^,()]+?)\s*,")
_RX_BLUEPRINT = re.compile(
    r"\$\w+->(\w+)\(\s*(?:['\"]([^'\"]*)['\"])?([^;]*?)\)((?:\s*->\s*\w+\((?:[^()]|\([^()]*\))*\))*)\s*;"
)
_RX_METODO = re.compile(r"function\s+(\w+)\s*\([^)]*\)[^{;]*\{")
_RX_CONST = re.compile(r"\bconst\s+(?:[\w?|\\]+\s+)?(\w+)\s*=\s*")
_RX_PROP = re.compile(r"\b(?:public|protected|private|var)\s+(?:static\s+)?(?:readonly\s+)?"
                      r"(?:[\w?|\\]+\s+)?\$(\w+)\s*=\s*")
_RX_LOCAL = re.compile(r"(?<![\w>:$])\$(\w+)\s*=(?![=>])\s*")
_RX_FOREACH = re.compile(r"foreach\s*\(\s*(.+?)\s+as\s+(?:(\$\w+)\s*=>\s*)?(\$\w+)\s*\)\s*\{", re.S)
_RX_TEXTO = re.compile(r"\s*(['\"])([^'\"\n]*)\1\s*")
_PASTAS_DE_TESTE = {"tests", "test", "spec", "specs"}


def _em_teste(rel: str) -> bool:
    return any(p.lower() in _PASTAS_DE_TESTE for p in Path(rel).parts[:-1])


def _elementos(interior: str) -> list[tuple[str, str]]:
    """Elementos de primeiro nível de um array PHP, como (chave, valor) em texto cru."""
    itens, prof, i, ini, seta, n = [], 0, 0, 0, -1, len(interior)

    def fechar(fim: int) -> None:
        bruto = interior[ini:fim]
        if bruto.strip():
            itens.append((bruto[:seta - ini].strip(), bruto[seta - ini + 2:].strip())
                         if seta != -1 else ("", bruto.strip()))

    while i < n:
        ch = interior[i]
        if ch in "'\"":
            j = i + 1
            while j < n and interior[j] != ch:
                j += 2 if interior[j] == "\\" else 1
            i = j + 1
            continue
        if ch in "[(":
            prof += 1
        elif ch in "])":
            prof -= 1
        elif prof == 0 and ch == ",":
            fechar(i)
            ini, seta = i + 1, -1
        elif prof == 0 and interior[i:i + 2] == "=>" and seta == -1:
            seta = i
            i += 1
        i += 1
    fechar(n)
    return itens


def _valor_literal(texto: str, pos: int):
    """O literal que começa em `pos`: texto (`'x';`), lista de (chave, valor), ou None."""
    m = _RX_TEXTO.match(texto, pos)
    if m and texto[m.end(): m.end() + 1] == ";":
        return m.group(2)
    resto = texto[pos:].lstrip()
    if resto.startswith("["):
        abre = pos + len(texto[pos:]) - len(resto)
        fecha = _fecha(texto, abre, "[]")
        return _elementos(texto[abre + 1: fecha]) if fecha != -1 else None
    return None


def _literais(limpo: str) -> dict:
    """Constantes, propriedades e variáveis com valor literal no arquivo — é com elas que
    a migração nomeia tabela e coluna sem escrever o nome no lugar (`$this->tabela`,
    `self::COLUNA`, `foreach ($this->tabelas as $t)`). Variável atribuída mais de uma vez
    fica de fora: o valor depende do caminho de execução."""
    achados: dict[str, object] = {}
    for m in _RX_CONST.finditer(limpo):
        v = _valor_literal(limpo, m.end())
        if v is not None:
            achados["self::" + m.group(1)] = achados["static::" + m.group(1)] = v
    for m in _RX_PROP.finditer(limpo):
        v = _valor_literal(limpo, m.end())
        if v is not None:
            for forma in ("$this->", "self::$", "static::$"):
                achados[forma + m.group(1)] = v
    vezes: dict[str, int] = {}
    locais: dict[str, object] = {}
    for m in _RX_LOCAL.finditer(limpo):
        nome = "$" + m.group(1)
        vezes[nome] = vezes.get(nome, 0) + 1
        if nome not in achados:
            v = _valor_literal(limpo, m.end())
            if v is not None:
                locais[nome] = v
    achados.update({k: v for k, v in locais.items() if vezes[k] == 1})
    return achados


def _nomes(valor, chaves: bool = False) -> list[str]:
    """Os textos de um literal resolvido; vazio se algum elemento não é texto puro."""
    if isinstance(valor, str):
        return [valor]
    saida = []
    for chave, v in valor or []:
        m = _RX_TEXTO.fullmatch(chave if chaves else v)
        if not m:
            return []
        saida.append(m.group(2))
    return saida


def _tabelas_do_argumento(arg: str, corpo: str, pos: int, literais: dict) -> list[str]:
    """Nomes de tabela de `Schema::create(<arg>, ...)`: literal, constante, propriedade ou
    variável de um `foreach` sobre lista literal. Vazio = só se sabe em execução."""
    m = _RX_TEXTO.fullmatch(arg)
    if m:
        return [m.group(2)]
    if re.fullmatch(r"\$\w+", arg):
        laco = None
        for f in _RX_FOREACH.finditer(corpo, 0, pos):
            if arg in (f.group(2), f.group(3)) and _fecha(corpo, f.end() - 1) > pos:
                laco = f                                # o mais interno que contém a chamada
        if laco:
            fonte = laco.group(1).strip()
            lista = (_elementos(fonte[1:-1]) if fonte.startswith("[") and fonte.endswith("]")
                     else literais.get(fonte))
            return [] if isinstance(lista, str) else _nomes(lista, chaves=arg == laco.group(2))
    valor = literais.get(arg)
    return [valor] if isinstance(valor, str) else []


def _trechos_do_up(limpo: str) -> list[tuple[int, str]]:
    """(posição, corpo) do `up()` e dos métodos que ele chama, na ordem em que são
    alcançados. O `down()` desfaz: lê-lo apagaria o que a migração criou. Migração longa
    costuma dividir o `up()` em métodos auxiliares — sem segui-los a tabela some do mapa."""
    metodos: dict[str, tuple[int, str]] = {}
    for m in _RX_METODO.finditer(limpo):
        fim = _fecha(limpo, m.end() - 1)
        metodos.setdefault(m.group(1), (m.end(), limpo[m.end(): fim if fim != -1 else len(limpo)]))
    if "up" not in metodos:
        return [(0, limpo)]
    fila, vistos = ["up"], {"up", "down"}
    trechos = []
    while fila:
        inicio, corpo = metodos[fila.pop(0)]
        trechos.append((inicio, corpo))
        for nome in re.findall(r"(?:\$this->|self::|static::)(\w+)\s*\(", corpo):
            if nome in metodos and nome not in vistos:
                vistos.add(nome)
                fila.append(nome)
    return trechos


def _banco_php_schema(rel: str, texto: str, tabelas: dict) -> None:
    limpo = sem_comentarios(texto)
    literais = _literais(limpo)
    teste = _em_teste(rel)
    for inicio, corpo in _trechos_do_up(limpo):
        _banco_alter(rel, corpo, tabelas, literais, "teste" if teste else "migração",
                     linha0=_linha(limpo, inicio) - 1)
        for s in _RX_SCHEMA.finditer(corpo):
            # O corpo é procurado DENTRO da chamada: sem esse limite, um `Schema::table`
            # de uma linha (`fn ($t) => $t->...`) herdaria o bloco da chamada seguinte.
            parentese = s.start(1) + len(s.group(1))
            fim_chamada = _fecha(corpo, parentese, "()")
            fim_chamada = len(corpo) if fim_chamada == -1 else fim_chamada
            abre = corpo.find("{", s.end(), fim_chamada)
            if abre != -1:
                fecha = _fecha(corpo, abre)
                bloco = corpo[abre: fecha if fecha != -1 else fim_chamada]
            else:
                seta = corpo.find("=>", s.end(), fim_chamada)
                if seta == -1:
                    continue
                bloco = corpo[seta + 2: fim_chamada] + ";"
            # Coluna nomeada por constante ou propriedade: `$table->string(self::COLUNA)`.
            bloco = re.sub(r"(?:self::|static::|\$this->)\$?\w+(?!\s*\(|\w)",
                           lambda r: (f"'{literais[r.group(0)]}'"
                                      if isinstance(literais.get(r.group(0)), str) else r.group(0)),
                           bloco)
            for nome_tabela in _tabelas_do_argumento(s.group(2).strip(), corpo, s.start(), literais):
                if not re.fullmatch(r"[\w$.`\"\[\]]+", nome_tabela):
                    continue
                t = _tabela(tabelas, nome_tabela)
                t["fontes"].add(f"{rel}:{_linha(limpo, inicio + s.start())}")
                t["origens"].add("teste" if teste else "migração")
                t["definida"] = True
                _blueprint(t, bloco, aplicar_remocao=not teste)


def _blueprint(t: dict, bloco: str, aplicar_remocao: bool) -> None:
    """Colunas declaradas no corpo de um `Schema::create/table`. Arquivo de teste monta e
    desmonta tabela para o próprio cenário: o que ele remove não sai do mapa."""
    for b in _RX_BLUEPRINT.finditer(bloco):
        metodo, nome, resto, cadeia = b.group(1), b.group(2), b.group(3), b.group(4) or ""
        if metodo in ("dropColumn", "dropColumns"):
            # `dropColumn('a')`, `dropColumn('a', 'b')` e `dropColumn(['a', 'b'])`.
            for n in re.findall(r"['\"]([^'\"]+)['\"]", b.group(0)) if aplicar_remocao else []:
                t["colunas"].pop(n.lower(), None)
            continue
        if metodo in _NAO_COLUNA:
            continue
        if metodo in _IMPLICITAS and not nome:
            for n, tp in _IMPLICITAS[metodo]:
                _coluna(t, n, tp, nulo=metodo != "id")
            continue
        if not nome:
            continue
        if metodo in ("morphs", "nullableMorphs", "uuidMorphs", "ulidMorphs"):
            _coluna(t, nome + "_type", "string", nulo="nullable" in metodo.lower())
            _coluna(t, nome + "_id", "morph", nulo="nullable" in metodo.lower())
            continue
        tamanho = re.sub(r"\s+", "", resto).strip(",")
        tipo = metodo + (f"({tamanho})" if re.fullmatch(r"[\d,]+", tamanho or "") else "")
        coment = re.search(r"->\s*comment\(\s*['\"]((?:[^'\"\\]|\\.)*)['\"]", cadeia)
        _coluna(t, nome, tipo, nulo=bool(re.search(r"->\s*nullable\(\s*(?:true)?\s*\)", cadeia)),
                comentario=coment.group(1) if coment else "")


_RX_CREATE = re.compile(
    r"CREATE\s+(?:(?:GLOBAL\s+|LOCAL\s+)?(?:TEMP|TEMPORARY|UNLOGGED)\s+)?TABLE\s+"
    r"(?:IF\s+NOT\s+EXISTS\s+)?([`\"\[\]\w.$]+)\s*\(", re.I)
_RX_COMMENT_COL = re.compile(
    r"COMMENT\s+ON\s+COLUMN\s+([`\"\w.$]+)\s+IS\s+'((?:[^']|'')*)'", re.I)
_RX_COMMENT_TAB = re.compile(
    r"COMMENT\s+ON\s+TABLE\s+([`\"\w.$]+)\s+IS\s+'((?:[^']|'')*)'", re.I)


def _definicoes_sql(corpo: str) -> list[tuple[str, str]]:
    """As definições de um `CREATE TABLE` — separadas pela vírgula de primeiro nível, não
    pela quebra de linha — com o comentário `-- ...` da linha onde cada uma começa.

    Separar por linha erra dos dois lados: `CREATE TABLE t (a int, b int)` numa linha só
    vira uma coluna, e uma restrição quebrada em várias linhas (`REFERENCES x (id)` /
    `ON UPDATE ...`) vira colunas `references` e `on` que não existem."""
    comentarios: dict[int, str] = {}
    linhas = []
    for n, linha in enumerate(corpo.split("\n")):
        codigo, marca, coment = linha.partition("--")
        if marca:
            comentarios[n] = coment.strip()
        linhas.append(codigo)
    codigo = "\n".join(linhas)
    pecas, prof, i, ini, n = [], 0, 0, 0, len(codigo)
    while i <= n:
        ch = codigo[i] if i < n else ","
        if ch in "'\"`" and i < n:
            j = codigo.find(ch, i + 1)
            i = (n if j == -1 else j) + 1
            continue
        if ch in "([":
            prof += 1
        elif ch in ")]":
            prof -= 1
        elif ch == "," and prof <= 0:
            bruto = codigo[ini:i]
            if bruto.strip():
                comeca = ini + len(bruto) - len(bruto.lstrip())
                pecas.append((bruto.strip(), codigo.count("\n", 0, comeca)))
            ini = i + 1
        i += 1
    ultima_da_linha = {linha: k for k, (_, linha) in enumerate(pecas)}
    return [(peca, comentarios.get(linha, "") if ultima_da_linha[linha] == k else "")
            for k, (peca, linha) in enumerate(pecas)]


def _banco_sql(rel: str, texto: str, tabelas: dict, embutido: bool) -> None:
    """`CREATE TABLE` em .sql ou dentro de string PHP. O comentário `-- ...` no fim da
    linha da coluna é lido como descrição: é onde o legado guardou o significado."""
    for m in _RX_CREATE.finditer(texto):
        nome_bruto = m.group(1)
        if "$" in nome_bruto or "{" in nome_bruto:      # nome montado em tempo de execução
            continue
        fim = _fecha(texto, m.end() - 1, "()")
        if fim == -1:
            continue
        t = _tabela(tabelas, nome_bruto)
        t["fontes"].add(f"{rel}:{_linha(texto, m.start())}")
        t["origens"].add("teste" if _em_teste(rel) else "sql em código" if embutido else "sql")
        t["definida"] = True
        for definicao, coment in _definicoes_sql(texto[m.end(): fim]):
            c = re.match(r"^([`\"\[]?[A-Za-z_][\w$]*[`\"\]]?)\s+(.+)$", definicao, re.S)
            if not c or c.group(1).strip("`\"[]").lower() in _SQL_NAO_COLUNA:
                continue
            resto = re.sub(r"\s+", " ", c.group(2))
            tipo = re.split(r"\s+(?:NOT\s+NULL|NULL|DEFAULT|PRIMARY|REFERENCES|UNIQUE|CHECK|"
                            r"CONSTRAINT|COLLATE|GENERATED|AUTO_INCREMENT|COMMENT)\b",
                            resto, maxsplit=1, flags=re.I)[0]
            inline = re.search(r"COMMENT\s+'((?:[^']|'')*)'", resto, re.I)
            _coluna(t, c.group(1), tipo,
                    nulo=not re.search(r"NOT\s+NULL|PRIMARY\s+KEY", resto, re.I),
                    comentario=coment.strip() or (inline.group(1) if inline else ""))
    for m in _RX_COMMENT_TAB.finditer(texto):
        nome, _ = _nome_tabela(m.group(1))
        if nome in tabelas and not tabelas[nome]["comentario"]:
            tabelas[nome]["comentario"] = m.group(2).replace("''", "'").strip()[:200]
    for m in _RX_COMMENT_COL.finditer(texto):
        partes = re.sub(r"[`\"]", "", m.group(1)).split(".")
        if len(partes) >= 2 and partes[-2].lower() in tabelas:
            _coluna(tabelas[partes[-2].lower()], partes[-1], "",
                    comentario=m.group(2).replace("''", "'"))


_RX_ALTER = re.compile(
    r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?([`\"\[\]\w.$]+|\{\$\w+\})\s+([^;]{1,2000})", re.I)
_RX_ALTER_ADD = re.compile(
    r"\bADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?([`\"\[]?[A-Za-z_][\w$]*[`\"\]]?)\s+"
    r"([A-Za-z][\w ]*?(?:\([\d, ]+\))?)"
    r"(?=\s*(?:[,;'\")]|$)|\s+(?:NOT|NULL|DEFAULT|GENERATED|REFERENCES|PRIMARY|UNIQUE|CHECK|"
    r"COLLATE|CONSTRAINT|AFTER|FIRST|COMMENT)\b)", re.I)
_RX_ALTER_DROP = re.compile(r"\bDROP\s+COLUMN\s+(?:IF\s+EXISTS\s+)?([`\"\[]?[A-Za-z_][\w$]*[`\"\]]?)", re.I)


def _banco_alter(rel: str, texto: str, tabelas: dict, literais: dict, origem: str,
                 linha0: int = 0) -> None:
    """`ALTER TABLE x ADD COLUMN y tipo` em .sql ou em `DB::statement(...)`: coluna que o
    Blueprint não cria (gerada, `tsvector`) só aparece assim. Em PHP o nome da tabela pode
    vir de `{$var}` de um `foreach` sobre lista literal."""
    for m in _RX_ALTER.finditer(texto):
        bruto = m.group(1)
        nomes = (_tabelas_do_argumento(bruto.strip("{}"), texto, m.start(), literais)
                 if "$" in bruto else [bruto])
        adicionadas = [(c.group(1), c.group(2)) for c in _RX_ALTER_ADD.finditer(m.group(2))
                       if c.group(1).strip("`\"[]").lower() not in _SQL_NAO_COLUNA | {"generated", "column"}]
        removidas = [c.group(1) for c in _RX_ALTER_DROP.finditer(m.group(2))]
        if not adicionadas and not removidas:
            continue
        for nome in nomes:
            if not re.fullmatch(r"[\w$.`\"\[\]]+", nome):
                continue
            t = _tabela(tabelas, nome)
            if adicionadas:
                t["fontes"].add(f"{rel}:{linha0 + _linha(texto, m.start())}")
                t["origens"].add(origem)
            for coluna, tipo in adicionadas:
                _coluna(t, coluna, tipo)
            # Só a migração remove: .sql solto pode ser roteiro de reversão que nunca rodou.
            for coluna in removidas if origem == "migração" else []:
                t["colunas"].pop(coluna.strip("`\"[]").lower(), None)


_RX_MODEL_TABLE = re.compile(r"protected\s+\$table\s*=\s*['\"]([^'\"]+)['\"]")
_RX_CLASSE = re.compile(r"^\s*(?:final\s+|abstract\s+)?class\s+(\w+)", re.M)


def _banco_modelos(rel: str, texto: str, tabelas: dict) -> None:
    m = _RX_MODEL_TABLE.search(texto)
    if not m:
        return
    classe = _RX_CLASSE.search(texto)
    t = _tabela(tabelas, m.group(1))
    t["modelos"].add(f"{classe.group(1) if classe else '?'} ({rel})")
    t["origens"].add("model")
    con = re.search(r"protected\s+\$connection\s*=\s*['\"]([^'\"]+)['\"]", texto)
    if con:
        t.setdefault("conexoes", set()).add(con.group(1))
    # Tabela sem definição no repositório: o `$fillable` é o único rastro das colunas.
    # Um `ALTER TABLE` avulso acrescenta coluna, mas não define a tabela.
    if not t.get("definida"):
        f = re.search(r"protected\s+\$fillable\s*=\s*\[(.*?)\]", texto, re.S)
        for nome in re.findall(r"['\"]([^'\"]+)['\"]", f.group(1) if f else ""):
            _coluna(t, nome, "(só no model)")


def coletar_banco() -> list[dict]:
    tabelas: dict[str, dict] = {}
    php = _fontes((".php",))
    for rel in php:                                  # migrações em ordem de nome de arquivo
        texto = _ler(rel)
        if "Schema::" in texto or re.search(r"ALTER\s+TABLE", texto, re.I):
            _banco_php_schema(rel, texto, tabelas)
    sqls = [(rel, sem_comentarios_sql_preservando(_ler(rel))) for rel in _fontes((".sql",))]
    for rel, texto in sqls:
        _banco_sql(rel, texto, tabelas, embutido=False)
    for rel, texto in sqls:                          # depois de todo CREATE: a ordem dos .sql é livre
        _banco_alter(rel, texto, tabelas, {}, "teste" if _em_teste(rel) else "sql")
    for rel in php:
        texto = _ler(rel)
        if re.search(r"CREATE\s+TABLE", texto, re.I):
            _banco_sql(rel, texto, tabelas, embutido=True)
    for rel in php:
        texto = _ler(rel)
        if "$table" in texto:
            _banco_modelos(rel, texto, tabelas)
    saida = []
    for nome in sorted(tabelas):
        t = tabelas[nome]
        saida.append({
            "nome": nome,
            "esquemas": sorted(t["esquemas"]),
            "conexoes": sorted(t.get("conexoes", [])),
            "comentario": t["comentario"],
            "origens": sorted(t["origens"]),
            "fontes": sorted(t["fontes"]),
            "modelos": sorted(t["modelos"]),
            "colunas": list(t["colunas"].values()),      # ordem de declaração
        })
    return saida


def sem_comentarios_sql_preservando(texto: str) -> str:
    """Em .sql só o bloco `/* */` sai: o `-- ...` de fim de linha é a descrição da coluna."""
    return re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), texto, flags=re.S)


# ═══════════════════════════════════════════════════════════ rotas

_RX_ROTA = re.compile(r"\bRoute::")
_RX_VERBO = re.compile(r"(?:Route::|->)(" + "|".join(_VERBOS) + r")\(")


def _strings(trecho: str) -> list[str]:
    return [a or b for a, b in re.findall(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"", trecho)]


def _atributos_de_grupo(cabeca: str) -> dict:
    def um(*padroes: str) -> str:
        for p in padroes:
            m = re.search(p, cabeca)
            if m:
                return m.group(1)
        return ""
    mids: list[str] = []
    for m in re.finditer(r"middleware\(((?:[^()]|\([^()]*\))*)\)|['\"]middleware['\"]\s*=>\s*"
                         r"(\[[^\]]*\]|['\"][^'\"]*['\"])", cabeca):
        mids += _strings(m.group(1) or m.group(2) or "")
    return {
        "prefixo": um(r"prefix\(\s*['\"]([^'\"]*)['\"]", r"['\"]prefix['\"]\s*=>\s*['\"]([^'\"]*)['\"]"),
        "nome": um(r"(?:::|->)name\(\s*['\"]([^'\"]*)['\"]", r"(?:::|->)as\(\s*['\"]([^'\"]*)['\"]",
                   r"['\"]as['\"]\s*=>\s*['\"]([^'\"]*)['\"]"),
        "controlador": um(r"controller\(\s*\\?([\w\\]+)::class", r"controller\(\s*['\"]([\w\\]+)['\"]"),
        "middleware": mids,
    }


def _acao(args: str, controlador_grupo: str) -> str:
    m = re.search(r"\[\s*\\?([\w\\]+)::class\s*,\s*['\"](\w+)['\"]\s*\]", args)
    if m:
        return f"{m.group(1).split(chr(92))[-1]}@{m.group(2)}"
    m = re.search(r"['\"]\\?([\w\\]+)@(\w+)['\"]", args)
    if m:
        return f"{m.group(1).split(chr(92))[-1]}@{m.group(2)}"
    m = re.search(r"\\?([\w\\]+)::class", args)
    if m:
        return m.group(1).split(chr(92))[-1]
    if re.search(r"\bfunction\b|\bfn\b", args):
        return "(closure)"
    s = _strings(args)
    if controlador_grupo and len(s) >= 2 and re.fullmatch(r"\w+", s[-1]):
        return f"{controlador_grupo.split(chr(92))[-1]}@{s[-1]}"
    return ""


def _junta_uri(*partes: str) -> str:
    return "/" + "/".join(p.strip("/") for p in partes if p and p.strip("/"))


_RX_INCLUSAO = re.compile(r"\b(?:require|include)(?:_once)?\s*\(?\s*__DIR__\s*\.\s*['\"]/([^'\"]+\.php)['\"]")


def _inclusoes(rel: str, limpo: str) -> list[tuple[int, str]]:
    """Arquivos de rota que este inclui com `require __DIR__.'/x.php'`, e em que posição."""
    pasta = Path(rel).parent
    achados = []
    for m in _RX_INCLUSAO.finditer(limpo):
        alvo = (pasta / m.group(1)).as_posix()
        if (Path(raiz()) / alvo).is_file():
            achados.append((m.start(), alvo))
    return achados


def _rotas_do_arquivo(rel: str, texto: str, prefixo_arquivo: str,
                      herdados: list[dict] | None = None,
                      visitados: frozenset[str] = frozenset()) -> list[dict]:
    """`herdados` são os grupos do arquivo que incluiu este com `require`: o Laravel aplica
    o prefixo, o nome e o middleware do grupo às rotas do arquivo incluído."""
    limpo = sem_comentarios(texto)
    herdados = herdados or []
    rotas: list[dict] = []
    pilha: list[tuple[int, dict]] = []            # (posição em que o grupo fecha, atributos)
    faixas: list[tuple[int, int, dict]] = []      # (abre, fecha, atributos) de todo grupo do arquivo
    for m in _RX_ROTA.finditer(limpo):
        p = m.start()
        while pilha and pilha[-1][0] < p:
            pilha.pop()
        # A instrução vai até o `;` no nível zero — ou até abrir o corpo de uma closure.
        i, n, par, abre_corpo, fim = p, len(limpo), 0, -1, len(limpo)
        while i < n:
            ch = limpo[i]
            if ch in "'\"":
                j = i + 1
                while j < n and limpo[j] != ch:
                    j += 2 if limpo[j] == "\\" else 1
                i = j + 1
                continue
            if ch == "(":
                par += 1
            elif ch == ")":
                par -= 1
            elif ch == "{":
                abre_corpo = i
                break
            elif ch == ";" and par <= 0:
                fim = i
                break
            i += 1
        cabeca = limpo[p: abre_corpo if abre_corpo != -1 else fim]
        if abre_corpo != -1 and re.search(r"(?:->|::)group\(", cabeca):
            fecha = _fecha(limpo, abre_corpo)
            atributos = _atributos_de_grupo(cabeca)
            pilha.append((fecha if fecha != -1 else n, atributos))
            faixas.append((abre_corpo, fecha if fecha != -1 else n, atributos))
            continue
        instrucao = cabeca
        if abre_corpo != -1:                       # rota com closure: o resto vem depois do corpo
            fecha = _fecha(limpo, abre_corpo)
            ponto = limpo.find(";", fecha if fecha != -1 else abre_corpo)
            instrucao = cabeca + " function " + limpo[(fecha + 1 if fecha != -1 else abre_corpo):
                                                      ponto if ponto != -1 else n]
        v = _RX_VERBO.search(instrucao)
        if not v:
            continue
        verbo = v.group(1)
        fim_args = _fecha(instrucao, v.end() - 1, "()")
        args = instrucao[v.end(): fim_args if fim_args != -1 else len(instrucao)]
        s = _strings(args)
        if verbo == "match":
            metodos = "|".join(x.upper() for x in _strings(args.split("]")[0])) or "MATCH"
            uri = s[len(_strings(args.split("]")[0]))] if len(s) > len(_strings(args.split("]")[0])) else ""
        else:
            metodos = {"resource": "RESOURCE", "apiResource": "RESOURCE", "view": "GET",
                       "redirect": "GET", "any": "ANY"}.get(verbo, verbo.upper())
            uri = s[0] if s else ""
        proprio = _atributos_de_grupo(instrucao[:v.start()] + instrucao[fim_args + 1 if fim_args != -1 else len(instrucao):])
        grupos = herdados + [g for _, g in pilha]
        controlador = next((g["controlador"] for g in reversed(grupos) if g["controlador"]), "")
        controlador = proprio["controlador"] or controlador
        nome = "".join(g["nome"] for g in grupos) + proprio["nome"]
        if verbo in ("resource", "apiResource"):
            if not proprio["nome"]:               # o Laravel nomeia pelo último trecho da URI
                nome += uri.strip("/").replace("/", ".")
            nome = nome.rstrip(".") + ".*"
        middleware: list[str] = []
        for g in grupos + [proprio]:
            middleware += [x for x in g["middleware"] if x not in middleware]
        rotas.append({
            "metodo": metodos,
            "uri": _junta_uri(prefixo_arquivo, *[g["prefixo"] for g in grupos], proprio["prefixo"], uri),
            "nome": nome if (proprio["nome"] or verbo in ("resource", "apiResource")) else "",
            "acao": "(view)" if verbo == "view" else ("(redirect)" if verbo == "redirect"
                                                      else _acao(args, controlador)),
            "middleware": middleware,
            "fonte": f"{rel}:{_linha(limpo, p)}",
        })
    for pos, alvo in _inclusoes(rel, limpo):
        if alvo in visitados or alvo == rel:
            continue
        dentro = [g for abre, fecha, g in sorted(faixas, key=lambda f: f[0]) if abre < pos < fecha]
        rotas += _rotas_do_arquivo(alvo, _ler(alvo), prefixo_arquivo, herdados + dentro,
                                   visitados | {rel})
    return rotas


def coletar_rotas() -> list[dict]:
    rotas: list[dict] = []
    arquivos = [rel for rel in _fontes((".php",)) if "routes" in Path(rel).parts[:-1]]
    # Arquivo incluído por outro é lido dentro de quem o inclui, com os grupos herdados.
    incluidos = {alvo for rel in arquivos for _, alvo in _inclusoes(rel, sem_comentarios(_ler(rel)))}
    for rel in arquivos:
        texto = _ler(rel)
        if rel in incluidos or ("Route::" not in texto and "__DIR__" not in texto):
            continue
        # Convenção do Laravel: `routes/api.php` é servido sob `/api`.
        rotas += _rotas_do_arquivo(rel, texto, "api" if Path(rel).name == "api.php" else "")
    return sorted(rotas, key=lambda r: (r["uri"], r["metodo"], r["nome"], r["fonte"]))


def chave_da_rota(r: dict) -> str:
    """Como um documento cita a rota: pelo nome quando tem, senão `MÉTODO /uri`."""
    return r["nome"].rstrip(".*") if r["nome"] else f"{r['metodo']} {r['uri']}"


# ═══════════════════════════════════════════════════════════ telas e comandos

_PARCIAL = {"layouts", "layout", "components", "partials", "partial", "includes",
            "include", "emails", "mail", "vendor", "errors", "pdf", "pdfs"}
_RX_PAGINA = re.compile(r"^resources/(?:js|ts)/pages/(.+)\.(?:vue|tsx|jsx|svelte)$", re.I)


def coletar_telas() -> list[dict]:
    telas: dict[str, dict] = {}
    for rel in _fontes((".blade.php",)):
        partes = Path(rel).parts
        if "views" not in partes:
            continue
        dentro = partes[partes.index("views") + 1:]
        nome = ".".join(dentro)[: -len(".blade.php")]
        apoio = any(p.lower() in _PARCIAL for p in dentro[:-1]) or dentro[-1].startswith("_")
        telas[nome] = {"nome": nome, "arquivo": rel, "tipo": "apoio" if apoio else "tela",
                       "chamada_por": set()}
    if telas:
        rx = re.compile(r"(?:\bview|View::make|->view|Route::view)\(\s*(?:['\"][^'\"]*['\"]\s*,\s*)?"
                        r"['\"]([\w.\-/:]+)['\"]")
        for rel in _fontes((".php",)):
            if rel.endswith(".blade.php"):
                continue
            texto = _ler(rel)
            if "view" not in texto and "View::" not in texto:
                continue
            for m in rx.finditer(texto):
                alvo = m.group(1).replace("/", ".")
                if alvo in telas:
                    telas[alvo]["chamada_por"].add(rel)
    # Páginas de Inertia (Vue, React, Svelte): a tela não é view Blade, é o componente que
    # o controlador devolve com `Inertia::render('pasta/Pagina')`.
    paginas: dict[str, dict] = {}
    for rel in _fontes((".vue", ".tsx", ".jsx", ".svelte")):
        m = _RX_PAGINA.match(rel.replace("\\", "/"))
        if not m:
            continue
        dentro = m.group(1).split("/")
        apoio = any(p.lower() in _PARCIAL for p in dentro[:-1]) or dentro[-1].startswith("_")
        paginas[m.group(1)] = {"nome": m.group(1), "arquivo": rel,
                               "tipo": "apoio" if apoio else "tela", "chamada_por": set()}
    if paginas:
        sem_caixa = {nome.lower(): nome for nome in paginas}
        rx = re.compile(r"(?:Inertia::render|\binertia|Route::inertia)\(\s*"
                        r"(?:['\"][^'\"]*['\"]\s*,\s*)?['\"]([\w.\-/]+)['\"]")
        for rel in _fontes((".php",)):
            texto = _ler(rel)
            if "nertia" not in texto:
                continue
            for m in rx.finditer(texto):
                alvo = m.group(1).strip("/")
                alvo = alvo if alvo in paginas else sem_caixa.get(alvo.lower())
                if alvo:
                    paginas[alvo]["chamada_por"].add(rel)
    telas.update({nome: p for nome, p in paginas.items() if nome not in telas})
    return [{**t, "chamada_por": sorted(t["chamada_por"])} for _, t in sorted(telas.items())]


def coletar_comandos() -> list[dict]:
    comandos = []
    for rel in _fontes((".php",)):
        texto = _ler(rel)
        m = re.search(r"protected\s+\$signature\s*=\s*['\"]\s*([\w:.\-]+)", texto)
        if not m:
            continue
        d = re.search(r"protected\s+\$description\s*=\s*['\"]((?:[^'\"\\]|\\.)*)['\"]", texto)
        comandos.append({"nome": m.group(1), "descricao": d.group(1).strip() if d else "",
                         "arquivo": rel})
    return sorted(comandos, key=lambda c: (c["nome"], c["arquivo"]))


# ═══════════════════════════════════════════════════════════ mapa e cobertura

@lru_cache(maxsize=1)
def mapa() -> dict:
    return {
        "schema": SCHEMA,
        "projeto": config()["projeto"],
        "tabelas": coletar_banco(),
        "rotas": coletar_rotas(),
        "telas": coletar_telas(),
        "comandos": coletar_comandos(),
    }


def itens(qual: str) -> list[str]:
    """Os itens de um mapa, pela chave com que entram na cobertura."""
    return sorted(variantes(qual))


def _config_cobertura() -> dict:
    c = config().get("sistema", {}) or {}
    return {
        "status": c.get("status_que_contam", ["verificado"]),
        "ignorar": c.get("ignorar", {}),
        "rotas_por_controlador": bool(c.get("rotas_por_controlador", False)),
    }


def _controlador_da_acao(acao: str) -> str:
    """`NotaController@index` e `NotaController` (invocável) → `NotaController`."""
    nome = acao.partition("@")[0]
    return nome if re.fullmatch(r"[A-Za-z_]\w*", nome) else ""


@lru_cache(maxsize=1)
def citacoes() -> dict[str, list[str]]:
    """termo em código (`` `x` ``) → documentos canônicos que o citam, por status aceito.

    Só conta citação em código: nome de tabela solto em prosa casa com palavra comum
    (`users`, `log`) e inflaria a cobertura. Derivados, moldes e arquivo morto não contam
    — um mapa gerado cita tudo e provaria uma cobertura que ninguém escreveu.
    """
    cfg = config()
    aceitos = set(_config_cobertura()["status"])
    dir_ger = cfg.get("gerado", {}).get("diretorio", "docs/gerado").strip("/")
    fora = [dir_ger] + list(cfg["acervos"].get("ignorar", []))
    achados: dict[str, set[str]] = {}
    for f in markdowns(acervo()):
        rel = relativo(f)
        partes = Path(rel).parts
        if comeca_com(rel, fora) or "_templates" in partes or "_arquivo" in partes:
            continue
        texto = Path(f).read_text(encoding="utf-8", errors="replace")
        fm = frontmatter(texto)
        if not fm or fm.get("status") not in aceitos:
            continue
        for trecho in re.findall(r"`([^`\n]+)`", texto):
            t = trecho.strip()
            termos = {t, t.lower()}
            # `resources/views/notas/index.blade.php` e `notas/index` citam a tela `notas.index`.
            view = re.sub(r"^(?:\./)?(?:resources/views/)?", "", t)
            view = re.sub(r"\.blade\.php$", "", view)
            if "/" in view and " " not in view:
                termos.add(view.strip("/").replace("/", "."))
            # `fgsimples.tbparorig` cita a tabela `tbparorig`.
            if re.fullmatch(r"[\w$]+\.[\w$]+", t):
                termos.add("tabela:" + t.rpartition(".")[2].lower())
            # `NotaController`, `App\Http\Controllers\NotaController` e
            # `app/Http/Controllers/NotaController.php` citam o controlador `NotaController`.
            classe = re.fullmatch(r"(?:[\w.\-]+[\\/])*([A-Za-z_]\w*)(?:\.php)?(?:::class)?", t)
            if classe and ("/" in t or "\\" in t or t.endswith(("Controller", "::class"))):
                termos.add("controlador:" + classe.group(1))
            for termo in termos:
                achados.setdefault(termo, set()).add(rel)
    return {k: sorted(v) for k, v in achados.items()}


def variantes(qual: str) -> dict[str, set[str]]:
    """Para cada item do mapa, as grafias que contam como citação num documento."""
    m = mapa()
    out: dict[str, set[str]] = {}
    if qual == "tabelas":
        for t in m["tabelas"]:
            out[t["nome"]] = {t["nome"], "tabela:" + t["nome"]}
    elif qual == "rotas":
        por_controlador = _config_cobertura()["rotas_por_controlador"]
        for r in m["rotas"]:
            v = out.setdefault(chave_da_rota(r), set())
            v |= {chave_da_rota(r), r["uri"], f"{r['metodo']} {r['uri']}", r["uri"].lstrip("/")}
            if "@" in r["acao"]:
                v.add(r["acao"])
            # Opcional: quem documenta o controlador documenta as rotas que ele atende.
            # Citar centenas de rotas uma a uma polui o documento sem dizer mais.
            if por_controlador and (controlador := _controlador_da_acao(r["acao"])):
                v.add("controlador:" + controlador)
            v.discard("")
            v.discard("/")
    elif qual == "telas":
        for t in m["telas"]:
            if t["tipo"] == "tela":
                out[t["nome"]] = {t["nome"], t["arquivo"]}
    elif qual == "comandos":
        for c in m["comandos"]:
            out[c["nome"]] = {c["nome"]}
    else:
        raise ValueError(f"mapa desconhecido: {qual}")
    return out


def sem_documento(qual: str) -> list[str]:
    cit = citacoes()
    ignorar = [re.compile(p) for p in _config_cobertura()["ignorar"].get(qual, [])]
    faltam = []
    for nome, grafias in sorted(variantes(qual).items()):
        if any(rx.search(nome) for rx in ignorar):
            continue
        if not any(g in cit or g.lower() in cit for g in grafias):
            faltam.append(nome)
    return faltam


# ═══════════════════════════════════════════════════════════ extratores (markdown)

def _cel(texto: str) -> str:
    return (texto or "").replace("|", "\\|").replace("\n", " ").strip()


_LIMITES = (
    "> **Leitura estática do repositório** — o projeto não foi executado e nenhum banco foi\n"
    "> consultado. Fica de fora o que não está no código versionado: tabela criada à mão no\n"
    "> servidor, coluna alterada fora de migração, rota registrada em tempo de execução.\n"
    "> Este mapa diz **o que existe**; **para que serve** é documento escrito e verificado.\n\n"
)


def extrator_mapa_banco(_c: dict) -> tuple[str, str]:
    tabelas = mapa()["tabelas"]
    corpo = _LIMITES
    if not tabelas:
        return ("Mapa do banco de dados", corpo + "Nenhuma definição de tabela encontrada no repositório.\n")
    corpo += ("Colunas na ordem de declaração. `Descrição` vem do comentário do próprio código\n"
              "(`->comment()`, `COMMENT ON`, ou `-- ...` na linha da coluna); vazia quando o código não diz.\n\n"
              "| Tabela | Esquema | Colunas | Origem | Model |\n|---|---|---:|---|---|\n")
    for t in tabelas:
        corpo += (f"| [`{t['nome']}`](#{t['nome']}) | {_cel(', '.join(t['esquemas'])) or '—'} | "
                  f"{len(t['colunas'])} | {', '.join(t['origens'])} | "
                  f"{_cel(', '.join(sorted({m.split(' ')[0] for m in t['modelos']}))) or '—'} |\n")
    com_colunas = sum(1 for t in tabelas if t["colunas"])
    corpo += (f"\n**Total: {len(tabelas)} tabelas — {com_colunas} com colunas lidas, "
              f"{sum(len(t['colunas']) for t in tabelas)} colunas.**\n")
    for t in tabelas:
        corpo += f"\n## {t['nome']}\n\n"
        if t["comentario"]:
            corpo += f"{_cel(t['comentario'])}\n\n"
        if t["fontes"]:
            corpo += "Definida em: " + ", ".join(f"`{f}`" for f in t["fontes"][:6])
            corpo += (f" e mais {len(t['fontes']) - 6}" if len(t["fontes"]) > 6 else "") + "\n\n"
        if t["modelos"]:
            corpo += "Model: " + ", ".join(f"`{m}`" for m in t["modelos"]) + "\n\n"
        if len(t["esquemas"]) > 1:
            corpo += ("> Este nome existe em mais de um esquema ("
                      + ", ".join(f"`{e}`" for e in t["esquemas"])
                      + "): as colunas abaixo **somam** as definições de todos. "
                        "Confira na fonte qual coluna é de qual esquema.\n\n")
        if t["origens"] == ["teste"]:
            corpo += ("> Definida só em arquivo de teste: pode ser um recorte da tabela real, "
                      "com menos colunas que o banco.\n\n")
        if not t["colunas"]:
            corpo += "_Colunas não encontradas no repositório._\n"
            continue
        corpo += "| Coluna | Tipo | Nulo | Descrição |\n|---|---|:-:|---|\n"
        for c in t["colunas"]:
            nulo = "—" if c["nulo"] is None else ("sim" if c["nulo"] else "não")
            corpo += f"| `{c['nome']}` | {_cel(c['tipo']) or '—'} | {nulo} | {_cel(c['comentario'])} |\n"
    return ("Mapa do banco de dados", corpo)


def extrator_mapa_rotas(_c: dict) -> tuple[str, str]:
    rotas = mapa()["rotas"]
    corpo = _LIMITES
    if not rotas:
        return ("Mapa de rotas", corpo + "Nenhuma rota encontrada em `routes/`.\n")
    corpo += ("Prefixo e nome incluem o que a rota herda dos grupos do MESMO arquivo. Prefixo\n"
              "aplicado de fora (provider, `bootstrap/app.php`) não aparece, salvo `/api` de `routes/api.php`.\n"
              "URI ou nome com `$variável` é rota montada em laço: o valor só existe em execução.\n\n"
              "| Método | URI | Nome | Ação | Middleware | Fonte |\n|---|---|---|---|---|---|\n")
    for r in rotas:
        corpo += (f"| {r['metodo']} | `{_cel(r['uri'])}` | {('`' + _cel(r['nome']) + '`') if r['nome'] else '—'} | "
                  f"{('`' + _cel(r['acao']) + '`') if r['acao'] else '—'} | "
                  f"{_cel(', '.join(r['middleware'])) or '—'} | `{r['fonte']}` |\n")
    com_nome = sum(1 for r in rotas if r["nome"])
    corpo += f"\n**Total: {len(rotas)} rotas — {com_nome} com nome.**\n"
    return ("Mapa de rotas", corpo)


def extrator_mapa_telas(_c: dict) -> tuple[str, str]:
    telas = mapa()["telas"]
    corpo = _LIMITES
    if not telas:
        return ("Mapa de telas", corpo + "Nenhuma view em `resources/views/` nem página em "
                                         "`resources/js/pages/`.\n")
    corpo += ("`tela` é view que pode ser a página de alguém; `apoio` é layout, componente, parcial,\n"
              "e-mail ou PDF. `Chamada por` lista os arquivos que citam a view com `view('...')`.\n"
              "Nome com `/` (`pasta/Pagina`) é página de Inertia em `resources/js/pages/`, chamada\n"
              "com `Inertia::render('...')`.\n\n"
              "| View | Tipo | Chamada por |\n|---|---|---|\n")
    for t in telas:
        quem = ", ".join(f"`{q}`" for q in t["chamada_por"][:4])
        quem += f" e mais {len(t['chamada_por']) - 4}" if len(t["chamada_por"]) > 4 else ""
        corpo += f"| `{t['nome']}` | {t['tipo']} | {quem or '—'} |\n"
    n = sum(1 for t in telas if t["tipo"] == "tela")
    orfas = sum(1 for t in telas if t["tipo"] == "tela" and not t["chamada_por"])
    corpo += (f"\n**Total: {len(telas)} views — {n} telas, {len(telas) - n} de apoio. "
              f"{orfas} telas sem chamada direta encontrada.**\n")
    return ("Mapa de telas", corpo)


def extrator_mapa_comandos(_c: dict) -> tuple[str, str]:
    comandos = mapa()["comandos"]
    if not comandos:
        return ("Mapa de comandos", "Nenhum comando com `$signature` encontrado.\n")
    corpo = "| Comando | Descrição (do código) | Arquivo |\n|---|---|---|\n"
    for c in comandos:
        corpo += f"| `{c['nome']}` | {_cel(c['descricao']) or '—'} | `{c['arquivo']}` |\n"
    corpo += f"\n**Total: {len(comandos)} comandos.**\n"
    return ("Mapa de comandos", corpo)


def extrator_cobertura_sistema(_c: dict) -> tuple[str, str]:
    """O que existe no sistema e nenhum documento aceito cita. É a fila de trabalho de
    quem documenta — e o número que a catraca congela."""
    status = "`, `".join(_config_cobertura()["status"])
    corpo = (
        "Item do mapa **citado** = o nome aparece em código (`` `nome` ``) em pelo menos um\n"
        f"documento canônico com status `{status}`. Citar não é descrever: este número é o\n"
        "**teto** da cobertura, e serve para achar o que ninguém mencionou.\n\n"
    )
    if _config_cobertura()["rotas_por_controlador"]:
        corpo += ("Rotas contam **por controlador**: citar `NotaController` (ou o arquivo dele)\n"
                  "cobre todas as rotas que esse controlador atende.\n\n")
    corpo += "| Mapa | Itens | Citados | Sem documento |\n|---|---:|---:|---:|\n"
    faltas: dict[str, list[str]] = {}
    for qual in MAPAS:
        todos = itens(qual)
        faltas[qual] = sem_documento(qual)
        corpo += f"| {qual} | {len(todos)} | {len(todos) - len(faltas[qual])} | {len(faltas[qual])} |\n"
    for qual in MAPAS:
        if faltas[qual]:
            corpo += f"\n## {qual} sem documento ({len(faltas[qual])})\n\n"
            corpo += "\n".join(f"- `{n}`" for n in faltas[qual]) + "\n"
    return ("Cobertura do sistema pela documentação", corpo)


EXTRATORES = {
    "mapa-banco": ("GERADO-MAPA-BANCO", extrator_mapa_banco),
    "mapa-rotas": ("GERADO-MAPA-ROTAS", extrator_mapa_rotas),
    "mapa-telas": ("GERADO-MAPA-TELAS", extrator_mapa_telas),
    "mapa-comandos": ("GERADO-MAPA-COMANDOS", extrator_mapa_comandos),
    "cobertura-sistema": ("GERADO-COBERTURA-SISTEMA", extrator_cobertura_sistema),
}
MANIFESTO = "mapa-sistema-v1.json"


def manifesto_json() -> str:
    """O mesmo mapa, para máquina: é o que uma ferramenta de agente (ex.: `mapa_do_sistema`)
    serve sem reler o repositório. Sem data e sem caminho absoluto — reprodutível."""
    return json.dumps(mapa(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def limpar_cache() -> None:
    mapa.cache_clear()
    citacoes.cache_clear()


def main(argv: list[str]) -> int:
    """`memoria sistema` — resumo no terminal; `--json` imprime o manifesto."""
    if "--json" in argv:
        print(manifesto_json(), end="")
        return 0
    m = mapa()
    print(f"Sistema `{m['projeto']}` — leitura estática do repositório\n")
    for qual in MAPAS:
        todos = itens(qual)
        falta = sem_documento(qual)
        print(f"  {qual:<9} {len(todos):>5} itens · {len(todos) - len(falta):>5} citados · "
              f"{len(falta):>5} sem documento")
    print("\nDetalhe: declare os extratores `mapa-banco`, `mapa-rotas`, `mapa-telas`,\n"
          "`mapa-comandos` e `cobertura-sistema` em `padrao.json` → `gerado.extratores`\n"
          "e rode `memoria gerar`.")
    return 0
