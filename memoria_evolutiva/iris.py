"""Ferramenta `documentacao` da Iris: uma fonte só para todos os sistemas.

A ferramenta que deixa a Iris de um sistema ler o ``docs/`` nasceu copiada de sistema
em sistema, e as cópias divergiram: em dezembro de 2026 havia quatro, com até 128
linhas de diferença entre si, e cinco sistemas sem nenhuma. Regra de liberação que
difere de um sistema para outro é o tipo de erro que só aparece quando um documento
interno chega a quem não devia.

Aqui a ferramenta vira um molde do pacote. O que muda entre sistemas (namespace, nome
do produto, assuntos, domínios públicos) fica em ``iris.documentacao`` do
``padrao.json``; o resto é igual para todos. ``memoria iris gerar`` escreve o arquivo e
``memoria iris verificar`` reprova quando o arquivo do projeto difere do que o molde
gera, então editar a cópia à mão falha o build em vez de virar bifurcação.

O molde é PHP porque os sistemas são Laravel; nada aqui executa PHP.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from .lib import bytes_canonicos, config, pacote, raiz, titulo


MOLDE = "moldes/iris/DocumentacaoIris.php.molde"

_RX_NAMESPACE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\\[A-Za-z_][A-Za-z0-9_]*)*")
_RX_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_RX_PRODUTO = re.compile(r"[a-z0-9][a-z0-9-]{1,40}")
_RX_DOMINIO = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}")
_RX_MARCADOR = re.compile(r"«[A-Z_]+»")

# Texto que vai para dentro de uma string PHP entre aspas simples, numa linha só.
_TEXTOS = {
    "sistema": 60,
    "assuntos": 400,
    "exemplo_busca": 80,
    "exemplo_documento": 40,
}


class IrisErro(RuntimeError):
    pass


def _cfg() -> dict | None:
    bloco = config().get("iris")
    if bloco is None:
        return None
    if not isinstance(bloco, dict) or not isinstance(bloco.get("documentacao"), dict):
        raise IrisErro("`iris.documentacao` precisa ser um objeto em `padrao.json`")
    return bloco["documentacao"]


def _texto(cfg: dict, chave: str, limite: int) -> str:
    valor = cfg.get(chave)
    if not isinstance(valor, str) or not valor.strip():
        raise IrisErro(f"`iris.documentacao.{chave}` é obrigatório")
    valor = valor.strip()
    if len(valor) > limite or re.search(r"[\r\n\t\x00-\x1f«»]", valor):
        raise IrisErro(f"`iris.documentacao.{chave}` precisa ser uma linha de até {limite} caracteres")
    return valor


def _php_aspas_simples(valor: str) -> str:
    return valor.replace("\\", "\\\\").replace("'", "\\'")


def _casa(rx: re.Pattern[str], valor: object) -> bool:
    return isinstance(valor, str) and rx.fullmatch(valor) is not None


def _valores(cfg: dict) -> dict[str, str]:
    namespace = cfg.get("namespace")
    if not _casa(_RX_NAMESPACE, namespace):
        raise IrisErro("`iris.documentacao.namespace` precisa ser um namespace PHP (ex.: App\\Iris\\Ferramentas)")
    classe = cfg.get("classe", "DocumentacaoIris")
    if not _casa(_RX_IDENT, classe):
        raise IrisErro("`iris.documentacao.classe` precisa ser um nome de classe PHP")
    produto = cfg.get("produto")
    if not _casa(_RX_PRODUTO, produto):
        raise IrisErro("`iris.documentacao.produto` precisa ser o slug do produto (minúsculas, dígitos e hífen)")

    numeros = cfg.get("numeros")
    partes = numeros.split("::") if isinstance(numeros, str) else []
    if len(partes) != 2 or not _casa(_RX_NAMESPACE, partes[0]) or "\\" not in partes[0] or not _casa(_RX_IDENT, partes[1]):
        raise IrisErro(
            "`iris.documentacao.numeros` precisa ser `Namespace\\Classe::metodo` "
            "(ex.: App\\Iris\\Guardas\\ConferenciaNumeros::extrair)"
        )
    campo = cfg.get("numeros_campo", "valor")
    if not _casa(_RX_IDENT, campo):
        raise IrisErro("`iris.documentacao.numeros_campo` precisa ser um identificador")

    dominios = cfg.get("dominios_publicos", ["gov.br"])
    if not isinstance(dominios, list) or not dominios or not all(_casa(_RX_DOMINIO, d) for d in dominios):
        raise IrisErro("`iris.documentacao.dominios_publicos` precisa ser lista de domínios em minúsculas")

    valores = {
        "NAMESPACE": namespace,
        "CLASSE": classe,
        "PRODUTO": produto,
        "NUMEROS_CLASSE": partes[0],
        "NUMEROS_CHAMADA": partes[0].rsplit("\\", 1)[1] + "::" + partes[1],
        "NUMEROS_CAMPO": campo,
        "DOMINIOS": ", ".join(f"'{d}'" for d in dominios),
    }
    for chave, limite in _TEXTOS.items():
        valores[chave.upper()] = _php_aspas_simples(_texto(cfg, chave, limite))
    return valores


def _destino(cfg: dict) -> Path:
    rel = cfg.get("destino")
    if not isinstance(rel, str) or not rel.strip():
        raise IrisErro("`iris.documentacao.destino` é obrigatório (caminho do arquivo PHP no projeto)")
    base = Path(raiz()).resolve()
    destino = (base / rel).resolve()
    if not destino.is_relative_to(base) or destino.suffix != ".php":
        raise IrisErro("`iris.documentacao.destino` precisa ser um arquivo .php dentro do projeto")
    return destino


def renderizar(cfg: dict) -> str:
    """Devolve o PHP da ferramenta para a configuração dada. Não toca em disco do projeto."""
    valores = _valores(cfg)
    molde = (Path(pacote()) / MOLDE).read_text(encoding="utf-8").replace("\r\n", "\n")

    def trocar(m: re.Match[str]) -> str:
        nome = m.group(0)[1:-1]
        if nome not in valores:
            raise IrisErro(f"o molde pede `{nome}`, que a biblioteca não sabe preencher")
        return valores[nome]

    return _RX_MARCADOR.sub(trocar, molde)


def gerar(silencioso: bool = False) -> int:
    cfg = _cfg()
    if cfg is None:
        if not silencioso:
            print("iris: `iris.documentacao` não está no padrao.json; nada a gerar.")
        return 0
    destino = _destino(cfg)
    conteudo = renderizar(cfg)
    if destino.is_file() and bytes_canonicos(destino.read_bytes()) == conteudo.encode("utf-8"):
        if not silencioso:
            print(f"iris: {destino.relative_to(Path(raiz()).resolve()).as_posix()} já está em dia.")
        return 0
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(conteudo, encoding="utf-8", newline="\n")
    if not silencioso:
        print(f"iris: gravado {destino.relative_to(Path(raiz()).resolve()).as_posix()}.")
    return 0


def verificar(silencioso: bool = False) -> int:
    cfg = _cfg()
    if cfg is None:
        return 0
    if not silencioso:
        titulo("Ferramenta `documentacao` da Iris")
    destino = _destino(cfg)
    rel = destino.relative_to(Path(raiz()).resolve()).as_posix()
    esperado = renderizar(cfg).encode("utf-8")
    if not destino.is_file():
        print(f"  x {rel} não existe. Rode: memoria iris gerar")
        return 1
    if bytes_canonicos(destino.read_bytes()) != esperado:
        print(
            f"  x {rel} difere do que a biblioteca gera. O arquivo não se edita à mão: "
            "mude `iris.documentacao` no padrao.json ou o molde, e rode `memoria iris gerar`."
        )
        return 1
    if not silencioso:
        print(f"  ok {rel} é o que a biblioteca gera.")
    return 0


# ─────────────────────────────────────────────────── campo `acesso` do cabeçalho

ACESSO_FIXOS = ("todos", "ninguem")
_ACOES_DE_RECURSO = ("index", "create", "store", "show", "edit", "update", "destroy")
_RX_ROTA_NOME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")


def valores_de_acesso(valor: object) -> list[str]:
    """`acesso` como lista: aceita `todos`, lista em linhas e lista na mesma linha."""
    if valor in (None, "", []):
        return []
    if isinstance(valor, str):
        valor = [p for p in valor.strip().strip("[]").split(",")]
    return [str(v).strip().strip("\"'") for v in valor if str(v).strip().strip("\"'")]


def nomes_de_rota() -> set[str]:
    """Nomes de rota do sistema, como o mapa os lê. Recurso entra como `prefixo.*`."""
    from . import sistema

    return {r["nome"] for r in sistema.coletar_rotas() if r.get("nome")}


def _rota_existe(rota: str, nomes: set[str]) -> bool:
    if rota in nomes:
        return True
    prefixo, _, acao = rota.rpartition(".")
    return bool(prefixo) and acao in _ACOES_DE_RECURSO and f"{prefixo}.*" in nomes


def problemas_de_acesso(valor: object, nomes: set[str]) -> list[str]:
    """O que está errado no `acesso` de um documento (lista vazia = nada).

    Rota que não existe é o erro que importa: o documento ficaria fechado para todo
    mundo sem ninguém perceber, porque nenhuma permissão alcança uma rota inexistente.
    """
    itens = valores_de_acesso(valor)
    if not itens:
        return ["`acesso` está vazio: use `todos`, `ninguem` ou uma lista de rotas"]
    fixos = [i for i in itens if i.lower() in ACESSO_FIXOS]
    if fixos:
        if len(itens) > 1:
            return [f"`acesso: {fixos[0]}` não se mistura com outros valores"]
        if fixos[0] not in ACESSO_FIXOS:
            return [f"`acesso` se escreve em minúsculas: `{fixos[0].lower()}`"]
        return []
    problemas = []
    if len(set(itens)) != len(itens):
        problemas.append("`acesso` tem rota repetida")
    for rota in sorted(set(itens)):
        if not _RX_ROTA_NOME.fullmatch(rota):
            problemas.append(f"`acesso` tem valor que não é nome de rota: `{rota[:40]}`")
        elif not _rota_existe(rota, nomes):
            problemas.append(
                f"`acesso` cita a rota `{rota}`, que não existe no sistema "
                "(veja docs/gerado/mapa-rotas.md)"
            )
    return problemas


def main(argv: list[str]) -> int:
    acao = argv[0] if argv else "verificar"
    if len(argv) > 1 or acao not in ("gerar", "verificar"):
        sys.stderr.write("Uso: memoria iris [gerar|verificar]\n")
        return 2
    try:
        return gerar() if acao == "gerar" else verificar()
    except IrisErro as exc:
        sys.stderr.write(f"ERRO — {exc}.\n")
        return 2
