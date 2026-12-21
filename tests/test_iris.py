from __future__ import annotations

import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memoria_evolutiva import iris, lib


CFG = {
    "destino": "app/Iris/Ferramentas/DocumentacaoIris.php",
    "namespace": "App\\Iris\\Ferramentas",
    "produto": "maisstransp",
    "numeros": "App\\Iris\\Guardas\\ConferenciaNumeros::extrair",
    "sistema": "MAISSTransp",
    "assuntos": "regras de cada módulo (viagens, agendamentos)",
    "exemplo_busca": "viagem cancelar",
    "exemplo_documento": "FDD-0001",
    "dominios_publicos": ["gov.br", "saude.gov.br"],
}


class IrisTest(unittest.TestCase):
    def _projeto(self, cfg: dict | None) -> Path:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        tmp = Path(pasta.name)
        padrao = {"projeto": "T", "acervos": {"canonico": "docs"}, "vocabulario": {}}
        if cfg is not None:
            padrao["iris"] = {"documentacao": cfg}
        (tmp / "padrao.json").write_text(json.dumps(padrao), encoding="utf-8")
        ambiente = mock.patch.dict(os.environ, {"MEMORIA_PROJETO_RAIZ": str(tmp)})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        lib.limpar_caches()
        self.addCleanup(lib.limpar_caches)
        return tmp

    def _mudo(self, funcao, *args) -> tuple[int, str]:
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            rc = funcao(*args)
        return rc, saida.getvalue()

    def test_preenche_o_molde_inteiro(self) -> None:
        php = iris.renderizar(CFG)
        self.assertNotRegex(php, r"[«»]")
        self.assertIn("namespace App\\Iris\\Ferramentas;", php)
        self.assertIn("use App\\Iris\\Guardas\\ConferenciaNumeros;", php)
        self.assertIn("ConferenciaNumeros::extrair($texto)", php)
        self.assertIn("private const PRODUTO = 'maisstransp';", php)
        self.assertIn("private const DOMINIOS_PUBLICOS = ['gov.br', 'saude.gov.br'];", php)
        self.assertIn("class DocumentacaoIris\n", php)
        self.assertNotIn("\r", php)

    def test_quem_decide_e_a_permissao_do_sistema_e_nao_uma_lista_de_pastas(self) -> None:
        php = iris.renderizar(CFG)
        self.assertIn("public function executar(array $args, callable $podeAbrir): array", php)
        self.assertIn("public static function liberado(array $meta, callable $podeAbrir): bool", php)
        self.assertEqual(re.search(r"FORA = \[(.*?)\];", php).group(1), "'gerado/', '_templates/', '_arquivo/'")
        self.assertNotIn("PERMITIDOS", php)
        # A regra não pode ser afrouxada por configuração do servidor.
        self.assertNotIn("config(", php)

    def test_classe_e_conferencia_com_outro_nome(self) -> None:
        cfg = dict(CFG, namespace="App\\Iris\\Tools", numeros="App\\Iris\\Guards\\NumberCheck::extract", numeros_campo="value")
        php = iris.renderizar(cfg)
        self.assertIn("use App\\Iris\\Guards\\NumberCheck;", php)
        self.assertIn("round(abs($n['value']), 6), NumberCheck::extract($texto))", php)

    def test_aspas_e_barra_do_texto_nao_quebram_a_string_php(self) -> None:
        php = iris.renderizar(dict(CFG, assuntos="regras d'água e C:\\temp"))
        self.assertIn("regras d\\'água e C:\\\\temp", php)

    def test_recusa_valor_que_injetaria_codigo(self) -> None:
        for chave, valor in (
            ("namespace", "App; system('x')"),
            ("produto", "x'; evil();//"),
            ("numeros", "ConferenciaNumeros::extrair"),
            ("numeros", "App\\X::extrair()"),
            ("dominios_publicos", ["gov.br', 'evil.com"]),
            ("assuntos", "linha\nnova"),
            ("classe", "A B"),
        ):
            with self.subTest(chave=chave), self.assertRaises(iris.IrisErro):
                iris.renderizar(dict(CFG, **{chave: valor}))

    def test_destino_fora_do_projeto_e_recusado(self) -> None:
        self._projeto(dict(CFG, destino="../fora.php"))
        rc, saida = self._mudo(iris.main, ["gerar"])
        self.assertEqual(rc, 2)
        self.assertIn("dentro do projeto", saida)

    def test_gerar_grava_e_verificar_aceita(self) -> None:
        tmp = self._projeto(CFG)
        self.assertEqual(self._mudo(iris.main, ["verificar"])[0], 1, "sem o arquivo, reprova")
        self.assertEqual(self._mudo(iris.main, ["gerar"])[0], 0)
        arquivo = tmp / CFG["destino"]
        self.assertEqual(arquivo.read_text(encoding="utf-8"), iris.renderizar(CFG))
        self.assertEqual(self._mudo(iris.main, ["verificar"])[0], 0)

    def test_arquivo_editado_a_mao_reprova(self) -> None:
        tmp = self._projeto(CFG)
        self._mudo(iris.main, ["gerar"])
        arquivo = tmp / CFG["destino"]
        arquivo.write_text(arquivo.read_text(encoding="utf-8").replace("'funcional/', ", "'funcional/', 'runbooks/', "), encoding="utf-8")
        rc, saida = self._mudo(iris.main, ["verificar"])
        self.assertEqual(rc, 1)
        self.assertIn("difere do que a biblioteca gera", saida)

    def test_fim_de_linha_do_windows_nao_reprova(self) -> None:
        tmp = self._projeto(CFG)
        self._mudo(iris.main, ["gerar"])
        arquivo = tmp / CFG["destino"]
        arquivo.write_bytes(arquivo.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self._mudo(iris.main, ["verificar"])[0], 0)

    def test_projeto_sem_iris_nao_e_cobrado(self) -> None:
        self._projeto(None)
        self.assertEqual(self._mudo(iris.main, ["verificar"])[0], 0)
        self.assertEqual(self._mudo(iris.main, ["gerar"])[0], 0)


if __name__ == "__main__":
    unittest.main()
