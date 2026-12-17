from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from memoria_evolutiva import fragmentos
from memoria_evolutiva.fragmentos import _cabecalhos, _partir_texto, consultaveis
from memoria_evolutiva import __version__
from memoria_evolutiva.lib import (bytes_canonicos, hash_do_conteudo,
                                   sha256_canonico, url_sem_query)
from memoria_evolutiva import (
    agendador, autoteste, avaliacao, ciclo, contexto, executor, grafo,
    hindsight, indice, instalar, lib,
    provisao, seguranca, skill, verificacao,
)


REPOSITORIO = Path(__file__).resolve().parents[1]


class FechamentoInstalacaoTest(unittest.TestCase):
    def test_fechamento_executa_skill_verificacao_e_autoteste_na_ordem(self) -> None:
        ordem: list[str] = []
        with (
            mock.patch.object(skill, "main", side_effect=lambda _: ordem.append("skill") or 0),
            mock.patch.object(
                verificacao, "executar",
                side_effect=lambda **_: ordem.append("verificacao") or 0,
            ) as verificar,
            mock.patch.object(
                autoteste, "main", side_effect=lambda: ordem.append("autoteste") or 0,
            ),
        ):
            rc = instalar._fechar_instalacao(
                incluir_bancos=True, executar_autoteste=True,
            )

        self.assertEqual(0, rc)
        self.assertEqual(["skill", "verificacao", "autoteste"], ordem)
        verificar.assert_called_once_with(incluir_bancos=True)

    def test_fechamento_falha_fechado_e_nao_executa_etapas_posteriores(self) -> None:
        with (
            mock.patch.object(skill, "main", return_value=1),
            mock.patch.object(verificacao, "executar") as verificar,
            mock.patch.object(autoteste, "main") as testar,
        ):
            rc = instalar._fechar_instalacao(
                incluir_bancos=True, executar_autoteste=True,
            )

        self.assertEqual(1, rc)
        verificar.assert_not_called()
        testar.assert_not_called()

    def test_fechamento_respeita_somente_opt_outs_explicitos(self) -> None:
        with (
            mock.patch.object(skill, "main", return_value=0),
            mock.patch.object(verificacao, "executar", return_value=0) as verificar,
            mock.patch.object(autoteste, "main") as testar,
        ):
            rc = instalar._fechar_instalacao(
                incluir_bancos=False, executar_autoteste=False,
            )

        self.assertEqual(0, rc)
        verificar.assert_called_once_with(incluir_bancos=False)
        testar.assert_not_called()


class AutotesteSegurancaTest(unittest.TestCase):
    def test_caminho_configurado_nao_pode_escapar_da_copia_temporaria(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teste-autoteste-caminho-") as tmp:
            base = Path(tmp).resolve()
            self.assertEqual(
                Path("docs/gerado"),
                autoteste._caminho_relativo_local(
                    base, "docs/gerado", "gerado.diretorio",
                ),
            )
            with self.assertRaisesRegex(ValueError, "precisa ficar dentro"):
                autoteste._caminho_relativo_local(
                    base, base.parent / "fora.json", "grafo.arquivo",
                )
            with self.assertRaisesRegex(ValueError, "precisa ficar dentro"):
                autoteste._caminho_relativo_local(
                    base, "../fora.json", "grafo.arquivo",
                )


class NomeProjetoAutomaticoTest(unittest.TestCase):
    def test_nome_novo_vem_da_pasta_e_identidade_existente_e_preservada(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teste-nome-projeto-") as tmp:
            projeto = Path(tmp) / "nome-da-pasta"
            projeto.mkdir()

            self.assertEqual(
                "nome-da-pasta", instalar._nome_projeto(str(projeto), None),
            )
            (projeto / "padrao.json").write_text(
                json.dumps({"projeto": "identidade-estavel"}), encoding="utf-8",
            )
            self.assertEqual(
                "identidade-estavel", instalar._nome_projeto(str(projeto), None),
            )
            self.assertEqual(
                "sobrescrita-explicita",
                instalar._nome_projeto(str(projeto), "sobrescrita-explicita"),
            )

    def test_instalacao_real_nao_exige_nome_repetido(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teste-instalar-sem-nome-") as tmp:
            projeto = Path(tmp) / "meu-projeto"
            (projeto / "src").mkdir(parents=True)
            (projeto / "src/app.py").write_text("print('ok')\n", encoding="utf-8")
            env = os.environ.copy()
            env["PYTHONPATH"] = str(REPOSITORIO) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONUTF8"] = "1"

            resultado = subprocess.run(
                [sys.executable, "-m", "memoria_evolutiva", "install",
                 "--sem-bancos", "--sem-agendamento", "--sem-autoteste"],
                cwd=projeto, env=env, capture_output=True, text=True,
                encoding="utf-8", timeout=120,
            )

            self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
            configuracao = json.loads(
                (projeto / "padrao.json").read_text(encoding="utf-8")
            )
            self.assertEqual("meu-projeto", configuracao["projeto"])
            self.assertEqual("src", configuracao["gerado"]["raiz"])
            self.assertIn("Estrutura do padrão — meu-projeto", resultado.stdout)

    def test_raiz_do_codigo_e_detectada_sem_parametro(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teste-raiz-codigo-") as tmp:
            projeto = Path(tmp) / "projeto"
            (projeto / "src").mkdir(parents=True)
            (projeto / "src/app.py").write_text("print('src')\n", encoding="utf-8")

            self.assertEqual("src", instalar._raiz_codigo(str(projeto), None))

            (projeto / "scripts").mkdir()
            (projeto / "scripts/job.py").write_text("print('job')\n", encoding="utf-8")
            self.assertEqual(".", instalar._raiz_codigo(str(projeto), None))

            (projeto / "padrao.json").write_text(
                json.dumps({"gerado": []}), encoding="utf-8",
            )
            self.assertEqual(".", instalar._raiz_codigo(str(projeto), None))

            (projeto / "padrao.json").write_text(
                json.dumps({"gerado": {"raiz": "codigo-personalizado"}}),
                encoding="utf-8",
            )
            self.assertEqual(
                "codigo-personalizado", instalar._raiz_codigo(str(projeto), None),
            )


class CliEmProjetoTemporario(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="teste-memoria-")
        self.projeto = Path(self._tmp.name) / "projeto"
        (self.projeto / "src").mkdir(parents=True)
        (self.projeto / "src/exemplo.php").write_text("<?php echo 'ok';\n", encoding="utf-8")
        (self.projeto / ".gitignore").write_text("privado/\n", encoding="utf-8")

        for args in (
            ["instalar", "--projeto=fixture", "--codigo=src", "--sem-bancos",
             "--sem-autoteste"],
            ["gerar"],
            ["catraca", "--medir"],
        ):
            r = self.cli(*args)
            self.assertEqual(0, r.returncode, r.stdout + r.stderr)
            if args[0] == "instalar":
                self.saida_instalacao = r.stdout

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def cli(self, *args: str, ambiente: dict[str, str] | None = None,
            texto: bool = True) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPOSITORIO) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUTF8"] = "1"
        if ambiente:
            env.update(ambiente)
        return subprocess.run(
            [sys.executable, "-m", "memoria_evolutiva", *args],
            cwd=self.projeto,
            env=env,
            capture_output=True,
            text=texto,
            encoding="utf-8" if texto else None,
            # Em Windows, criação e remoção de muitas árvores temporárias pode ser
            # atrasada por antivírus/indexador. O produto tem time-outs próprios; este
            # limite serve apenas para impedir travamento da suíte.
            timeout=120,
        )

    def preparar_git(self) -> str:
        for comando in (
            ["git", "init"],
            ["git", "config", "user.email", "teste@example.invalid"],
            ["git", "config", "user.name", "Teste"],
            ["git", "add", "."],
            ["git", "commit", "-m", "fixture"],
        ):
            resultado = subprocess.run(
                comando, cwd=self.projeto, capture_output=True, text=True,
                encoding="utf-8", timeout=30,
            )
            self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.projeto, capture_output=True,
            text=True, encoding="utf-8", check=True, timeout=30,
        ).stdout.strip()

    def test_validar_reprova_derivado_ausente_sem_recria_lo(self) -> None:
        derivado = self.projeto / "docs/gerado/cadeia-documentos.md"
        derivado.unlink()

        r = self.cli("validar")

        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("derivado ausente", r.stdout)
        self.assertFalse(derivado.exists(), "validar não pode recriar o que verifica")

    def test_validar_reprova_derivado_extra_sem_remove_lo(self) -> None:
        extra = self.projeto / "docs/gerado/obsoleto.md"
        extra.write_text("# derivado sem dono\n", encoding="utf-8")

        r = self.cli("validar")

        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("sem extrator declarado", r.stdout)
        self.assertTrue(extra.exists(), "validar não pode remover o que verifica")

    def test_validar_reprova_edicao_sem_desfaze_la(self) -> None:
        derivado = self.projeto / "docs/gerado/mapa-diretorios.md"
        alterado = derivado.read_text(encoding="utf-8") + "\nlinha intrusa\n"
        derivado.write_text(alterado, encoding="utf-8")

        r = self.cli("validar")

        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("editado à mão", r.stdout)
        self.assertEqual(alterado, derivado.read_text(encoding="utf-8"))

    def test_cli_nao_quebra_quando_saida_cp1252_nao_representa_unicode(self) -> None:
        r = self.cli(
            "validar",
            ambiente={"PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252:strict"},
            texto=False,
        )

        saida = r.stdout + r.stderr
        self.assertEqual(0, r.returncode, saida.decode("cp1252", errors="replace"))
        self.assertNotIn(b"UnicodeEncodeError", saida)

    def test_instalar_padrao_exige_hindsight_e_graphify(self) -> None:
        r = self.cli("instalar", "--projeto=fixture", "--codigo=src", "--adiar-bancos")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

        configuracao = json.loads((self.projeto / "padrao.json").read_text(encoding="utf-8"))
        self.assertEqual("externo", configuracao["acervos"]["indice"])
        self.assertTrue(configuracao["memoria"]["ativo"])
        self.assertTrue(configuracao["memoria"]["obrigatorio"])
        self.assertEqual("hindsight", configuracao["memoria"]["ferramenta"])
        self.assertTrue(configuracao["grafo"]["ativo"])
        self.assertTrue(configuracao["grafo"]["obrigatorio"])
        self.assertEqual("graphify", configuracao["grafo"]["ferramenta"])
        self.assertEqual("127.0.0.1", configuracao["contexto"]["http_host"])
        self.assertEqual([], json.loads(self.cli(
            "contexto", "--pergunta=inexistentezz", "--perfil=atendimento",
            "--produto=produto-a", "--tenant=tenant-a", "--json"
        ).stdout)["acoes_permitidas"])
        self.assertEqual(
            ["docs/_arquivo/", "docs/_templates/"],
            configuracao["catraca"]["contadores"][0]["excluir"],
        )
        gitignore = (self.projeto / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("privado/", gitignore)
        self.assertIn("graphify-out/cache/", gitignore)
        self.assertIn(".memoria/executor/", gitignore)
        self.assertIn(".memoria/agendador/", gitignore)
        self.assertTrue(configuracao["executor"]["ativo"])
        self.assertEqual([], configuracao["executor"]["capacidades_permitidas"])
        self.assertFalse(configuracao["executor"]["publicacao_automatica"])
        self.assertTrue(configuracao["ciclo"]["ativo"])
        self.assertTrue(configuracao["ciclo"]["auto_reparar_no_inicio"])
        self.assertTrue(configuracao["ciclo"]["iniciar_hindsight_embed"])
        self.assertEqual("somente-bancos-locais", configuracao["ciclo"]["mutacao_externa"])
        self.assertFalse(configuracao["ciclo"]["publicacao_automatica"])
        self.assertTrue(configuracao["agendamento"]["ativo"])
        self.assertTrue(configuracao["agendamento"]["registrar_na_instalacao"])
        self.assertEqual("diaria", configuracao["agendamento"]["frequencia"])
        self.assertEqual("02:15", configuracao["agendamento"]["horario_local"])
        self.assertEqual("proibido", configuracao["agendamento"]["banco_negocio"])
        self.assertFalse(configuracao["agendamento"]["publicacao_automatica"])
        self.assertTrue(configuracao["avaliacao"]["ativo"])
        for caminho in (
            "docs/avaliacao/casos-rag-v1.json",
            "docs/politicas/baseline-rag-v1.json",
            "docs/gerado/relatorio-avaliacao-rag-v1.json",
            "docs/gerado/manifesto-avaliacao-rag-v1.json",
        ):
            self.assertTrue((self.projeto / caminho).is_file(), caminho)

    def test_avaliacao_mede_perfis_bloqueia_adulteracao_e_registra_drift(self) -> None:
        verificada = self.cli("avaliar", "verificar", "--json")
        payload = json.loads(verificada.stdout)
        self.assertEqual(0, verificada.returncode, verificada.stdout + verificada.stderr)
        relatorio = payload["relatorio"]
        self.assertTrue(relatorio["gate"]["aprovado"])
        self.assertFalse(relatorio["prontidao"]["atendimento"]["pronta"])
        self.assertEqual(
            "sem_corpus_positivo_autorizado",
            relatorio["prontidao"]["atendimento"]["motivo"],
        )
        self.assertEqual(1.0, relatorio["metricas"]["global"]["hit_3"])
        self.assertEqual(1.0, relatorio["metricas"]["global"]["cobertura_citacao"])
        self.assertEqual(0.0, relatorio["metricas"]["global"]["sem_fonte"])
        self.assertEqual(
            {"atendimento", "automacao", "engenharia"},
            set(relatorio["metricas"]["por_categoria"]),
        )

        caminho_relatorio = self.projeto / "docs/gerado/relatorio-avaliacao-rag-v1.json"
        original = caminho_relatorio.read_bytes()
        caminho_relatorio.write_bytes(original + b"\n")
        adulterada = self.cli("avaliar", "verificar", "--json")
        self.assertEqual(1, adulterada.returncode, adulterada.stdout + adulterada.stderr)
        self.assertEqual(original + b"\n", caminho_relatorio.read_bytes())

        self.assertEqual(0, self.cli("avaliar", "gerar").returncode)
        configuracao_path = self.projeto / "padrao.json"
        configuracao = json.loads(configuracao_path.read_text(encoding="utf-8"))
        configuracao["rag"]["embedding_modelo"] = "modelo-local-v2"
        configuracao_path.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n", encoding="utf-8"
        )
        self.assertEqual(0, self.cli("fragmentos", "gerar").returncode)
        drift = self.cli("avaliar", "gerar", "--json")
        drift_payload = json.loads(drift.stdout)
        self.assertEqual(0, drift.returncode, drift.stdout + drift.stderr)
        self.assertTrue(drift_payload["relatorio"]["drift"]["perfil_rag_alterado"])
        self.assertEqual(0.0, drift_payload["relatorio"]["drift"]["global"]["hit_3"])
        self.assertTrue(
            drift_payload["relatorio"]["drift"]["componentes_rag"]
            ["embedding_modelo"]["alterado"]
        )

        baseline = self.projeto / "docs/politicas/baseline-rag-v1.json"
        baseline_antes = baseline.read_bytes()
        baseline_ambigua = json.loads(baseline_antes.decode("utf-8"))
        baseline_ambigua["campo_ambiguo"] = True
        sem_assinatura = {
            chave: valor for chave, valor in baseline_ambigua.items()
            if chave != "assinatura"
        }
        baseline_ambigua["assinatura"] = hashlib.sha256(json.dumps(
            sem_assinatura, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        baseline.write_text(
            json.dumps(baseline_ambigua, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        self.assertEqual(1, self.cli("avaliar", "verificar").returncode)
        baseline.write_bytes(baseline_antes)

        corpus = self.projeto / "docs/avaliacao/casos-rag-v1.json"
        casos = json.loads(corpus.read_text(encoding="utf-8"))
        casos["casos"][0]["pergunta"] += " alterada"
        corpus.write_text(
            json.dumps(casos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        bloqueada = self.cli("avaliar", "gerar", "--json")
        self.assertEqual(1, bloqueada.returncode, bloqueada.stdout + bloqueada.stderr)
        self.assertEqual(baseline_antes, baseline.read_bytes())
        casos["casos"][0]["fontes_esperadas"] = ["docs/INEXISTENTE.md"]
        corpus.write_text(
            json.dumps(casos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        remedicao_ruim = self.cli("avaliar", "medir", "--json")
        self.assertEqual(1, remedicao_ruim.returncode, remedicao_ruim.stdout + remedicao_ruim.stderr)
        self.assertIn("não é permitido medir baseline reprovado", remedicao_ruim.stdout)
        self.assertEqual(baseline_antes, baseline.read_bytes())

        for caso in casos["casos"]:
            caso["fontes_esperadas"] = []
            caso["termos_esperados"] = []
            caso["espera_sem_fonte"] = True
        corpus.write_text(
            json.dumps(casos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        sem_positivos = self.cli("avaliar", "medir", "--json")
        self.assertEqual(1, sem_positivos.returncode, sem_positivos.stdout)
        self.assertIn("caso positivo de engenharia e de automacao", sem_positivos.stdout)
        self.assertEqual(baseline_antes, baseline.read_bytes())

    def test_baseline_legada_crlf_nao_exige_remedicao_sem_mudanca_real(self) -> None:
        corpus_path = self.projeto / "docs/avaliacao/casos-rag-v1.json"
        corpus_crlf = corpus_path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        corpus_path.write_bytes(corpus_crlf)
        baseline_path = self.projeto / "docs/politicas/baseline-rag-v1.json"
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        baseline["corpus_sha256"] = hashlib.sha256(corpus_crlf).hexdigest()
        sem_assinatura = {
            chave: valor for chave, valor in baseline.items() if chave != "assinatura"
        }
        baseline["assinatura"] = hashlib.sha256(json.dumps(
            sem_assinatura, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        baseline_path.write_text(
            json.dumps(baseline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        baseline_antes = baseline_path.read_bytes()

        gerada = self.cli("avaliar", "gerar", "--json")

        self.assertEqual(0, gerada.returncode, gerada.stdout + gerada.stderr)
        self.assertEqual(baseline_antes, baseline_path.read_bytes())

    def test_executor_documenta_em_worktree_retorna_e_nao_duplica_run(self) -> None:
        base = self.preparar_git()
        ambiente_interrompido = {
            "MEMORIA_EXECUTOR_INTERROMPER_APOS": "executar-acao",
        }

        primeira = self.cli(
            "executar", "--run-id=cron-doc-001", "--acao=documentar", "--json",
            ambiente=ambiente_interrompido,
        )
        payload_primeiro = json.loads(primeira.stdout)
        self.assertEqual(75, primeira.returncode, primeira.stdout + primeira.stderr)
        self.assertEqual("interrompido", payload_primeiro["status"])
        checkpoint = payload_primeiro["checkpoints"]["executar-acao"]["concluido_em"]

        retomada = self.cli(
            "executar", "--run-id=cron-doc-001", "--acao=documentar", "--json",
        )
        payload = json.loads(retomada.stdout)
        self.assertEqual(0, retomada.returncode, retomada.stdout + retomada.stderr)
        self.assertTrue(payload["ok"])
        self.assertEqual("concluido", payload["status"])
        self.assertEqual(checkpoint, payload["checkpoints"]["executar-acao"]["concluido_em"])
        self.assertEqual("git-worktree-branch-v1", payload["isolamento"])
        self.assertTrue(payload["branch"].startswith("memoria/run-"))
        self.assertTrue(Path(payload["worktree"]).is_dir())
        self.assertTrue(Path(payload["diff"]["patch"]).is_file())
        self.assertTrue(payload["diff"]["arquivos"])
        self.assertFalse(payload["publicado"])
        self.assertFalse(payload["commit_criado"])
        self.assertEqual([], payload["mutacoes_externas"])
        self.assertEqual(base, subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.projeto, capture_output=True,
            text=True, encoding="utf-8", check=True, timeout=30,
        ).stdout.strip())
        self.assertEqual("", subprocess.run(
            ["git", "status", "--porcelain"], cwd=self.projeto, capture_output=True,
            text=True, encoding="utf-8", check=True, timeout=30,
        ).stdout.strip())

        estado = self.projeto / ".memoria/executor/runs/cron-doc-001.json"
        antes = estado.read_bytes()
        repetida = self.cli(
            "executar", "--run-id=cron-doc-001", "--acao=documentar", "--json",
        )
        replay = json.loads(repetida.stdout)
        self.assertEqual(0, repetida.returncode, repetida.stdout + repetida.stderr)
        self.assertTrue(replay["replay"])
        self.assertEqual(antes, estado.read_bytes())
        self.assertEqual(payload["diff"]["patch_sha256"], replay["diff"]["patch_sha256"])

    def test_executor_verifica_read_only_e_lock_bloqueia_concorrencia(self) -> None:
        self.preparar_git()
        resultado = self.cli(
            "executar", "--run-id=cron-check-001", "--acao=verificar", "--json",
        )
        payload = json.loads(resultado.stdout)
        self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertEqual("raiz-somente-leitura", payload["isolamento"])
        self.assertIsNone(payload["branch"])
        self.assertIsNone(payload["diff"])

        lock = self.projeto / ".memoria/executor/lock.json"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({
            "schema": 1,
            "run_id": "outro-run",
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "token": "ocupado",
            "timestamp": time.time(),
        }), encoding="utf-8")
        concorrente = self.cli(
            "executar", "--run-id=cron-check-002", "--acao=verificar", "--json",
        )
        bloqueio = json.loads(concorrente.stdout)
        self.assertEqual(73, concorrente.returncode, concorrente.stdout + concorrente.stderr)
        self.assertEqual("recusado", bloqueio["status"])
        self.assertIn("execução concorrente", bloqueio["erro"])
        self.assertTrue(lock.is_file())

    def test_executor_nega_capacidade_nao_preconcedida_sem_efeito(self) -> None:
        self.preparar_git()
        resultado = self.cli(
            "executar", "--run-id=cron-cap-001", "--acao=documentar",
            "--capacidades=sincronizar-bancos", "--json",
        )
        payload = json.loads(resultado.stdout)
        self.assertEqual(3, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertFalse(payload["ok"])
        self.assertEqual([], payload["mutacoes_externas"])
        self.assertFalse((self.projeto / ".memoria/executor/runs/cron-cap-001.json").exists())
        branches = subprocess.run(
            ["git", "branch", "--list", "memoria/run-*"], cwd=self.projeto,
            capture_output=True, text=True, encoding="utf-8", check=True, timeout=30,
        ).stdout.strip()
        self.assertEqual("", branches)

    def test_executor_recusa_estado_adulterado_sem_escapar_do_worktree(self) -> None:
        self.preparar_git()
        interrompida = self.cli(
            "executar", "--run-id=cron-adulterado-001", "--acao=documentar", "--json",
            ambiente={"MEMORIA_EXECUTOR_INTERROMPER_APOS": "preparar-worktree"},
        )
        self.assertEqual(75, interrompida.returncode, interrompida.stdout + interrompida.stderr)
        estado_path = self.projeto / ".memoria/executor/runs/cron-adulterado-001.json"
        estado = json.loads(estado_path.read_text(encoding="utf-8"))
        estado["worktree"] = str(self.projeto)
        estado["plano"] = ["executar-acao"]
        estado["checkpoints"] = {}
        estado_path.write_text(
            json.dumps(estado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        antes = subprocess.run(
            ["git", "status", "--porcelain"], cwd=self.projeto, capture_output=True,
            text=True, encoding="utf-8", check=True, timeout=30,
        ).stdout

        retomada = self.cli(
            "executar", "--run-id=cron-adulterado-001", "--acao=documentar", "--json",
        )
        payload = json.loads(retomada.stdout)

        self.assertEqual(3, retomada.returncode, retomada.stdout + retomada.stderr)
        self.assertEqual("recusado", payload["status"])
        self.assertIn("invariantes", payload["erro"])
        depois = subprocess.run(
            ["git", "status", "--porcelain"], cwd=self.projeto, capture_output=True,
            text=True, encoding="utf-8", check=True, timeout=30,
        ).stdout
        self.assertEqual(antes, depois)

    def test_executor_retoma_depois_de_cada_checkpoint_de_escrita(self) -> None:
        self.preparar_git()
        for numero, checkpoint in enumerate((
            "preparar-worktree", "executar-acao", "validar", "registrar-diff"
        ), 1):
            with self.subTest(checkpoint=checkpoint):
                run_id = f"retomada-{numero:02d}"
                interrompida = self.cli(
                    "executar", f"--run-id={run_id}", "--acao=documentar", "--json",
                    ambiente={"MEMORIA_EXECUTOR_INTERROMPER_APOS": checkpoint},
                )
                antes = json.loads(interrompida.stdout)
                self.assertEqual(75, interrompida.returncode, interrompida.stdout + interrompida.stderr)
                self.assertIn(checkpoint, antes["checkpoints"])
                carimbo = antes["checkpoints"][checkpoint]["concluido_em"]

                retomada = self.cli(
                    "executar", f"--run-id={run_id}", "--acao=documentar", "--json",
                )
                depois = json.loads(retomada.stdout)
                self.assertEqual(0, retomada.returncode, retomada.stdout + retomada.stderr)
                self.assertEqual("concluido", depois["status"])
                self.assertEqual(carimbo, depois["checkpoints"][checkpoint]["concluido_em"])

    def test_fluxo_completo_e_autoteste_nao_alteram_projeto(self) -> None:
        vendor = self.projeto / "vendor"
        vendor.mkdir()
        (vendor / "dependencia.php").write_text("<?php return true;\n", encoding="utf-8")
        self.preparar_git()
        documentar = self.cli("documentar")
        self.assertEqual(0, documentar.returncode, documentar.stdout + documentar.stderr)

        def fotografia() -> dict[str, bytes]:
            return {
                str(arquivo.relative_to(self.projeto)): arquivo.read_bytes()
                for arquivo in self.projeto.rglob("*")
                if arquivo.is_file()
            }

        antes = fotografia()
        verificar = self.cli("verificar")
        autoteste = self.cli("autoteste")
        depois = fotografia()

        self.assertEqual(0, verificar.returncode, verificar.stdout + verificar.stderr)
        self.assertEqual(0, autoteste.returncode, autoteste.stdout + autoteste.stderr)
        self.assertIn("24 passaram", autoteste.stdout)
        self.assertEqual(antes, depois)

    def test_consulta_conjunta_recusa_opt_out_sem_tentar_provedores(self) -> None:
        r = self.cli("bancos", "consultar", "--pergunta=teste")

        self.assertEqual(2, r.returncode, r.stdout + r.stderr)
        self.assertIn("exige ao menos um banco ativo", r.stdout)

    def test_extrator_nao_pode_escrever_fora_do_diretorio_gerado(self) -> None:
        scripts = self.projeto / "scripts"
        scripts.mkdir()
        extrator = scripts / "extrator.py"
        extrator.write_text(
            "import json\n"
            "print(json.dumps([{'nome': '../../fora', 'id': 'X', "
            "'titulo': 'X', 'corpo': 'X'}]))\n",
            encoding="utf-8",
        )
        arq_config = self.projeto / "padrao.json"
        configuracao = json.loads(arq_config.read_text(encoding="utf-8"))
        configuracao["gerado"]["extensao_do_projeto"] = "scripts/extrator.py"
        configuracao["gerado"]["extratores"] = ["../../fora"]
        arq_config.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )

        r = self.cli("gerar")

        self.assertEqual(2, r.returncode, r.stdout + r.stderr)
        self.assertIn("nome inseguro", r.stderr)
        self.assertFalse((self.projeto / "fora.md").exists())

    def test_diagnosticar_e_analisar_sao_deterministicos_e_sem_escrita(self) -> None:
        def fotografia() -> dict[str, bytes]:
            return {
                str(arquivo.relative_to(self.projeto)): arquivo.read_bytes()
                for arquivo in self.projeto.rglob("*")
                if arquivo.is_file()
            }

        antes = fotografia()
        diagnostico_1 = self.cli("diagnosticar", "--json")
        diagnostico_2 = self.cli("diagnosticar", "--json")
        analise = self.cli("analisar", "--json")
        depois = fotografia()

        self.assertEqual(0, diagnostico_1.returncode, diagnostico_1.stdout + diagnostico_1.stderr)
        self.assertEqual(diagnostico_1.stdout, diagnostico_2.stdout)
        dados = json.loads(diagnostico_1.stdout)
        self.assertEqual(1, dados["codigo"]["arquivos"])
        self.assertEqual({".php": 1}, dados["codigo"]["por_extensao"])
        self.assertTrue(json.loads(analise.stdout)["lacunas_para_confirmar"])
        self.assertEqual(antes, depois)

    def test_clone_com_autocrlf_preserva_validacao_e_adaptadores(self) -> None:
        self.preparar_git()
        atualizado = self.cli("documentar")
        self.assertEqual(0, atualizado.returncode, atualizado.stdout + atualizado.stderr)
        for comando in (
            ["git", "add", "."],
            ["git", "commit", "-m", "memoria atualizada"],
        ):
            resultado = subprocess.run(
                comando, cwd=self.projeto, capture_output=True, text=True,
                encoding="utf-8", timeout=30,
            )
            self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)

        clone = Path(self._tmp.name) / "clone-crlf"
        resultado = subprocess.run(
            ["git", "-c", "core.autocrlf=true", "clone", str(self.projeto), str(clone)],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn(b"\r\n", (clone / "src/exemplo.php").read_bytes())

        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPOSITORIO) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUTF8"] = "1"
        for args in (("validar",), ("adaptadores", "verificar"), ("avaliar", "verificar")):
            verificado = subprocess.run(
                [sys.executable, "-m", "memoria_evolutiva", *args], cwd=clone,
                env=env, capture_output=True, text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(0, verificado.returncode, verificado.stdout + verificado.stderr)

    def test_diagnostico_com_raiz_ponto_nao_conta_o_proprio_acervo(self) -> None:
        (self.projeto / "README.md").write_text("# Fonte observável\n", encoding="utf-8")
        arq_config = self.projeto / "padrao.json"
        configuracao = json.loads(arq_config.read_text(encoding="utf-8"))
        configuracao["gerado"]["raiz"] = "."
        configuracao["gerado"]["extensoes"] = ["md"]
        arq_config.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )

        antes = self.cli("diagnosticar", "--json")
        (self.projeto / "docs/gerado/intruso.md").write_text(
            "# Não pode entrar no inventário\n", encoding="utf-8"
        )
        depois = self.cli("diagnosticar", "--json")

        self.assertEqual(0, antes.returncode, antes.stdout + antes.stderr)
        self.assertEqual(0, depois.returncode, depois.stdout + depois.stderr)
        contagem_antes = json.loads(antes.stdout)["codigo"]
        contagem_depois = json.loads(depois.stdout)["codigo"]
        self.assertGreaterEqual(contagem_antes["arquivos"], 1)
        self.assertEqual(contagem_antes, contagem_depois)

    def test_propor_documentacao_escreve_fora_do_canonico_e_nao_sobrescreve(self) -> None:
        canonicos = {
            nome: (self.projeto / f"docs/{nome}").read_bytes()
            for nome in ("PROJETO.md", "ESTADO.md", "ABERTO.md", "GLOSSARIO.md")
        }

        primeira = self.cli("propor-documentacao")
        proposta = self.projeto / ".memoria/propostas/PROJETO.md"
        conteudo_inicial = proposta.read_text(encoding="utf-8")
        segunda = self.cli("propor-documentacao")

        self.assertEqual(0, primeira.returncode, primeira.stdout + primeira.stderr)
        self.assertIn("RASCUNHO AUTOMÁTICO", conteudo_inicial)
        self.assertEqual(1, segunda.returncode)
        self.assertEqual(conteudo_inicial, proposta.read_text(encoding="utf-8"))
        self.assertEqual(
            canonicos,
            {
                nome: (self.projeto / f"docs/{nome}").read_bytes()
                for nome in canonicos
            },
        )

    def test_instalacao_entrega_nucleo_autonomo_e_validado(self) -> None:
        configuracao = json.loads(
            (self.projeto / "padrao.json").read_text(encoding="utf-8")
        )

        self.assertTrue(configuracao["autonomia"]["ativo"])
        self.assertFalse(configuracao["autonomia"]["revisao_humana_obrigatoria"])
        self.assertEqual("indeterminado", configuracao["autonomia"]["sem_evidencia"])
        self.assertNotIn("+ docs/cronologia/AAAA-MM.md", self.saida_instalacao)
        for nome in ("PROJETO.md", "ESTADO.md", "ABERTO.md", "GLOSSARIO.md"):
            conteudo = (self.projeto / "docs" / nome).read_text(encoding="utf-8")
            self.assertIn("gerenciado_por: memoria-documentar", conteudo)
        self.assertTrue((self.projeto / "docs/politicas/AUTONOMIA.md").is_file())
        workflow = (self.projeto / ".github/workflows/documentacao.yml").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("<MEMORIA_EVOLUTIVA_ORIGEM_IMUTAVEL>", workflow)
        self.assertNotIn("memoria-evolutiva.git@main", workflow)
        self.assertTrue(
            f"memoria-evolutiva=={__version__}" in workflow
            or re.search(r"memoria-evolutiva\.git@[0-9a-f]{40}", workflow)
        )
        cobertura = self.projeto / "docs/gerado/cobertura-codigo.md"
        self.assertIn("src/exemplo.php", cobertura.read_text(encoding="utf-8"))
        self.assertTrue((self.projeto / "skill-memoria-evolutiva/SKILL.md").is_file())
        verificar = self.cli("verificar")
        self.assertEqual(0, verificar.returncode, verificar.stdout + verificar.stderr)

    def test_instalacao_padrao_executa_autoteste_sem_comando_adicional(self) -> None:
        resultado = self.cli(
            "instalar", "--projeto=fixture", "--codigo=src", "--sem-bancos",
        )

        self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("Os validadores pegam o que prometem.", resultado.stdout)
        self.assertIn("INSTALAÇÃO AUTÔNOMA CONCLUÍDA", resultado.stdout)
        self.assertIn("Nenhum outro comando de instalação é necessário", resultado.stdout)

    def test_documentar_atualiza_cobertura_e_reprova_politica_adulterada(self) -> None:
        fonte = self.projeto / "src/novo.php"
        fonte.write_text("<?php function novo() { return 1; }\n", encoding="utf-8")

        defasado = self.cli("validar")
        documentar = self.cli("documentar")
        atualizado = self.cli("validar")

        self.assertEqual(1, defasado.returncode, defasado.stdout + defasado.stderr)
        self.assertEqual(0, documentar.returncode, documentar.stdout + documentar.stderr)
        self.assertEqual(0, atualizado.returncode, atualizado.stdout + atualizado.stderr)
        cobertura = (self.projeto / "docs/gerado/cobertura-codigo.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("src/novo.php", cobertura)

        politica = self.projeto / "docs/politicas/AUTONOMIA.md"
        politica.write_text(
            politica.read_text(encoding="utf-8").replace(
                "comportamento executado", "preferência do agente"
            ),
            encoding="utf-8",
        )
        adulterado = self.cli("validar")
        self.assertEqual(1, adulterado.returncode, adulterado.stdout + adulterado.stderr)
        self.assertIn("política autônoma alterada", adulterado.stdout)

    def test_documentar_arquiva_nucleo_anterior_sem_pedir_arbitragem(self) -> None:
        projeto_md = self.projeto / "docs/PROJETO.md"
        legado = "# Conhecimento anterior\n\nRegra e ação do sistema legado.\n".encode(
            "cp1252"
        )
        projeto_md.write_bytes(legado)

        r = self.cli("documentar")

        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertIn("gerenciado_por: memoria-documentar", projeto_md.read_text(encoding="utf-8"))
        arquivos = list((self.projeto / ".memoria/legado-documentacao").glob("*PROJETO.md"))
        self.assertEqual(1, len(arquivos))
        self.assertEqual(legado, arquivos[0].read_bytes())

    def test_documentar_preserva_conhecimento_evolutivo_entre_execucoes(self) -> None:
        projeto_md = self.projeto / "docs/PROJETO.md"
        atual = projeto_md.read_text(encoding="utf-8")
        fato = (
            "### Regra confirmada\n\n"
            "O processamento é idempotente. Âncora: `src/exemplo.php`.\n"
        )
        atual = atual.replace(
            "<!-- memoria-evolutiva:fim -->",
            fato + "<!-- memoria-evolutiva:fim -->",
            1,
        )
        projeto_md.write_text(atual, encoding="utf-8")

        primeira = self.cli("documentar")
        segunda = self.cli("documentar")
        final = projeto_md.read_text(encoding="utf-8")

        self.assertEqual(0, primeira.returncode, primeira.stdout + primeira.stderr)
        self.assertEqual(0, segunda.returncode, segunda.stdout + segunda.stderr)
        self.assertEqual(1, final.count(fato.strip()))

    def test_validar_reprova_bloco_evolutivo_duplicado(self) -> None:
        projeto_md = self.projeto / "docs/PROJETO.md"
        texto = projeto_md.read_text(encoding="utf-8")
        projeto_md.write_text(
            texto + "\n<!-- memoria-evolutiva:inicio -->\nextra\n"
            "<!-- memoria-evolutiva:fim -->\n",
            encoding="utf-8",
        )

        resultado = self.cli("validar")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("bloco evolutivo ausente, duplicado ou invertido", resultado.stdout)

    def test_documentar_recusa_acervo_fora_do_repositorio(self) -> None:
        arq_config = self.projeto / "padrao.json"
        configuracao = json.loads(arq_config.read_text(encoding="utf-8"))
        configuracao["acervos"]["canonico"] = "../fora"
        arq_config.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )

        r = self.cli("documentar")

        self.assertEqual(2, r.returncode, r.stdout + r.stderr)
        self.assertIn("dentro da raiz", r.stderr)
        self.assertFalse((self.projeto.parent / "fora/PROJETO.md").exists())

    def test_documentar_executa_catraca_existente(self) -> None:
        (self.projeto / "docs/legado-sem-frontmatter.md").write_text(
            "# Dívida nova\n", encoding="utf-8"
        )

        r = self.cli("documentar")

        self.assertEqual(1, r.returncode, r.stdout + r.stderr)
        self.assertIn("a dívida aumentou", r.stdout)

    def test_fragmentos_sao_deterministicos_e_perfil_forca_reconstrucao(self) -> None:
        manifesto = self.projeto / "docs/gerado/manifesto-fragmentos-v2.json"
        primeira = self.cli("fragmentos", "gerar")
        bytes_1 = manifesto.read_bytes()
        dados_1 = json.loads(bytes_1)
        segunda = self.cli("fragmentos", "gerar")
        bytes_2 = manifesto.read_bytes()

        self.assertEqual(0, primeira.returncode, primeira.stdout + primeira.stderr)
        self.assertEqual(0, segunda.returncode, segunda.stdout + segunda.stderr)
        self.assertEqual(bytes_1, bytes_2)
        self.assertEqual(64, len(dados_1["assinatura"]))
        self.assertEqual(64, len(dados_1["perfil_fingerprint"]))

        arq_config = self.projeto / "padrao.json"
        configuracao = json.loads(arq_config.read_text(encoding="utf-8"))
        configuracao["rag"]["max_palavras"] = 120
        arq_config.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )
        defasado = self.cli("fragmentos", "verificar")
        regerado = self.cli("fragmentos", "gerar")
        dados_2 = json.loads(manifesto.read_text(encoding="utf-8"))

        self.assertEqual(1, defasado.returncode, defasado.stdout + defasado.stderr)
        self.assertIn("algoritmo ou do perfil", defasado.stdout)
        self.assertEqual(0, regerado.returncode, regerado.stdout + regerado.stderr)
        self.assertNotEqual(dados_1["perfil_fingerprint"], dados_2["perfil_fingerprint"])

    def test_fragmentos_recusam_limite_nao_inteiro_sem_truncar_perfil(self) -> None:
        arq_config = self.projeto / "padrao.json"
        configuracao = json.loads(arq_config.read_text(encoding="utf-8"))
        configuracao["rag"]["max_palavras"] = 120.5
        arq_config.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )

        resultado = self.cli("fragmentos", "gerar")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("precisam ser números inteiros", resultado.stdout)
        self.assertNotIn("Traceback", resultado.stdout + resultado.stderr)

    def test_cobertura_no_envelope_distingue_pergunta_coberta_de_alheia(self) -> None:
        # Fiacao, e nao o helper: os testes de unidade exercitavam `_cobertura`
        # direto e nao percebiam se `construir` voltasse ao criterio antigo
        # ("devolvi alguma linha?"). Foi uma mutacao que revelou o furo.
        def envelope(pergunta: str) -> dict:
            resultado = self.cli(
                "contexto", f"--pergunta={pergunta}",
                "--perfil=engenharia-leitura", "--json",
            )
            self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
            return json.loads(resultado.stdout)

        coberta = envelope("documentação do projeto")
        # Um termo que casa e outro que nao: precisa DEVOLVER fonte para que o
        # criterio antigo dissesse `confirmada`, senao a mutacao passa despercebida.
        meia = envelope("documentação zzzqwerty")

        self.assertEqual("confirmada", coberta["cobertura"])
        self.assertTrue(meia["fontes"], "o caso precisa devolver fonte")
        self.assertEqual(
            "parcial", meia["cobertura"],
            "termo da pergunta ausente do material entregue nao e cobertura",
        )

    def test_contexto_json_rele_fontes_e_respeita_orcamento(self) -> None:
        resultado = self.cli(
            "contexto", "--pergunta=documentação do projeto",
            "--perfil=engenharia-leitura", "--max-tokens=96", "--json",
        )

        self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
        envelope = json.loads(resultado.stdout)
        self.assertEqual(2, envelope["schema"])
        self.assertEqual("fixture", envelope["projeto"])
        self.assertEqual("confirmado", envelope["frescor"])
        self.assertLessEqual(envelope["tokens_estimados"], 96)
        self.assertTrue(envelope["fontes"])
        self.assertEqual([], envelope["acoes_permitidas"])
        self.assertFalse(envelope["comparacao_sombra"]["migracao_hindsight_liberada"])
        self.assertTrue(any("Hindsight desativado" in a for a in envelope["avisos"]))
        for fonte in envelope["fontes"]:
            rel, ancora = fonte["source_uri"].split("#", 1)
            self.assertTrue((self.projeto / rel).is_file())
            self.assertTrue(ancora)
            self.assertEqual(64, len(fonte["source_sha256"]))

    def test_contexto_atendimento_enxerga_somente_documento_publico_permitido(self) -> None:
        publico = self.projeto / "docs/funcional/FDD-PUBLICO.md"
        publico.write_text(
            "---\nid: FDD-PUBLICO\ntipo: fdd\nprojeto: fixture\n"
            "titulo: Atendimento público\nstatus: verificado\nclassificacao: publico\n---\n\n"
            "# Atendimento público\n\n## Rastreamento\n\nCódigo sabiá identifica a entrega.\n",
            encoding="utf-8",
        )
        interno = self.projeto / "docs/funcional/FDD-INTERNO.md"
        interno.write_text(
            "---\nid: FDD-INTERNO\ntipo: fdd\nprojeto: fixture\n"
            "titulo: Atendimento interno\nstatus: verificado\nclassificacao: interno\n---\n\n"
            "# Atendimento interno\n\n## Segredo\n\nCódigo sabiá é interno.\n",
            encoding="utf-8",
        )
        self.assertEqual(0, self.cli("fragmentos", "gerar").returncode)

        resultado = self.cli(
            "contexto", "--pergunta=código sabiá", "--perfil=atendimento",
            "--produto=produto-a", "--tenant=tenant-a", "--json"
        )
        envelope = json.loads(resultado.stdout)

        self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertTrue(envelope["fontes"])
        self.assertTrue(all("FDD-PUBLICO" in f["fragment_id"] for f in envelope["fontes"]))
        self.assertEqual([], envelope["codigo"])

    def test_atendimento_so_fica_pronto_com_caso_positivo_autorizado_aprovado(self) -> None:
        publico = self.projeto / "docs/funcional/FDD-ATENDIMENTO.md"
        publico.write_text(
            "---\nid: FDD-ATENDIMENTO\ntipo: fdd\nprojeto: fixture\n"
            "titulo: Rastreamento do atendimento\nstatus: verificado\n"
            "classificacao: publico\naudience:\n  - atendimento\n"
            "produtos:\n  - produto-a\ntenants:\n  - tenant-a\n---\n\n"
            "# Rastreamento do atendimento\n\n## Entrega\n\n"
            "O código sabiá identifica a entrega do produto A para o tenant A.\n",
            encoding="utf-8",
        )
        corpus_path = self.projeto / "docs/avaliacao/casos-rag-v1.json"
        corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
        corpus["casos"].append({
            "id": "atendimento-rastreamento-autorizado",
            "categoria": "atendimento",
            "perfil": "atendimento",
            "produto": "produto-a",
            "tenant": "tenant-a",
            "pergunta": "qual código identifica a entrega do produto A?",
            "resposta_esperada": "O código sabiá identifica a entrega.",
            "fontes_esperadas": ["docs/funcional/FDD-ATENDIMENTO.md"],
            "fontes_proibidas": ["docs/PROJETO.md", "docs/arquitetura/"],
            "termos_esperados": ["código sabiá", "identifica a entrega"],
            "espera_sem_fonte": False,
        })
        corpus_path.write_text(
            json.dumps(corpus, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        self.assertEqual(0, self.cli("fragmentos", "gerar").returncode)

        medicao = self.cli("avaliar", "medir", "--json")
        payload = json.loads(medicao.stdout)

        self.assertEqual(0, medicao.returncode, medicao.stdout + medicao.stderr)
        estado = payload["relatorio"]["prontidao"]["atendimento"]
        self.assertTrue(estado["pronta"])
        self.assertEqual("casos_positivos_autorizados_aprovados", estado["motivo"])
        self.assertEqual(1, estado["casos_positivos"])

    def test_atendimento_exige_escopo_explicito_e_nao_herda_contexto(self) -> None:
        sem_escopo = self.cli(
            "contexto", "--pergunta=projeto", "--perfil=atendimento", "--json"
        )
        parcial = self.cli(
            "contexto", "--pergunta=projeto", "--perfil=atendimento",
            "--produto=produto-a", "--json",
        )

        self.assertEqual(1, sem_escopo.returncode)
        self.assertEqual("", sem_escopo.stdout)
        self.assertIn("exige `produto` e `tenant`", sem_escopo.stderr)
        self.assertEqual(1, parcial.returncode)
        self.assertIn("exige `produto` e `tenant`", parcial.stderr)

    def test_escopo_isola_tenant_produto_e_audiencia_por_match_exato(self) -> None:
        documentos = {
            "FDD-TENANT-A.md": (
                "FDD-TENANT-A", "tenant-a", "atendimento", "Resposta azaleia do tenant A."
            ),
            "FDD-TENANT-B.md": (
                "FDD-TENANT-B", "tenant-b", "atendimento", "Resposta azaleia do tenant B."
            ),
            "FDD-OPERACAO.md": (
                "FDD-OPERACAO", "tenant-a", "operacao-assistida",
                "Resposta azaleia exclusiva da operação."
            ),
        }
        for nome, (id_, tenant, audiencia, corpo) in documentos.items():
            (self.projeto / "docs/funcional" / nome).write_text(
                "---\n"
                f"id: {id_}\ntipo: fdd\nprojeto: fixture\ntitulo: {id_}\n"
                "status: verificado\nclassificacao: publico\n"
                f"audience:\n  - {audiencia}\nprodutos:\n  - produto-a\n"
                f"tenants:\n  - {tenant}\n---\n\n# {id_}\n\n## Resposta\n\n{corpo}\n",
                encoding="utf-8",
            )
        self.assertEqual(0, self.cli("fragmentos", "gerar").returncode)

        resultado = self.cli(
            "contexto", "--pergunta=resposta azaleia", "--perfil=atendimento",
            "--produto=produto-a", "--tenant=tenant-a", "--json",
        )
        outro_produto = self.cli(
            "contexto", "--pergunta=resposta azaleia", "--perfil=atendimento",
            "--produto=produto-b", "--tenant=tenant-a", "--json",
        )
        envelope = json.loads(resultado.stdout)
        fontes = "\n".join(f["source_uri"] for f in envelope["fontes"])

        self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("FDD-TENANT-A.md", fontes)
        self.assertNotIn("FDD-TENANT-B.md", fontes)
        self.assertNotIn("FDD-OPERACAO.md", fontes)
        self.assertEqual({"produto": "produto-a", "tenant": "tenant-a"}, envelope["escopo"])
        self.assertEqual("confirmada", envelope["cobertura"])
        envelope_outro = json.loads(outro_produto.stdout)
        self.assertEqual("ausente", envelope_outro["cobertura"])
        self.assertEqual([], envelope_outro["fontes"])
        self.assertTrue(any("Cobertura ausente" in aviso for aviso in envelope_outro["avisos"]))

    def test_documento_secreto_nao_entra_no_manifesto_nem_na_consulta(self) -> None:
        secreto = self.projeto / "docs/funcional/FDD-SEGREDO.md"
        secreto.write_text(
            "---\nid: FDD-SEGREDO\ntipo: fdd\nprojeto: fixture\n"
            "titulo: Segredo\nstatus: verificado\nclassificacao: secreto-nao-indexar\n"
            "---\n\n# Segredo\n\n## Conteúdo\n\nFrase ultravioleta confidencial.\n",
            encoding="utf-8",
        )
        legado = self.projeto / "docs/gerado/manifesto-fragmentos-v1.json"
        legado.write_text('{"texto": "Frase ultravioleta confidencial."}\n', encoding="utf-8")

        gerar = self.cli("fragmentos", "gerar")
        manifesto = json.loads((
            self.projeto / "docs/gerado/manifesto-fragmentos-v2.json"
        ).read_text(encoding="utf-8"))
        consulta = self.cli(
            "contexto", "--pergunta=ultravioleta", "--perfil=engenharia-leitura", "--json"
        )

        self.assertEqual(0, gerar.returncode, gerar.stdout + gerar.stderr)
        serializado = json.dumps(manifesto, ensure_ascii=False)
        self.assertNotIn("FDD-SEGREDO", serializado)
        self.assertNotIn("ultravioleta", serializado)
        self.assertFalse(legado.exists(), "manifesto legado não pode preservar corpus secreto")
        envelope = json.loads(consulta.stdout)
        self.assertEqual("ausente", envelope["cobertura"])
        self.assertEqual([], envelope["fontes"])

    def test_politica_de_acesso_invalida_falha_sem_traceback(self) -> None:
        invalido = self.projeto / "docs/funcional/FDD-ACL-INVALIDA.md"
        invalido.write_text(
            "---\nid: FDD-ACL-INVALIDA\ntipo: fdd\nprojeto: fixture\n"
            "titulo: ACL inválida\nstatus: verificado\nclassificacao: publico\n"
            "audience:\n  - administrador-total\n---\n\n# ACL inválida\n",
            encoding="utf-8",
        )

        validar = self.cli("validar")
        fragmentos = self.cli("fragmentos", "gerar")
        gate = self.cli("verificar")

        self.assertEqual(1, validar.returncode, validar.stdout + validar.stderr)
        self.assertIn("audience", validar.stdout)
        self.assertEqual(1, fragmentos.returncode, fragmentos.stdout + fragmentos.stderr)
        self.assertIn("perfil desconhecido", fragmentos.stdout)
        self.assertEqual(1, gate.returncode, gate.stdout + gate.stderr)
        self.assertNotIn("Traceback", gate.stdout + gate.stderr)

    def test_contexto_recusa_manifesto_defasado_sem_poluir_stdout_json(self) -> None:
        projeto = self.projeto / "docs/PROJETO.md"
        projeto.write_text(
            projeto.read_text(encoding="utf-8") + "\nMudança sem regenerar.\n", encoding="utf-8"
        )

        resultado = self.cli(
            "contexto", "--pergunta=projeto", "--perfil=engenharia-leitura", "--json"
        )

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertEqual("", resultado.stdout)
        self.assertIn("manifesto de fragmentos", resultado.stderr)

    def test_contexto_http_recusa_bind_externo(self) -> None:
        resultado = self.cli("contexto", "http", "--host=0.0.0.0", "--porta=0")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("somente loopback", resultado.stderr)

    def test_adaptadores_sao_deterministicos_e_canary_descobre_cinco_clientes(self) -> None:
        manifesto_path = self.projeto / "docs/gerado/manifesto-adaptadores-v1.json"
        primeiro = manifesto_path.read_bytes()
        regerado = self.cli("adaptadores", "gerar")
        segundo = manifesto_path.read_bytes()

        self.assertEqual(0, regerado.returncode, regerado.stdout + regerado.stderr)
        self.assertEqual(primeiro, segundo)
        manifesto = json.loads(segundo)
        self.assertEqual(
            ["codex", "claude", "cursor", "windsurf", "hermes"],
            manifesto["plataformas"],
        )
        self.assertEqual(["memoria", "contexto", "mcp"], manifesto["gateway"]["comando"])
        self.assertTrue((self.projeto / ".codex/config.toml").is_file())
        self.assertTrue((self.projeto / ".mcp.json").is_file())
        self.assertTrue((self.projeto / ".cursor/mcp.json").is_file())
        self.assertTrue((self.projeto / ".windsurf/rules/memoria-evolutiva.md").is_file())
        self.assertTrue((self.projeto / ".hermes.md").is_file())
        instrucoes = (self.projeto / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("memoria ciclo iniciar --plataforma=codex", instrucoes)
        self.assertIn("memoria ciclo atualizar --plataforma=codex", instrucoes)

        for comando in (
            ["git", "init"],
            ["git", "config", "user.email", "teste@example.invalid"],
            ["git", "config", "user.name", "Teste"],
            ["git", "add", "."],
            ["git", "commit", "-m", "fixture"],
        ):
            git = subprocess.run(
                comando, cwd=self.projeto, capture_output=True, text=True, encoding="utf-8"
            )
            self.assertEqual(0, git.returncode, git.stdout + git.stderr)

        for plataforma in manifesto["plataformas"]:
            resultado = self.cli(
                "adaptadores", "canary", f"--plataforma={plataforma}",
                "--perfil=engenharia-leitura", "--json",
            )
            canary = json.loads(resultado.stdout)
            self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
            self.assertTrue(canary["ok"])
            self.assertEqual("fixture", canary["projeto"])
            self.assertEqual("desativado-explicitamente", canary["banco_estado"])
            self.assertEqual("confirmado", canary["frescor"])
            self.assertGreater(canary["fontes_confirmadas"], 0)
            self.assertEqual([], canary["acoes_permitidas"])
        self.assertEqual(0, self.cli("adaptadores").returncode)

        perfil_divergente = self.cli(
            "adaptadores", "canary", "--plataforma=codex",
            "--perfil=engenharia-documentacao", "--json",
        )
        self.assertEqual(1, perfil_divergente.returncode)
        self.assertIn("perfil do canary diverge", perfil_divergente.stdout)

        for acao in ("iniciar", "atualizar"):
            resultado = self.cli(
                "ciclo", acao, "--plataforma=codex",
                "--perfil=engenharia-leitura", "--json",
            )
            envelope = json.loads(resultado.stdout)
            self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
            self.assertTrue(envelope["ok"])
            self.assertFalse(envelope["publicado"])
            self.assertFalse(envelope["commit_criado"])

    def test_ciclo_cli_exige_envelope_fechado(self) -> None:
        resultado = self.cli("ciclo", "iniciar", "--plataforma=codex")

        payload = json.loads(resultado.stdout)
        self.assertEqual(2, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["publicado"])
        self.assertFalse(payload["commit_criado"])

    def test_validar_recusa_ciclo_com_publicacao_automatica(self) -> None:
        caminho = self.projeto / "padrao.json"
        configuracao = json.loads(caminho.read_text(encoding="utf-8"))
        configuracao["ciclo"]["publicacao_automatica"] = True
        caminho.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )

        resultado = self.cli("validar")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("ciclo.publicacao_automatica", resultado.stdout)

        configuracao["ciclo"]["ativo"] = False
        caminho.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )
        ciclo_invalido = self.cli(
            "ciclo", "iniciar", "--plataforma=codex",
            "--perfil=engenharia-leitura", "--json",
        )
        envelope = json.loads(ciclo_invalido.stdout)
        self.assertEqual(1, ciclo_invalido.returncode)
        self.assertFalse(envelope["ok"])
        self.assertNotIn("Traceback", ciclo_invalido.stdout + ciclo_invalido.stderr)

    def test_adaptador_adulterado_bloqueia_gate_e_merge_preserva_outro_mcp(self) -> None:
        claude = self.projeto / ".mcp.json"
        configuracao = json.loads(claude.read_text(encoding="utf-8"))
        configuracao["mcpServers"]["outro-servidor"] = {
            "command": "exemplo", "args": ["--seguro"]
        }
        claude.write_text(json.dumps(configuracao, indent=2) + "\n", encoding="utf-8")

        regerado = self.cli("adaptadores", "gerar")
        preservado = json.loads(claude.read_text(encoding="utf-8"))
        self.assertEqual(0, regerado.returncode, regerado.stdout + regerado.stderr)
        self.assertIn("outro-servidor", preservado["mcpServers"])
        self.assertEqual(0, self.cli("adaptadores", "verificar").returncode)

        cursor = self.projeto / ".cursor/rules/memoria-evolutiva.mdc"
        cursor.write_text(
            cursor.read_text(encoding="utf-8").replace(
                "Gateway read-only", "Gateway read-write"
            ),
            encoding="utf-8",
        )
        verificado = self.cli("adaptadores", "verificar")
        gate = self.cli("verificar")
        self.assertEqual(1, verificado.returncode, verificado.stdout + verificado.stderr)
        self.assertIn("adaptador", verificado.stdout)
        self.assertEqual(1, gate.returncode, gate.stdout + gate.stderr)

    def test_adaptadores_prevalidam_tudo_antes_de_reparar_arquivo(self) -> None:
        agents = self.projeto / "AGENTS.md"
        alterado = agents.read_text(encoding="utf-8").replace(
            "Gateway read-only", "Gateway temporariamente alterado"
        )
        agents.write_text(alterado, encoding="utf-8")
        (self.projeto / ".mcp.json").write_text("{invalido", encoding="utf-8")

        resultado = self.cli("adaptadores", "gerar")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("não é JSON válido", resultado.stdout)
        self.assertEqual(alterado, agents.read_text(encoding="utf-8"))

    def test_adaptadores_derivam_o_perfil_canary_da_configuracao(self) -> None:
        padrao = self.projeto / "padrao.json"
        configuracao = json.loads(padrao.read_text(encoding="utf-8"))
        configuracao["adaptadores"]["perfil_canary"] = "engenharia-documentacao"
        padrao.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )

        resultado = self.cli("adaptadores", "gerar")

        self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
        for caminho in (
            "AGENTS.md", "CLAUDE.md", ".cursor/rules/memoria-evolutiva.mdc",
            ".windsurf/rules/memoria-evolutiva.md", ".hermes.md",
        ):
            texto = (self.projeto / caminho).read_text(encoding="utf-8")
            self.assertIn("--perfil=engenharia-documentacao", texto)
        manifesto = json.loads(
            (self.projeto / "docs/gerado/manifesto-adaptadores-v1.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual("engenharia-documentacao", manifesto["perfil_canary"])

    def test_verificador_recusa_manifesto_malformado_sem_traceback(self) -> None:
        manifesto = self.projeto / "docs/gerado/manifesto-adaptadores-v1.json"
        manifesto.write_text('{"schema": 1, "artefatos": null}\n', encoding="utf-8")

        resultado = self.cli("adaptadores", "verificar")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("manifesto de adaptadores diverge", resultado.stdout)
        self.assertNotIn("Traceback", resultado.stdout + resultado.stderr)

    def test_canary_recusa_projeto_sem_commit_git(self) -> None:
        resultado = self.cli(
            "adaptadores", "canary", "--plataforma=codex",
            "--perfil=engenharia-leitura", "--json",
        )

        payload = json.loads(resultado.stdout)
        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertFalse(payload["ok"])
        self.assertIsNone(payload["commit"])
        self.assertTrue(any("commit Git" in falha for falha in payload["falhas"]))

    def test_mcp_resolve_raiz_declarada_fora_do_diretorio_corrente(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cliente-limpo-") as cwd:
            env = {
                "MEMORIA_PROJETO_RAIZ": str(self.projeto),
            }
            ambiente = os.environ.copy()
            ambiente["PYTHONPATH"] = str(REPOSITORIO) + os.pathsep + ambiente.get("PYTHONPATH", "")
            ambiente["PYTHONUTF8"] = "1"
            ambiente.update(env)
            requisicao = {
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {
                    "name": "memoria_contexto",
                    "arguments": {
                        "pergunta": "objetivo", "perfil": "engenharia-leitura"
                    },
                },
            }
            resultado = subprocess.run(
                [sys.executable, "-m", "memoria_evolutiva", "contexto", "mcp"],
                cwd=cwd, env=ambiente, input=json.dumps(requisicao) + "\n",
                capture_output=True, text=True, encoding="utf-8", timeout=120,
            )
        envelope = json.loads(resultado.stdout)["result"]["structuredContent"]
        self.assertEqual(0, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertEqual("fixture", envelope["projeto"])
        self.assertTrue(envelope["fontes"])

    def test_validar_recusa_configuracao_insegura_do_contexto(self) -> None:
        caminho = self.projeto / "padrao.json"
        configuracao = json.loads(caminho.read_text(encoding="utf-8"))
        configuracao["contexto"]["http_host"] = "0.0.0.0"
        configuracao["contexto"]["max_tokens"] = True
        caminho.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        resultado = self.cli("validar")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("contexto.max_tokens", resultado.stdout)
        self.assertIn("somente loopback", resultado.stdout)

    def test_validar_recusa_relaxamento_invalido_da_catraca_rag(self) -> None:
        caminho = self.projeto / "padrao.json"
        configuracao = json.loads(caminho.read_text(encoding="utf-8"))
        configuracao["avaliacao"]["regressao_maxima"] = 1.5
        configuracao["avaliacao"]["min_usos_promocao"] = True
        caminho.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n", encoding="utf-8"
        )

        resultado = self.cli("validar")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("avaliacao.regressao_maxima", resultado.stdout)
        self.assertIn("avaliacao.min_usos_promocao", resultado.stdout)

    def test_avaliacao_recusa_redirecionar_derivado_para_documento_canonico(self) -> None:
        configuracao_path = self.projeto / "padrao.json"
        configuracao = json.loads(configuracao_path.read_text(encoding="utf-8"))
        configuracao["avaliacao"]["relatorio"] = "docs/PROJETO.md"
        configuracao_path.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n", encoding="utf-8"
        )
        canonico = self.projeto / "docs/PROJETO.md"
        antes = canonico.read_bytes()

        resultado = self.cli("avaliar", "gerar", "--json")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("avaliacao.relatorio", resultado.stdout)
        self.assertEqual(antes, canonico.read_bytes())

    def test_fragmentos_especiais_ignoram_codigo_cercado_e_preservam_ancoras(self) -> None:
        (self.projeto / "docs/ABERTO.md").write_text(
            "---\nid: ABERTO\ntipo: estado\nprojeto: fixture\n"
            "titulo: Aberto\nstatus: rascunho\n---\n\n# Aberto\n\n"
            "```markdown\n### ABERTO-FAKE — exemplo\n```\n\n"
            "<!--\n### ABERTO-COMENTADO — não é item\n-->\n\n"
            "## Em aberto\n\n### ABERTO-0001 — Falha concreta\n\n"
            "**impacto:** teste determinístico\n",
            encoding="utf-8",
        )
        (self.projeto / "docs/GLOSSARIO.md").write_text(
            "---\nid: GLOSSARIO\ntipo: entrada\nprojeto: fixture\n"
            "titulo: Glossário\nstatus: verificado\n---\n\n# Glossário\n\n"
            "## Fiscal\n\n| Termo | Significado |\n|---|---|\n"
            "| **Competência** | Período de apuração. |\n",
            encoding="utf-8",
        )
        cronologias = list((self.projeto / "docs/cronologia").glob("*.md"))
        self.assertEqual(1, len(cronologias), cronologias)
        cronologia = cronologias[0]
        cronologia.write_bytes(
            (
                "---\nid: CRONOLOGIA-2026-08\ntipo: cronologia\nprojeto: fixture\n"
                "titulo: Cronologia\nstatus: verificado\n---\n\n# Cronologia\n\n"
                "## 2026-08-13 — Evolução\n\nManifesto determinístico criado.\n"
            ).replace("\n", "\r\n").encode("utf-8")
        )
        self.assertIn("id: CRONOLOGIA-2026-08", cronologia.read_text(encoding="utf-8"))

        gerado = self.cli("fragmentos", "gerar")
        dados = json.loads((
            self.projeto / "docs/gerado/manifesto-fragmentos-v2.json"
        ).read_text(encoding="utf-8"))
        ids = {item["fragment_id"] for item in dados["fragmentos"]}
        cronologia_rel = str(cronologia.relative_to(self.projeto)).replace("\\", "/")

        self.assertEqual(0, gerado.returncode, gerado.stdout + gerado.stderr)
        self.assertTrue(any(":item:aberto-0001:parte-" in id_ for id_ in ids))
        self.assertFalse(any("aberto-fake" in id_ for id_ in ids))
        self.assertFalse(any("aberto-comentado" in id_ for id_ in ids))
        self.assertTrue(any(":termo:competência" in id_ for id_ in ids))
        self.assertEqual(
            "CRONOLOGIA-2026-08", dados["documentos"][cronologia_rel]["doc_id"]
        )
        self.assertTrue(
            any(":entrada:2026-08-13-evolução" in id_ for id_ in ids), ids
        )
        for item in dados["fragmentos"]:
            caminho, separador, ancora = item["source_uri"].partition("#")
            self.assertEqual("#", separador)
            self.assertTrue(ancora)
            self.assertTrue((self.projeto / caminho).is_file())
            self.assertEqual(64, len(item["source_sha256"]))
            self.assertEqual(64, len(item["conteudo_sha256"]))
            self.assertTrue(item["texto"].startswith("# "))

    def test_documentar_gera_aberto_no_contrato_fragmentavel(self) -> None:
        documentado = self.cli("documentar")
        manifesto = json.loads((
            self.projeto / "docs/gerado/manifesto-fragmentos-v2.json"
        ).read_text(encoding="utf-8"))
        aberto = (self.projeto / "docs/ABERTO.md").read_text(encoding="utf-8")
        itens = [
            fragmento for fragmento in manifesto["fragmentos"]
            if fragmento["doc_id"] == "ABERTO"
            and ":item:aberto-auto-" in fragmento["fragment_id"]
        ]

        self.assertEqual(0, documentado.returncode, documentado.stdout + documentado.stderr)
        self.assertIn("### ABERTO-AUTO-0001", aberto)
        self.assertTrue(itens, manifesto["fragmentos"])

        id_antes = itens[0]["fragment_id"]
        aberto_path = self.projeto / "docs/ABERTO.md"
        aberto_path.write_text(
            aberto.replace("— Determinar", "— Esclarecer", 1), encoding="utf-8"
        )
        self.assertEqual(0, self.cli("fragmentos", "gerar").returncode)
        atualizado = json.loads((
            self.projeto / "docs/gerado/manifesto-fragmentos-v2.json"
        ).read_text(encoding="utf-8"))
        ids_atualizados = {f["fragment_id"] for f in atualizado["fragmentos"]}
        self.assertIn(id_antes, ids_atualizados)

    def test_fragmentos_mudanca_minima_e_remocao_sem_residuo(self) -> None:
        documento = self.projeto / "docs/funcional/FDD-9000.md"
        documento.write_text(
            "---\nid: FDD-9000\ntipo: fdd\nprojeto: fixture\n"
            "titulo: Teste\nstatus: verificado\n---\n\n# Teste\n\n"
            "## Primeira\n\nConteúdo original.\n\n## Segunda\n\nConteúdo estável.\n",
            encoding="utf-8",
        )
        self.assertEqual(0, self.cli("fragmentos", "gerar").returncode)
        caminho = self.projeto / "docs/gerado/manifesto-fragmentos-v2.json"
        antes = json.loads(caminho.read_text(encoding="utf-8"))
        fragmentos_antes = {
            f["fragment_id"]: f for f in antes["fragmentos"] if f["doc_id"] == "FDD-9000"
        }
        self.assertFalse(any(":secao:teste:parte-" in id_ for id_ in fragmentos_antes))

        documento.write_text(
            documento.read_text(encoding="utf-8").replace(
                "Conteúdo original.", "Conteúdo original alterado."
            ),
            encoding="utf-8",
        )
        self.assertEqual(0, self.cli("fragmentos", "gerar").returncode)
        depois = json.loads(caminho.read_text(encoding="utf-8"))
        fragmentos_depois = {
            f["fragment_id"]: f for f in depois["fragmentos"] if f["doc_id"] == "FDD-9000"
        }
        segunda = next(id_ for id_ in fragmentos_antes if ":secao:segunda:" in id_)
        primeira = next(id_ for id_ in fragmentos_antes if ":secao:primeira:" in id_)
        self.assertEqual(set(fragmentos_antes), set(fragmentos_depois))
        self.assertEqual(
            fragmentos_antes[segunda]["conteudo_sha256"],
            fragmentos_depois[segunda]["conteudo_sha256"],
        )
        self.assertNotEqual(
            fragmentos_antes[primeira]["conteudo_sha256"],
            fragmentos_depois[primeira]["conteudo_sha256"],
        )

        documento.unlink()
        self.assertEqual(0, self.cli("fragmentos", "gerar").returncode)
        final = json.loads(caminho.read_text(encoding="utf-8"))
        self.assertNotIn("docs/funcional/FDD-9000.md", final["documentos"])
        self.assertFalse(any(f["doc_id"] == "FDD-9000" for f in final["fragmentos"]))

    def test_skill_nasce_pronta_com_protocolo_autonomo(self) -> None:
        r = self.cli("skill")

        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        skill = (self.projeto / "skill-memoria-evolutiva/SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("Não peça aprovação documental", skill)
        self.assertIn("cobertura-codigo.md", skill)
        metadata = self.projeto / "skill-memoria-evolutiva/agents/openai.yaml"
        self.assertTrue(metadata.is_file())
        self.assertIn("$memoria-evolutiva-projeto", metadata.read_text(encoding="utf-8"))
        self.assertNotIn("Falta a SKILL.md", r.stdout)
        conferir = self.cli("skill", "--conferir")
        self.assertEqual(0, conferir.returncode, conferir.stdout + conferir.stderr)

    def test_skill_desatualizada_ou_adulterada_falha_duro(self) -> None:
        gerada = self.cli("skill")
        self.assertEqual(0, gerada.returncode, gerada.stdout + gerada.stderr)
        runbook = self.projeto / "docs/runbooks/sessao.md"
        runbook.write_text(
            runbook.read_text(encoding="utf-8") + "\nRegra nova.\n", encoding="utf-8"
        )

        fonte_velha = self.cli("skill", "--conferir")
        gate_completo = self.cli("verificar")
        self.assertEqual(1, fonte_velha.returncode, fonte_velha.stdout + fonte_velha.stderr)
        self.assertIn("FALHA", fonte_velha.stdout)
        self.assertIn("runbooks de origem mudaram", fonte_velha.stdout)
        self.assertEqual(1, gate_completo.returncode, gate_completo.stdout + gate_completo.stderr)
        self.assertIn("a skill derivada não representa", gate_completo.stdout)

        regerada = self.cli("skill")
        self.assertEqual(0, regerada.returncode, regerada.stdout + regerada.stderr)
        skill = self.projeto / "skill-memoria-evolutiva/SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8") + "\nInstrução intrusa.\n", encoding="utf-8")
        adulterada = self.cli("skill", "--conferir")
        self.assertEqual(1, adulterada.returncode, adulterada.stdout + adulterada.stderr)
        self.assertIn("artefato alterado", adulterada.stdout)

    def test_regenerar_skill_remove_artefato_obsoleto_do_kit(self) -> None:
        gerada = self.cli("skill")
        self.assertEqual(0, gerada.returncode, gerada.stdout + gerada.stderr)
        obsoleto = self.projeto / "skill-memoria-evolutiva/assets/kit/obsoleto.py"
        obsoleto.write_text("# removido do pacote-fonte\n", encoding="utf-8")

        regerada = self.cli("skill")
        conferir = self.cli("skill", "--conferir")

        self.assertEqual(0, regerada.returncode, regerada.stdout + regerada.stderr)
        self.assertFalse(obsoleto.exists())
        self.assertEqual(0, conferir.returncode, conferir.stdout + conferir.stderr)

    def test_skill_nao_invalida_mapa_quando_raiz_do_codigo_e_projeto(self) -> None:
        arq_config = self.projeto / "padrao.json"
        configuracao = json.loads(arq_config.read_text(encoding="utf-8"))
        configuracao["gerado"]["raiz"] = "."
        arq_config.write_text(
            json.dumps(configuracao, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )
        gerado = self.cli("gerar")
        self.assertEqual(0, gerado.returncode, gerado.stdout + gerado.stderr)

        skill = self.cli("skill")
        verificar = self.cli("verificar")

        self.assertEqual(0, skill.returncode, skill.stdout + skill.stderr)
        self.assertEqual(0, verificar.returncode, verificar.stdout + verificar.stderr)

    def test_skill_recusa_saida_sobreposta_ao_projeto(self) -> None:
        resultado = self.cli("skill", "--saida=.")

        self.assertEqual(2, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("saída insegura", resultado.stdout)

    def test_skill_recusa_geracao_sem_runbook_obrigatorio(self) -> None:
        marcador = self.projeto / "docs/.skill-gerada.json"
        skill_gerada = self.projeto / "skill-memoria-evolutiva/SKILL.md"
        marcador_anterior = marcador.read_bytes()
        skill_anterior = skill_gerada.read_bytes()
        (self.projeto / "docs/runbooks/documentacao-autonoma.md").unlink()

        resultado = self.cli("skill")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("faltam runbooks obrigatórios", resultado.stdout)
        self.assertEqual(marcador_anterior, marcador.read_bytes())
        self.assertEqual(skill_anterior, skill_gerada.read_bytes())

    def test_skill_marcador_corrompido_falha_sem_traceback(self) -> None:
        marcador = self.projeto / "docs/.skill-gerada.json"
        marcador.write_text("{invalido", encoding="utf-8")

        resultado = self.cli("skill", "--conferir")

        self.assertEqual(1, resultado.returncode, resultado.stdout + resultado.stderr)
        self.assertIn("marcador da skill inválido", resultado.stdout)
        self.assertNotIn("Traceback", resultado.stdout + resultado.stderr)


    # O caminho do documento sem `status`, que nenhuma fixture exercitava.
    # Substitui um teste que comparava o TEXTO das duas linhas produtoras: ele
    # afirmava que estavam escritas igual e ficou verde enquanto `fragmentos`
    # referenciava uma constante que nunca importou. `or` faz curto-circuito,
    # entao so um documento realmente sem status avalia o operando da direita.
    # O teste anterior afirmava que os dois modulos importam a mesma constante —
    # o que nao prova que a USAM: reverter o uso no `hindsight` passava verde.
    # Este chama o produtor de verdade, no projeto de verdade.
    def test_hindsight_grava_indeterminado_quando_o_documento_nao_declara(self) -> None:
        # Em subprocesso, e nao com `os.chdir` em processo: `raiz()` resolve o
        # projeto por `MEMORIA_PROJETO_RAIZ` ou subindo do cwd, e na suite inteira
        # esse estado chega contaminado por quem rodou antes — o teste passava
        # sozinho e quebrava no conjunto. E o mesmo isolamento que `self.cli` usa.
        conteudo = (
            "---\n"
            "id: SEM-META\n"
            "titulo: Documento sem tipo nem status\n"
            "classificacao: interno\n"
            "---\n\n"
            "## Contexto\n\nNem `tipo` nem `status` no frontmatter.\n"
        )
        programa = (
            "import json, sys\n"
            "from memoria_evolutiva import hindsight\n"
            "item = hindsight._item('docs/sem-meta.md', sys.stdin.read())\n"
            "print(json.dumps(item['metadata']))\n"
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPOSITORIO) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUTF8"] = "1"
        env["MEMORIA_PROJETO_RAIZ"] = str(self.projeto)
        r = subprocess.run(
            [sys.executable, "-c", programa], cwd=self.projeto, env=env,
            input=conteudo, capture_output=True, text=True, encoding="utf-8",
            timeout=120,
        )
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        metadata = json.loads(r.stdout)

        self.assertEqual(lib.STATUS_INDETERMINADO, metadata["doc_status"])
        self.assertEqual(lib.TIPO_INDETERMINADO, metadata["doc_tipo"])

    def test_indexar_documento_sem_status_nao_quebra_e_grava_indeterminado(self) -> None:
        projeto_md = self.projeto / "docs/PROJETO.md"
        original = projeto_md.read_text(encoding="utf-8")
        sem_status = "\n".join(
            linha for linha in original.splitlines()
            if not linha.startswith("status:")
        ) + "\n"
        self.assertNotEqual(original, sem_status, "a fixture já não declarava status")
        projeto_md.write_text(sem_status, encoding="utf-8")

        r = self.cli("fragmentos", "gerar")
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

        manifesto = json.loads(
            (self.projeto / "docs/gerado/manifesto-fragmentos-v2.json").read_text(
                encoding="utf-8"
            )
        )
        nossos = [
            f for f in manifesto["fragmentos"]
            if f["source_uri"].startswith("docs/PROJETO.md")
        ]
        self.assertTrue(nossos, "o documento sem status nem chegou ao índice")
        for fragmento in nossos:
            self.assertEqual(lib.STATUS_INDETERMINADO, fragmento["doc_status"])

class HashDoConteudoTest(unittest.TestCase):
    def test_identidade_textual_normaliza_lf_crlf_sem_relaxar_binario(self) -> None:
        lf = b"linha um\nlinha dois\n"
        crlf = b"linha um\r\nlinha dois\r\n"
        self.assertEqual(lf, bytes_canonicos(crlf))
        self.assertEqual(sha256_canonico(lf), sha256_canonico(crlf))
        self.assertNotEqual(
            sha256_canonico(b"\x00linha\r\n"),
            sha256_canonico(b"\x00linha\n"),
        )

    def test_intencao_em_portugues_promove_nome_tecnico_do_arquivo(self) -> None:
        casos = (
            ("onde um pedido é excluído", "pedidos/deletar-pedido.php", "pedidos/resumo.php"),
            ("onde o pedido é gravado", "pedidos/salva-pedido.php", "pedidos/novo-pedido.php"),
            ("onde pesquisa cliente por cpf", "pedidos/searchCpfCnpj.php", "pedidos/clientes.php"),
            ("onde processa agregações", "includes/faturamento-proccess.php", "dashboard.php"),
        )
        for pergunta, esperado, generico in casos:
            with self.subTest(pergunta=pergunta):
                self.assertGreater(
                    contexto._pontuacao_caminho(pergunta, esperado),
                    contexto._pontuacao_caminho(pergunta, generico),
                )

    def test_cache_lexical_retem_fonte_estatica_mas_nao_a_pergunta(self) -> None:
        contexto._normalizar_estatico.cache_clear()
        contexto._pontuacao("consulta privada efemera", "fonte estática repetida")
        primeira = contexto._normalizar_estatico.cache_info()
        contexto._pontuacao("outra consulta privada", "fonte estática repetida")
        segunda = contexto._normalizar_estatico.cache_info()

        self.assertEqual(1, primeira.misses)
        self.assertEqual(1, segunda.misses)
        self.assertGreaterEqual(segunda.hits, 1)

    def test_fragmentacao_reconhece_titulos_setext(self) -> None:
        cabecalhos = _cabecalhos(
            "Título (teste)\n==============\n\n[Seção](https://exemplo.test)\n------\n\nCorpo.\n"
        )

        self.assertEqual(["título-teste", "seção"], [c["ancora"] for c in cabecalhos])
        self.assertEqual([1, 2], [c["nivel"] for c in cabecalhos])
        self.assertEqual([2, 5], [c["inicio"] for c in cabecalhos])

    def test_fragmentacao_nunca_corta_bloco_de_codigo_ou_tabela(self) -> None:
        codigo = "```python\n" + " ".join(f"valor{i}" for i in range(20)) + "\n```"
        tabela = "| Coluna | Valor |\n|---|---|\n| A | " + " ".join(
            f"dado{i}" for i in range(20)
        ) + " |"
        tabela_sem_bordas = "Coluna | Valor\n---|---\nA | " + " ".join(
            f"item{i}" for i in range(20)
        )
        codigo_indentado = "    " + " ".join(f"linha{i}" for i in range(20))

        partes_codigo = _partir_texto("Código", codigo, maximo=8, minimo=0)
        partes_tabela = _partir_texto("Tabela", tabela, maximo=8, minimo=0)
        partes_tabela_sem_bordas = _partir_texto(
            "Tabela", tabela_sem_bordas, maximo=8, minimo=0
        )
        partes_codigo_indentado = _partir_texto(
            "Código", codigo_indentado, maximo=8, minimo=0
        )

        self.assertEqual(1, len(partes_codigo))
        self.assertIn(codigo, partes_codigo[0])
        self.assertEqual(1, len(partes_tabela))
        self.assertIn(tabela, partes_tabela[0])
        self.assertEqual(1, len(partes_tabela_sem_bordas))
        self.assertIn(tabela_sem_bordas, partes_tabela_sem_bordas[0])
        self.assertEqual(1, len(partes_codigo_indentado))
        self.assertIn(codigo_indentado, partes_codigo_indentado[0])

    def test_consulta_normal_exclui_fragmento_superado_sem_apagar_historico(self) -> None:
        vigente = {"fragment_id": "A", "doc_status": "verificado"}
        superado = {"fragment_id": "B", "doc_status": "superado"}
        manifesto = {"fragmentos": [vigente, superado]}

        self.assertEqual([vigente], consultaveis(manifesto))
        self.assertEqual([vigente, superado], manifesto["fragmentos"])

    def test_mudanca_de_ambiente_no_corpo_altera_hash(self) -> None:
        producao = "# Corpo\nExecuta em `producao`.\n"
        homologacao = "# Corpo\nExecuta em `homologacao`.\n"

        self.assertNotEqual(hash_do_conteudo(producao), hash_do_conteudo(homologacao))

    def test_carimbo_exato_do_gerador_nao_altera_hash(self) -> None:
        antigo = "> Gerado por `memoria gerar` em `abc1234`.\n"
        novo = "> Gerado por `memoria gerar` em `def5678`.\n"

        # O estreitamento da regex não pode invalidar marcadores já gravados para a
        # linha que o algoritmo PHP normalizava corretamente.
        normalizado_legado = re.sub(r"em `[^`]*`\.$", "em `X`.", antigo, flags=re.M)
        hash_legado = hashlib.sha256(normalizado_legado.encode("utf-8")).hexdigest()[:16]

        self.assertEqual(hash_do_conteudo(antigo), hash_do_conteudo(novo))
        self.assertEqual(hash_legado, hash_do_conteudo(antigo))


class SegurancaMemoriaTest(unittest.TestCase):
    def test_redaction_deterministica_cobre_todas_as_regras_sem_reter_valores(self) -> None:
        original = (
            "-----BEGIN PRIVATE KEY-----\nABCDEF123456\n-----END PRIVATE KEY-----\n"
            "URL=https://usuario:senha-secreta@exemplo.invalid/api\n"
            "Authorization: Bearer abcdefghijklmnop\n"
            "client_secret=segredo-super-seguro\n"
            "Contato: pessoa@example.com\n"
            "CPF: 123.456.789-00\n"
        )
        with mock.patch.object(
            seguranca, "_cfg", return_value={"redaction_antes_retain": True}
        ):
            primeiro, auditoria_1 = seguranca.redigir(original)
            segundo, auditoria_2 = seguranca.redigir(original)

        self.assertEqual(primeiro, segundo)
        self.assertEqual(auditoria_1, auditoria_2)
        for segredo in (
            "ABCDEF123456", "usuario", "senha-secreta", "abcdefghijklmnop",
            "segredo-super-seguro", "pessoa@example.com", "123.456.789-00",
        ):
            self.assertNotIn(segredo, primeiro)
        self.assertEqual(6, auditoria_1["ocorrencias"])
        self.assertEqual(64, len(auditoria_1["conteudo_sha256"]))

    def test_redaction_nao_confunde_hash_com_cpf_ou_cnpj(self) -> None:
        digest = "10499995858cdb36f23f733434d2fdeaeacd6818d8ea1e17192d51b28f3abda0"
        with mock.patch.object(
            seguranca, "_cfg", return_value={"redaction_antes_retain": True}
        ):
            redigido, auditoria = seguranca.redigir(f"perfil: {digest}")

        self.assertEqual(f"perfil: {digest}", redigido)
        self.assertEqual(0, auditoria["ocorrencias"])

    def test_executor_retry_e_timeout_tem_limites_deterministicos(self) -> None:
        with self.assertRaises(executor.ExecutorEtapaErro) as falha:
            executor._rodar_com_retry(
                [sys.executable, "-c", "raise SystemExit(9)"],
                REPOSITORIO, time.monotonic() + 5, max_tentativas=2, backoff=0,
            )
        self.assertEqual(2, falha.exception.resultado["tentativas"])
        self.assertEqual(9, falha.exception.resultado["exit_code"])

        with self.assertRaises(executor.ExecutorTimeout):
            executor._rodar_com_retry(
                [sys.executable, "-c", "import time; time.sleep(2)"],
                REPOSITORIO, time.monotonic() + 0.1, max_tentativas=1, backoff=0,
            )
        with self.assertRaises(executor.ExecutorTimeout):
            executor._git_ate(REPOSITORIO, time.monotonic() - 1, "status")


class ConsultaHindsightTest(unittest.TestCase):
    def tearDown(self) -> None:
        hindsight._limpar_cache_consultas()

    def test_consulta_identica_usa_cache_e_devolve_copia_isolada(self) -> None:
        hindsight._limpar_cache_consultas()
        resposta = {"results": [{"text": "fonte atual"}]}
        with (
            mock.patch.object(hindsight, "_cfg", return_value={
                "consulta_budget": "mid",
                "consultas_paralelas": 2,
            }),
            mock.patch.object(hindsight, "_endpoint", return_value="http://127.0.0.1:8888"),
            mock.patch.object(hindsight, "_banco", return_value="fixture"),
            mock.patch.object(hindsight, "_tags", return_value=["projeto:fixture"]),
            mock.patch.object(hindsight, "_token_cache", return_value="marcador:janela"),
            mock.patch.object(hindsight, "_requisitar", return_value=resposta) as requisitar,
        ):
            primeira = hindsight.consultar("como executar?", max_tokens=512)
            primeira["results"][0]["text"] = "alterado pelo consumidor"
            segunda = hindsight.consultar("como executar?", max_tokens=512)

        self.assertEqual("fonte atual", segunda["results"][0]["text"])
        requisitar.assert_called_once()
        self.assertEqual("mid", requisitar.call_args.args[2]["budget"])

    def test_limite_de_consultas_concorrentes_e_respeitado(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        hindsight._limpar_cache_consultas()
        ativos = 0
        maximo = 0
        trava = threading.Lock()

        def requisitar(*args: object, **kwargs: object) -> dict:
            nonlocal ativos, maximo
            with trava:
                ativos += 1
                maximo = max(maximo, ativos)
            time.sleep(0.03)
            with trava:
                ativos -= 1
            return {"results": []}

        with mock.patch.object(hindsight, "_requisitar", side_effect=requisitar):
            with ThreadPoolExecutor(max_workers=8) as executor:
                list(executor.map(
                    lambda indice: hindsight._consultar_cache(
                        "http://127.0.0.1:8888", "fixture", ("vigente",),
                        f"pergunta {indice}", 512, "mid", "janela", 2,
                    ),
                    range(8),
                ))

        self.assertLessEqual(maximo, 2)
        self.assertGreaterEqual(maximo, 1)

    def test_cache_nao_retem_pergunta_bruta_na_chave(self) -> None:
        hindsight._limpar_cache_consultas()
        segredo = "consulta privada que nao deve ficar na chave"
        with mock.patch.object(hindsight, "_requisitar", return_value={"results": []}):
            hindsight._consultar_cache(
                "http://127.0.0.1:8888", "fixture", ("vigente",),
                segredo, 512, "mid", "janela", 2,
            )
        chaves = list(hindsight._CACHE_CONSULTAS)
        self.assertTrue(chaves)
        self.assertNotIn(segredo, repr(chaves))
        self.assertIn(hashlib.sha256(segredo.encode("utf-8")).hexdigest(), repr(chaves))


class DescobertaGraphifyTest(unittest.TestCase):
    def test_comando_encontra_executavel_instalado_por_uv_fora_do_path(self) -> None:
        with tempfile.TemporaryDirectory(prefix="graphify-uv-") as tmp:
            executavel = Path(tmp) / ("graphify.exe" if os.name == "nt" else "graphify")
            executavel.write_bytes(b"")
            with (
                mock.patch.object(grafo, "_cfg", return_value={"comando": ["graphify"]}),
                mock.patch.object(grafo.shutil, "which", return_value=None),
                mock.patch.object(grafo, "_executavel_uv", return_value=str(executavel)),
            ):
                comando = grafo._comando()

        self.assertEqual([str(executavel)], comando)

    def test_verificacao_simultanea_do_grafo_executa_uma_unica_vez(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        contexto._GRAFO_VERIFICACOES.clear()
        barreira = threading.Barrier(8)

        def verificar(*args: object, **kwargs: object) -> int:
            time.sleep(0.03)
            return 0

        def executar(_: int) -> int:
            barreira.wait()
            return contexto._verificar_grafo_compartilhado()

        with (
            mock.patch.object(contexto, "raiz", return_value=str(REPOSITORIO)),
            mock.patch.object(contexto.grafo, "verificar", side_effect=verificar) as chamada,
            ThreadPoolExecutor(max_workers=8) as executor,
        ):
            resultados = list(executor.map(executar, range(8)))
            posterior = contexto._verificar_grafo_compartilhado()

        self.assertEqual([0] * 8, resultados)
        self.assertEqual(0, posterior)
        self.assertEqual(2, chamada.call_count)

    def test_projeto_somente_sql_usa_cobertura_literal_sem_forjar_ast(self) -> None:
        with mock.patch.object(grafo, "_cfg", return_value={
            "extensoes_literais": [".sql"], "cobertura_minima": 1.0,
        }):
            metricas = grafo._validar_conteudo_grafo(
                {"nodes": []}, {"schema.sql": "a" * 64}
            )
        self.assertEqual([], metricas["fontes_representadas"])
        self.assertEqual(["schema.sql"], metricas["fontes_literais"])
        self.assertEqual(1.0, metricas["cobertura_total"])

    def test_extensao_estrutural_nao_pode_ser_rebaixada_para_literal(self) -> None:
        with mock.patch.object(grafo, "_cfg", return_value={
            "extensoes_literais": [".php"],
        }):
            with self.assertRaisesRegex(grafo.GrafoErro, "somente extensões sem AST"):
                grafo._validar_conteudo_grafo(
                    {"nodes": []}, {"index.php": "a" * 64}
                )


class BancosLocaisTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="teste-bancos-")
        self.projeto = Path(self._tmp.name) / "projeto"
        (self.projeto / "src").mkdir(parents=True)
        (self.projeto / "src/app.py").write_text("def executar():\n    return 1\n", encoding="utf-8")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPOSITORIO) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUTF8"] = "1"
        self.env = env
        instalado = self.cli(
            "instalar", "--projeto=banco-fixture", "--codigo=src", "--sem-bancos"
        )
        self.assertEqual(0, instalado.returncode, instalado.stdout + instalado.stderr)

        self.requisicoes: list[tuple[str, dict]] = []
        requisicoes = self.requisicoes
        persistido: dict[str, str] = {}
        self.estado_hindsight = {"memory_unit_count": 1}
        estado_hindsight = self.estado_hindsight
        self.texto_recall = "memória encontrada"
        teste = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - contrato de BaseHTTPRequestHandler
                tamanho = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(tamanho) or b"{}")
                requisicoes.append((self.path, payload))
                if not self.path.endswith("/recall"):
                    for item in payload["items"]:
                        persistido[item["document_id"]] = item["content"]
                corpo = (
                    {"results": [{
                        "text": teste.texto_recall,
                        "metadata": {"source_uri": "docs/PROJETO.md"},
                        "document_id": "memoria-evolutiva:banco-fixture:docs/PROJETO.md",
                    }]}
                    if self.path.endswith("/recall") else {
                        "success": True,
                        "items": len(payload.get("items", [])),
                        **({"operation_id": payload["operation_id"]}
                           if payload.get("async") else {}),
                    }
                )
                dados = json.dumps(corpo).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            def do_GET(self) -> None:  # noqa: N802 - contrato de BaseHTTPRequestHandler
                from urllib.parse import unquote
                if "/operations/" in self.path:
                    dados = b'{"status": "completed"}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(dados)))
                    self.end_headers()
                    self.wfile.write(dados)
                    return
                doc_id = unquote(self.path.rsplit("/", 1)[-1])
                if doc_id not in persistido:
                    self.send_response(404)
                    self.end_headers()
                    return
                dados = json.dumps({
                    "id": doc_id,
                    "original_text": persistido.get(doc_id),
                    "memory_unit_count": estado_hindsight["memory_unit_count"],
                    "content_hash": "fake",
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            def do_DELETE(self) -> None:  # noqa: N802 - contrato de BaseHTTPRequestHandler
                from urllib.parse import unquote
                persistido.pop(unquote(self.path.rsplit("/", 1)[-1]), None)
                dados = b'{"success": true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.servidor.serve_forever, daemon=True)
        self.thread.start()

        falso = self.projeto / "fake_graphify.py"
        falso.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "if sys.argv[1] == '--version':\n"
            "    versao = Path('.fake_graphify_version')\n"
            "    print(versao.read_text().strip() if versao.exists() else 'fake-graphify 1.0')\n"
            "elif sys.argv[1] in ('extract', 'update'):\n"
            "    if Path('.fake_graphify_fail').exists():\n"
            "        print('Nothing to update or rebuild failed - check output above')\n"
            "        raise SystemExit(0)\n"
            "    out = Path('graphify-out'); out.mkdir(exist_ok=True)\n"
            "    fontes = ['src/app.py', 'fake_graphify.py']\n"
            "    quantidade = 2 if Path('.fake_graphify_shrink').exists() else 10\n"
            "    nodes = [{'id': f'n{i}', 'name': 'executar' if i == 0 else f'no{i}', "
            "'source_file': fontes[i % 2], 'start_line': 1} for i in range(quantidade)]\n"
            "    (out / 'graph.json').write_text(json.dumps({'nodes': nodes, 'links': []}), encoding='utf-8')\n"
            "    (out / 'GRAPH_REPORT.md').write_text('# Grafo\\n', encoding='utf-8')\n"
            "elif sys.argv[1] == 'query':\n"
            "    print('executar -> retorno')\n"
            "else:\n"
            "    raise SystemExit(2)\n",
            encoding="utf-8",
        )
        cfg_path = self.projeto / "padrao.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["acervos"]["indice"] = "externo"
        cfg["memoria"].update({
            "ativo": True,
            "obrigatorio": True,
            "ferramenta": "hindsight",
            "endpoint": f"http://127.0.0.1:{self.servidor.server_port}",
            "banco": "banco-fixture",
            "marcador": "docs/.hindsight-indexado.json",
        })
        cfg["grafo"].update({
            "ativo": True,
            "obrigatorio": True,
            "ferramenta": "graphify",
            "comando": [sys.executable, str(falso)],
            "arquivo": "graphify-out/graph.json",
            "marcador": ".memoria/bancos/graphify.json",
        })
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.servidor.shutdown()
        self.servidor.server_close()
        self.thread.join(timeout=5)
        self._tmp.cleanup()

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "memoria_evolutiva", *args],
            cwd=self.projeto, env=self.env, capture_output=True, text=True,
            encoding="utf-8", timeout=120,
        )

    def test_sincroniza_valida_e_consulta_os_dois_bancos(self) -> None:
        sincronizar = self.cli("bancos", "sincronizar")
        self.assertEqual(0, sincronizar.returncode, sincronizar.stdout + sincronizar.stderr)
        self.assertTrue((self.projeto / "docs/.hindsight-indexado.json").is_file())
        self.assertTrue((self.projeto / "graphify-out/graph.json").is_file())
        self.assertTrue((self.projeto / ".memoria/bancos/graphify.json").is_file())

        caminho, payload = self.requisicoes[0]
        self.assertEqual("/v1/default/banks/banco-fixture/memories", caminho)
        self.assertEqual("replace", payload["items"][0]["update_mode"])
        self.assertTrue(payload["items"][0]["document_id"].startswith(
            "memoria-evolutiva:banco-fixture:docs/"
        ))
        self.assertIn("source_uri", payload["items"][0]["metadata"])
        projeto_item = next(
            item for _, req in self.requisicoes for item in req.get("items", [])
            if item["metadata"].get("source_uri") == "docs/PROJETO.md"
        )
        self.assertEqual("verificado", projeto_item["metadata"]["doc_status"])
        self.assertIn("vigente", projeto_item["tags"])
        consulta = self.cli("bancos", "consultar", "--pergunta=como executar?")
        self.assertEqual(0, consulta.returncode, consulta.stdout + consulta.stderr)
        self.assertEqual("all_strict", self.requisicoes[-1][1]["tags_match"])
        self.assertIn("vigente", self.requisicoes[-1][1]["tags"])
        self.assertIn("memória encontrada", consulta.stdout)
        self.assertIn("executar -> retorno", consulta.stdout)

    def test_sql_sem_ast_fica_declarado_como_cobertura_literal(self) -> None:
        sql = self.projeto / "src/schema.sql"
        sql.write_text(
            "CREATE TABLE pedidos (id INTEGER PRIMARY KEY);\n", encoding="utf-8"
        )

        sincronizar = self.cli("bancos", "sincronizar")
        marcador = json.loads(
            (self.projeto / ".memoria/bancos/graphify.json").read_text(encoding="utf-8")
        )
        contexto_sql = self.cli(
            "contexto", "--pergunta=CREATE TABLE pedidos", "--perfil=engenharia-leitura",
            "--json",
        )

        self.assertEqual(0, sincronizar.returncode, sincronizar.stdout + sincronizar.stderr)
        self.assertIn("src/schema.sql", marcador["fontes_literais"])
        self.assertEqual([], marcador["fontes_sem_cobertura"])
        self.assertEqual(1.0, marcador["cobertura_estrutural"])
        self.assertEqual(1.0, marcador["cobertura_total"])
        self.assertEqual(0, contexto_sql.returncode, contexto_sql.stdout + contexto_sql.stderr)
        codigo = json.loads(contexto_sql.stdout)["codigo"]
        self.assertTrue(codigo[0]["source_uri"].startswith("src/schema.sql#"), codigo)
        self.assertIn("literal-codigo", codigo[0]["estrategias"])

    def test_sinal_semantico_generico_nao_expulsa_match_literal_exato(self) -> None:
        sincronizar = self.cli("bancos", "sincronizar")
        self.texto_recall = (self.projeto / "docs/PROJETO.md").read_text(encoding="utf-8")
        contexto_cli = self.cli(
            "contexto",
            "--pergunta=como a execução por cron isola a documentação com checkpoints e worktree?",
            "--perfil=automacao-codigo",
            "--json",
        )

        self.assertEqual(0, sincronizar.returncode, sincronizar.stdout + sincronizar.stderr)
        self.assertEqual(0, contexto_cli.returncode, contexto_cli.stdout + contexto_cli.stderr)
        envelope = json.loads(contexto_cli.stdout)
        self.assertTrue(envelope["fontes"])
        self.assertTrue(envelope["fontes"][0]["source_uri"].startswith(
            "docs/runbooks/documentacao-autonoma.md#execução-por-cron"
        ))
        self.assertIn("literal", envelope["fontes"][0]["estrategias"])

    def test_nos_repetidos_na_mesma_linha_nao_inflam_ranking_do_codigo(self) -> None:
        (self.projeto / "src/faturamento.py").write_text(
            "def executar_faturamento():\n    return 'faturamento'\n", encoding="utf-8"
        )
        falso = self.projeto / "fake_graphify.py"
        nos = [
            {
                "id": f"generico-{i}", "name": "onde busca implementada",
                "source_file": "src/app.py", "start_line": 1,
            }
            for i in range(30)
        ] + [
            {
                "id": "faturamento", "name": "executar_faturamento",
                "source_file": "src/faturamento.py", "start_line": 1,
            },
            {
                "id": "ferramenta", "name": "fake_graphify",
                "source_file": "fake_graphify.py", "start_line": 1,
            },
        ]
        falso.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "if sys.argv[1] == '--version': print('fake-graphify 2.0')\n"
            "elif sys.argv[1] in ('extract', 'update'):\n"
            " out=Path('graphify-out'); out.mkdir(exist_ok=True)\n"
            f" (out/'graph.json').write_text(json.dumps({{'nodes': {nos!r}, 'links': []}}), encoding='utf-8')\n"
            "elif sys.argv[1] == 'query': print('faturamento')\n"
            "else: raise SystemExit(2)\n",
            encoding="utf-8",
        )

        sincronizar = self.cli("bancos", "sincronizar")
        resposta = self.cli(
            "contexto", "--pergunta=onde está implementada a busca de faturamento?",
            "--perfil=engenharia-leitura", "--json",
        )

        self.assertEqual(0, sincronizar.returncode, sincronizar.stdout + sincronizar.stderr)
        self.assertEqual(0, resposta.returncode, resposta.stdout + resposta.stderr)
        codigo = json.loads(resposta.stdout)["codigo"]
        self.assertTrue(codigo, resposta.stdout)
        self.assertTrue(codigo[0]["source_uri"].startswith("src/faturamento.py#"), codigo)

    def test_retain_redige_dados_e_exclui_documento_secreto_antes_do_envio(self) -> None:
        (self.projeto / "docs/funcional/FDD-DADOS.md").write_text(
            "---\nid: FDD-DADOS\ntipo: fdd\nprojeto: banco-fixture\n"
            "titulo: Dados operacionais\nstatus: verificado\nclassificacao: restrito\n"
            "produtos:\n  - produto-a\ntenants:\n  - tenant-a\n---\n\n"
            "# Dados\n\n## Exemplo\n\nContato joao@example.com, CPF 123.456.789-00 "
            "e api_key=abc123456789.\n",
            encoding="utf-8",
        )
        (self.projeto / "docs/funcional/FDD-NAO-INDEXAR.md").write_text(
            "---\nid: FDD-NAO-INDEXAR\ntipo: fdd\nprojeto: banco-fixture\n"
            "titulo: Nunca indexar\nstatus: verificado\n"
            "classificacao: secreto-nao-indexar\n---\n\n"
            "# Nunca indexar\n\n## Segredo\n\nSENTINELA-NAO-PODE-SAIR.\n",
            encoding="utf-8",
        )

        sincronizar = self.cli("bancos", "sincronizar")
        itens = [item for _, req in self.requisicoes for item in req.get("items", [])]
        enviado = "\n".join(item["content"] for item in itens)
        dados = next(
            item for item in itens
            if item["metadata"].get("source_uri") == "docs/funcional/FDD-DADOS.md"
        )
        marcador = json.loads((
            self.projeto / "docs/.hindsight-indexado.json"
        ).read_text(encoding="utf-8"))

        self.assertEqual(0, sincronizar.returncode, sincronizar.stdout + sincronizar.stderr)
        self.assertNotIn("joao@example.com", enviado)
        self.assertNotIn("123.456.789-00", enviado)
        self.assertNotIn("abc123456789", enviado)
        self.assertNotIn("SENTINELA-NAO-PODE-SAIR", enviado)
        self.assertIn("[DADO-REMOVIDO:email]", dados["content"])
        self.assertIn("[DADO-REMOVIDO:cpf-cnpj]", dados["content"])
        self.assertIn("[DADO-REMOVIDO:segredo-configuracao]", dados["content"])
        self.assertEqual("restrito", dados["metadata"]["classificacao"])
        self.assertEqual(["produto-a"], json.loads(dados["metadata"]["produtos"]))
        self.assertEqual(["tenant-a"], json.loads(dados["metadata"]["tenants"]))
        self.assertGreaterEqual(int(dados["metadata"]["redaction_ocorrencias"]), 3)
        self.assertTrue(all(
            isinstance(valor, str) for valor in dados["metadata"].values()
        ), "a API oficial do Hindsight aceita somente metadata textual")
        prova = marcador["prova_do_provedor"]
        self.assertEqual("redaction-deterministica-v1", prova["redaction"]["algoritmo"])
        self.assertGreaterEqual(prova["redaction"]["ocorrencias"], 3)
        self.assertEqual(64, len(prova["seguranca_fingerprint"]))

    def test_canary_confirma_bank_ativo_perfil_e_frescor(self) -> None:
        sincronizar = self.cli("bancos", "sincronizar")
        adaptadores = self.cli("adaptadores", "gerar")
        for comando in (
            ["git", "init"],
            ["git", "config", "user.email", "teste@example.invalid"],
            ["git", "config", "user.name", "Teste"],
            ["git", "add", "."],
            ["git", "commit", "-m", "fixture"],
        ):
            git = subprocess.run(
                comando, cwd=self.projeto, capture_output=True, text=True, encoding="utf-8"
            )
            self.assertEqual(0, git.returncode, git.stdout + git.stderr)
        canary = self.cli(
            "adaptadores", "canary", "--plataforma=hermes",
            "--perfil=engenharia-leitura", "--json",
        )

        self.assertEqual(0, sincronizar.returncode, sincronizar.stdout + sincronizar.stderr)
        self.assertEqual(0, adaptadores.returncode, adaptadores.stdout + adaptadores.stderr)
        self.assertEqual(0, canary.returncode, canary.stdout + canary.stderr)
        payload = json.loads(canary.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual("banco-fixture", payload["projeto"])
        self.assertEqual("banco-fixture", payload["banco"])
        self.assertEqual("confirmado", payload["banco_estado"])
        self.assertEqual("engenharia-leitura", payload["perfil"])
        self.assertEqual("confirmado", payload["frescor"])
        self.assertGreater(payload["fontes_confirmadas"], 0)
        self.assertRegex(payload["commit"], r"^[0-9a-f]{40}$")

    def test_contexto_cli_mcp_e_http_devolvem_o_mesmo_envelope(self) -> None:
        sincronizar = self.cli("bancos", "sincronizar")
        self.assertEqual(0, sincronizar.returncode, sincronizar.stdout + sincronizar.stderr)

        cli = self.cli(
            "contexto", "--pergunta=como executar", "--perfil=engenharia-leitura", "--json"
        )
        self.assertEqual(0, cli.returncode, cli.stdout + cli.stderr)
        esperado = json.loads(cli.stdout)
        self.assertIn("semantica", esperado["estrategias"])
        self.assertIn("estrutural", esperado["estrategias"])
        self.assertTrue(esperado["fontes"])
        self.assertTrue(esperado["codigo"])
        self.assertGreater(esperado["comparacao_sombra"]["documentos_semanticos"], 0)

        requisicao_mcp = {
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {
                "name": "memoria_contexto",
                "arguments": {
                    "pergunta": "como executar", "perfil": "engenharia-leitura"
                },
            },
        }
        mcp = subprocess.run(
            [sys.executable, "-m", "memoria_evolutiva", "contexto", "mcp"],
            cwd=self.projeto, env=self.env, input=json.dumps(requisicao_mcp) + "\n",
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertEqual(0, mcp.returncode, mcp.stdout + mcp.stderr)
        resposta_mcp = json.loads(mcp.stdout)
        self.assertEqual(esperado, resposta_mcp["result"]["structuredContent"])
        self.assertFalse(resposta_mcp["result"]["isError"])

        invalida = dict(requisicao_mcp)
        invalida["params"] = {
            "name": "memoria_contexto",
            "arguments": {"pergunta": {"objeto": True}, "perfil": "engenharia-leitura"},
        }
        mcp_invalido = subprocess.run(
            [sys.executable, "-m", "memoria_evolutiva", "contexto", "mcp"],
            cwd=self.projeto, env=self.env, input=json.dumps(invalida) + "\n",
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertTrue(json.loads(mcp_invalido.stdout)["result"]["isError"])

        sem_perfil = dict(requisicao_mcp)
        sem_perfil["params"] = {
            "name": "memoria_contexto", "arguments": {"pergunta": "como executar"}
        }
        mcp_sem_perfil = subprocess.run(
            [sys.executable, "-m", "memoria_evolutiva", "contexto", "mcp"],
            cwd=self.projeto, env=self.env, input=json.dumps(sem_perfil) + "\n",
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertTrue(json.loads(mcp_sem_perfil.stdout)["result"]["isError"])

        contrato_invalido = dict(requisicao_mcp)
        contrato_invalido["params"] = {
            "name": "memoria_contexto",
            "arguments": {
                "pergunta": "como executar", "perfil": "engenharia-leitura",
                "max_tokens": None, "campo_inventado": True,
            },
        }
        mcp_contrato_invalido = subprocess.run(
            [sys.executable, "-m", "memoria_evolutiva", "contexto", "mcp"],
            cwd=self.projeto, env=self.env, input=json.dumps(contrato_invalido) + "\n",
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertTrue(json.loads(mcp_contrato_invalido.stdout)["result"]["isError"])
        self.assertIn("campo_inventado", mcp_contrato_invalido.stdout)

        max_tokens_nulo = dict(requisicao_mcp)
        max_tokens_nulo["params"] = {
            "name": "memoria_contexto",
            "arguments": {
                "pergunta": "como executar", "perfil": "engenharia-leitura",
                "max_tokens": None,
            },
        }
        mcp_max_tokens_nulo = subprocess.run(
            [sys.executable, "-m", "memoria_evolutiva", "contexto", "mcp"],
            cwd=self.projeto, env=self.env, input=json.dumps(max_tokens_nulo) + "\n",
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertTrue(json.loads(mcp_max_tokens_nulo.stdout)["result"]["isError"])
        self.assertIn("max_tokens", mcp_max_tokens_nulo.stdout)

        servidor = subprocess.Popen(
            [sys.executable, "-m", "memoria_evolutiva", "contexto", "http",
             "--porta=0", "--uma-requisicao"],
            cwd=self.projeto, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8",
        )
        try:
            pronto = servidor.stderr.readline().strip()
            match = re.search(r"http://127\.0\.0\.1:(\d+)", pronto)
            self.assertIsNotNone(match, pronto)
            payload = json.dumps({
                "pergunta": "como executar", "perfil": "engenharia-leitura"
            }).encode("utf-8")
            from urllib import request
            resposta = request.urlopen(request.Request(
                f"http://127.0.0.1:{match.group(1)}/contexto",
                data=payload, headers={"Content-Type": "application/json"}, method="POST",
            ), timeout=120)
            envelope_http = json.loads(resposta.read().decode("utf-8"))
            self.assertEqual(esperado, envelope_http)

            recalls_antes = sum(
                1 for caminho, _ in self.requisicoes if caminho.endswith("/recall")
            )
            restrito = self.cli(
                "contexto", "--pergunta=memória encontrada",
                "--perfil=atendimento", "--produto=produto-a", "--tenant=tenant-a",
                "--json",
            )
            envelope_restrito = json.loads(restrito.stdout)
            self.assertEqual(0, restrito.returncode, restrito.stdout + restrito.stderr)
            self.assertEqual(0, envelope_restrito["comparacao_sombra"]["documentos_semanticos"])
            self.assertNotIn("semantica", envelope_restrito["estrategias"])
            self.assertEqual(
                recalls_antes,
                sum(1 for caminho, _ in self.requisicoes if caminho.endswith("/recall")),
                "pergunta de cliente não pode entrar no recall do banco do projeto",
            )
        finally:
            servidor.wait(timeout=120)
            if servidor.poll() is None:
                servidor.terminate()
            if servidor.stdout:
                servidor.stdout.close()
            if servidor.stderr:
                servidor.stderr.close()

        (self.projeto / "src/app.py").write_text("def executar():\n    return 2\n", encoding="utf-8")
        stale = self.cli("bancos", "status")
        bloqueada = self.cli("bancos", "consultar", "--pergunta=como executar?")
        self.assertEqual(1, stale.returncode)
        self.assertIn("MUDARAM", stale.stdout)
        self.assertEqual(1, bloqueada.returncode)
        self.assertIn("bloqueada", bloqueada.stdout)

    def test_status_ao_vivo_reprova_banco_apagado_mesmo_com_marcador_verde(self) -> None:
        primeira = self.cli("bancos", "sincronizar")
        self.assertEqual(0, primeira.returncode, primeira.stdout + primeira.stderr)
        # Simula limpeza do Hindsight local sem tocar nos hashes versionados.
        self.requisicoes.clear()
        # O dicionário vive no closure do handler; DELETE cada documento pela API falsa.
        from urllib import parse, request
        marcador = json.loads(
            (self.projeto / "docs/.hindsight-indexado.json").read_text(encoding="utf-8")
        )
        for doc_id in marcador["prova_do_provedor"]["document_ids"].values():
            request.urlopen(request.Request(
                f"http://127.0.0.1:{self.servidor.server_port}/v1/default/banks/banco-fixture/documents/"
                + parse.quote(doc_id, safe=""), method="DELETE"
            )).read()

        status = self.cli("bancos", "status")
        reparado = self.cli("bancos", "sincronizar")

        self.assertEqual(1, status.returncode, status.stdout + status.stderr)
        self.assertIn("Hindsight ao vivo", status.stdout)
        self.assertEqual(0, reparado.returncode, reparado.stdout + reparado.stderr)

    def test_status_reprova_graph_json_corrompido_mesmo_com_hashes_de_fontes_iguais(self) -> None:
        primeira = self.cli("bancos", "sincronizar")
        self.assertEqual(0, primeira.returncode, primeira.stdout + primeira.stderr)
        (self.projeto / "graphify-out/graph.json").write_text("{corrompido", encoding="utf-8")

        status = self.cli("bancos", "status", "--offline")

        self.assertEqual(1, status.returncode, status.stdout + status.stderr)
        self.assertIn("marcador do Graphify inválido", status.stdout)

    def test_sincronizar_reconstroi_grafo_quando_versao_muda(self) -> None:
        primeira = self.cli("bancos", "sincronizar")
        self.assertEqual(0, primeira.returncode, primeira.stdout + primeira.stderr)
        (self.projeto / ".fake_graphify_version").write_text(
            "fake-graphify 2.0\n", encoding="utf-8"
        )

        defasado = self.cli("bancos", "status")
        reparado = self.cli("bancos", "sincronizar")

        self.assertEqual(1, defasado.returncode, defasado.stdout + defasado.stderr)
        self.assertIn("versão do Graphify mudou", defasado.stdout)
        self.assertEqual(0, reparado.returncode, reparado.stdout + reparado.stderr)
        marcador = json.loads(
            (self.projeto / ".memoria/bancos/graphify.json").read_text(encoding="utf-8")
        )
        self.assertEqual("fake-graphify 2.0", marcador["versao"])

    def test_hindsight_grande_usa_operacao_assincrona_e_confirma_documentos(self) -> None:
        cfg_path = self.projeto / "padrao.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["memoria"]["assincrono_acima_de_bytes"] = 1
        cfg["memoria"]["intervalo_poll_segundos"] = 0.01
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

        sincronizar = self.cli("bancos", "sincronizar")

        self.assertEqual(0, sincronizar.returncode, sincronizar.stdout + sincronizar.stderr)
        retains = [payload for caminho, payload in self.requisicoes
                   if caminho.endswith("/memories")]
        self.assertTrue(retains)
        self.assertTrue(retains[0]["async"])
        self.assertIn("operation_id", retains[0])

    def test_nao_marca_hindsight_sem_memoria_persistida(self) -> None:
        self.estado_hindsight["memory_unit_count"] = 0

        sincronizar = self.cli("bancos", "sincronizar")

        self.assertEqual(1, sincronizar.returncode, sincronizar.stdout + sincronizar.stderr)
        self.assertIn("não encontrou memórias", sincronizar.stdout)
        self.assertFalse((self.projeto / "docs/.hindsight-indexado.json").exists())
        self.assertTrue((self.projeto / "graphify-out/graph.json").exists())

    def test_nao_marca_graphify_quando_reconstrucao_e_recusada(self) -> None:
        primeira = self.cli("bancos", "sincronizar")
        self.assertEqual(0, primeira.returncode, primeira.stdout + primeira.stderr)
        marcador = self.projeto / ".memoria/bancos/graphify.json"
        estado_anterior = marcador.read_bytes()
        (self.projeto / "src/app.py").write_text("def executar():\n    return 3\n", encoding="utf-8")
        (self.projeto / ".fake_graphify_fail").write_text("1\n", encoding="utf-8")

        segunda = self.cli("bancos", "sincronizar")

        self.assertEqual(1, segunda.returncode, segunda.stdout + segunda.stderr)
        self.assertIn("recusou a reconstrução", segunda.stdout)
        self.assertEqual(estado_anterior, marcador.read_bytes())

    def test_graphify_nao_substitui_grafo_por_colapso_anormal(self) -> None:
        primeira = self.cli("bancos", "sincronizar")
        self.assertEqual(0, primeira.returncode, primeira.stdout + primeira.stderr)
        marcador = self.projeto / ".memoria/bancos/graphify.json"
        grafo = self.projeto / "graphify-out/graph.json"
        estado_anterior = marcador.read_bytes()
        grafo_anterior = grafo.read_bytes()
        (self.projeto / "src/app.py").write_text("def executar():\n    return 9\n", encoding="utf-8")
        (self.projeto / ".fake_graphify_shrink").write_text("1\n", encoding="utf-8")

        segunda = self.cli("bancos", "sincronizar")

        self.assertEqual(1, segunda.returncode, segunda.stdout + segunda.stderr)
        self.assertIn("redução residual", segunda.stdout)
        self.assertEqual(estado_anterior, marcador.read_bytes())
        self.assertEqual(grafo_anterior, grafo.read_bytes())

    def test_status_reprova_marcador_graphify_corrompido_sem_traceback(self) -> None:
        primeira = self.cli("bancos", "sincronizar")
        self.assertEqual(0, primeira.returncode, primeira.stdout + primeira.stderr)
        marcador = self.projeto / ".memoria/bancos/graphify.json"
        marcador.write_text('{"schema": 1, "provedor": "graphify", "arquivos": []}\n', encoding="utf-8")

        status = self.cli("bancos", "status")

        self.assertEqual(1, status.returncode, status.stdout + status.stderr)
        self.assertIn("marcador do Graphify inválido", status.stdout)
        self.assertNotIn("Traceback", status.stdout + status.stderr)


def _sem_acento(texto: str) -> str:
    import unicodedata

    return "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if unicodedata.category(c) != "Mn"
    )


class CicloAutonomoTest(unittest.TestCase):
    def test_inicio_verde_nao_reescreve_documentacao(self) -> None:
        canary = {"ok": True, "falhas": [], "frescor": "confirmado"}
        with (
            mock.patch.object(ciclo, "_cfg", return_value={"auto_reparar_no_inicio": True}),
            mock.patch.object(ciclo.adaptadores, "_plataformas", return_value=("codex",)),
            mock.patch.object(
                ciclo.adaptadores, "_perfil_canary", return_value="engenharia-leitura"
            ),
            mock.patch.object(ciclo.provisao, "garantir", return_value={"ok": True}),
            mock.patch.object(ciclo.adaptadores, "canary", return_value=(0, canary)),
            mock.patch.object(ciclo.documentar, "executar") as documentar,
        ):
            rc, saida = ciclo.executar("iniciar", "codex", "engenharia-leitura")

        self.assertEqual(0, rc)
        self.assertTrue(saida["ok"])
        self.assertFalse(saida["auto_reparado"])
        self.assertFalse(saida["publicado"])
        self.assertFalse(saida["commit_criado"])
        documentar.assert_not_called()

    def test_inicio_velho_repara_e_repete_canary_sem_decisao_humana(self) -> None:
        velho = {"ok": False, "falhas": ["frescor não confirmado"]}
        novo = {"ok": True, "falhas": [], "frescor": "confirmado"}
        with (
            mock.patch.object(ciclo, "_cfg", return_value={"auto_reparar_no_inicio": True}),
            mock.patch.object(ciclo.adaptadores, "_plataformas", return_value=("claude",)),
            mock.patch.object(
                ciclo.adaptadores, "_perfil_canary", return_value="engenharia-leitura"
            ),
            mock.patch.object(ciclo.provisao, "garantir", return_value={"ok": True}),
            mock.patch.object(ciclo, "_lock_mutacao", return_value=mock.MagicMock()),
            mock.patch.object(
                ciclo.adaptadores, "canary", side_effect=[(1, velho), (0, novo)]
            ) as canary,
            mock.patch.object(ciclo.documentar, "executar", return_value=0) as documentar,
        ):
            rc, saida = ciclo.executar("iniciar", "claude", "engenharia-leitura")

        self.assertEqual(0, rc)
        self.assertTrue(saida["ok"])
        self.assertTrue(saida["auto_reparado"])
        self.assertEqual(2, canary.call_count)
        documentar.assert_called_once_with()

    def test_atualizar_falha_fechada_sem_canary_quando_documentacao_falha(self) -> None:
        with (
            mock.patch.object(ciclo, "_cfg", return_value={"auto_reparar_no_inicio": True}),
            mock.patch.object(ciclo.adaptadores, "_plataformas", return_value=("hermes",)),
            mock.patch.object(
                ciclo.adaptadores, "_perfil_canary", return_value="engenharia-leitura"
            ),
            mock.patch.object(ciclo.provisao, "garantir", return_value={"ok": True}),
            mock.patch.object(ciclo, "_lock_mutacao", return_value=mock.MagicMock()),
            mock.patch.object(ciclo.documentar, "executar", return_value=1),
            mock.patch.object(ciclo.adaptadores, "canary") as canary,
        ):
            rc, saida = ciclo.executar("atualizar", "hermes", "engenharia-leitura")

        self.assertEqual(1, rc)
        self.assertFalse(saida["ok"])
        self.assertIn("atualização documental", saida["erro"])
        canary.assert_not_called()

    def test_identidade_invalida_e_recusada_antes_dos_provedores(self) -> None:
        with (
            mock.patch.object(ciclo, "_cfg", return_value={"auto_reparar_no_inicio": True}),
            mock.patch.object(ciclo.adaptadores, "_plataformas", return_value=("codex",)),
            mock.patch.object(
                ciclo.adaptadores, "_perfil_canary", return_value="engenharia-leitura"
            ),
            mock.patch.object(ciclo.provisao, "garantir") as garantir,
        ):
            rc, saida = ciclo.executar("iniciar", "plataforma-inventada", "engenharia-leitura")

        self.assertEqual(1, rc)
        self.assertFalse(saida["ok"])
        self.assertIn("plataforma não declarada", saida["erro"])
        garantir.assert_not_called()

    def test_configuracao_invalida_retorna_falha_controlada(self) -> None:
        with mock.patch.object(ciclo, "_cfg", side_effect=provisao.ProvisaoErro("inválida")):
            rc, saida = ciclo.executar("iniciar", "codex", "engenharia-leitura")

        self.assertEqual(1, rc)
        self.assertEqual("inválida", saida["erro"])

    def test_agendador_executa_somente_ciclo_fechado(self) -> None:
        configuracao = {
            "adaptadores": {
                "plataformas": ["codex", "claude"],
                "perfil_canary": "engenharia-leitura",
            }
        }
        ciclo_saida = {
            "schema": 1, "ok": True, "publicado": False,
            "commit_criado": False, "erro": None,
        }
        with (
            mock.patch.object(agendador, "_cfg", return_value={"horario_local": "02:15"}),
            mock.patch.object(agendador, "config", return_value=configuracao),
            mock.patch.object(agendador.ciclo, "executar", return_value=(0, ciclo_saida)) as executar,
        ):
            rc, saida = agendador.executar()

        self.assertEqual(0, rc)
        executar.assert_called_once_with("atualizar", "codex", "engenharia-leitura")
        self.assertEqual("nao_acessado", saida["banco_negocio"])
        self.assertFalse(saida["publicado"])
        self.assertFalse(saida["commit_criado"])

    def test_agendador_windows_registra_comando_fixo_sem_shell_ou_banco(self) -> None:
        cfg = {"horario_local": "02:15"}
        script = Path("C:/projeto/.memoria/agendador/atualizar.ps1")
        _, argumentos_esperados = agendador._acao_windows(script)
        xml = (
            '<?xml version="1.0"?><Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
            '<Triggers><CalendarTrigger><StartBoundary>2026-08-19T02:15:00</StartBoundary>'
            '<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger></Triggers>'
            '<Actions><Exec><Command>powershell.exe</Command>'
            f'<Arguments>{argumentos_esperados}</Arguments></Exec></Actions></Task>'
        )
        respostas = [
            subprocess.CompletedProcess([], 0, "", ""),
            subprocess.CompletedProcess([], 0, xml, ""),
        ]
        with (
            mock.patch.object(agendador, "_cfg", return_value=cfg),
            mock.patch.object(agendador, "_windows", return_value=True),
            mock.patch.object(agendador, "_nome_tarefa", return_value="MemoriaEvolutiva-teste-123"),
            mock.patch.object(agendador, "_estado", return_value=script.parent),
            mock.patch.object(agendador, "_subprocess", side_effect=respostas) as rodar,
        ):
            agendador._registrar(script)
            registrado = agendador._status_sistema()

        self.assertTrue(registrado)
        comando = rodar.call_args_list[0].args[0]
        self.assertEqual("schtasks.exe", comando[0])
        self.assertIn("/SC", comando)
        self.assertIn("DAILY", comando)
        self.assertIn("/ST", comando)
        self.assertIn("02:15", comando)
        unido = " ".join(comando).lower()
        for proibido in ("mysql", "mysqli", "pdo", "psql", "postgres", "sqlcmd", "db_host"):
            self.assertNotIn(proibido, unido)

    def test_agendador_status_reprova_acao_windows_adulterada(self) -> None:
        xml = (
            '<?xml version="1.0"?><Task><Triggers><CalendarTrigger>'
            '<StartBoundary>2026-08-19T02:15:00</StartBoundary><ScheduleByDay>'
            '<DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger></Triggers>'
            '<Actions><Exec><Command>cmd.exe</Command><Arguments>/c outro-job</Arguments>'
            '</Exec></Actions></Task>'
        )
        with (
            mock.patch.object(agendador, "_cfg", return_value={"horario_local": "02:15"}),
            mock.patch.object(agendador, "_windows", return_value=True),
            mock.patch.object(
                agendador, "_subprocess",
                return_value=subprocess.CompletedProcess([], 0, xml, ""),
            ),
        ):
            self.assertFalse(agendador._status_sistema())

    def test_agendador_windows_nao_confunde_acesso_negado_com_tarefa_ausente(self) -> None:
        respostas = [
            subprocess.CompletedProcess([], 1, "", "acesso negado"),
            subprocess.CompletedProcess([], 0, "tarefa existe", ""),
        ]
        with (
            mock.patch.object(agendador, "_windows", return_value=True),
            mock.patch.object(agendador, "_subprocess", side_effect=respostas),
        ):
            with self.assertRaisesRegex(agendador.AgendadorErro, "recusou a remoção"):
                agendador._remover()

    def test_agendador_posix_substitui_apenas_linha_gerenciada(self) -> None:
        cfg = {"horario_local": "02:15"}
        respostas = [
            subprocess.CompletedProcess([], 0, "0 1 * * * /outro/job\n", ""),
            subprocess.CompletedProcess([], 0, "", ""),
        ]
        with (
            mock.patch.object(agendador, "_cfg", return_value=cfg),
            mock.patch.object(agendador, "_windows", return_value=False),
            mock.patch.object(agendador, "_marcador_cron", return_value="# memoria-evolutiva:abc"),
            mock.patch.object(agendador, "_subprocess", side_effect=respostas) as rodar,
        ):
            agendador._registrar(Path("/projeto/.memoria/agendador/atualizar.sh"))

        conteudo = rodar.call_args_list[1].kwargs["entrada"]
        self.assertIn("0 1 * * * /outro/job", conteudo)
        self.assertIn("15 02 * * *", conteudo)
        self.assertIn("# memoria-evolutiva:abc", conteudo)
        self.assertNotIn("mysql", conteudo.lower())

    def test_scripts_do_agendador_nao_contem_acesso_ao_banco_de_negocio(self) -> None:
        with mock.patch.object(agendador, "_base", return_value=Path("C:/projeto")):
            textos = [
                agendador._script_windows()[1], agendador._script_posix()[1],
                agendador._runner()[1],
            ]
        self.assertIn("agendador", textos[2])
        self.assertIn("executar", textos[2])
        self.assertIn("--json", textos[2])
        for texto in textos:
            for proibido in ("mysql", "mysqli", "pdo", "psql", "postgres", "sqlcmd", "db_host"):
                self.assertNotIn(proibido, texto.lower())

    def test_provisao_inicia_daemon_somente_no_loopback_padrao(self) -> None:
        cfg = {
            "iniciar_hindsight_embed": True,
            "timeout_inicializacao_segundos": 10,
        }
        processo = subprocess.CompletedProcess([], 0, "", "")
        with (
            mock.patch.object(provisao, "_executavel", return_value="hindsight-embed"),
            mock.patch.object(provisao.subprocess, "run", return_value=processo) as rodar,
            mock.patch.object(provisao, "_porta_aberta", return_value=True),
            mock.patch.object(provisao, "raiz", return_value="C:/projeto"),
        ):
            comando = provisao._iniciar_hindsight("http://127.0.0.1:8888", cfg)

        self.assertEqual("hindsight-embed", comando)
        self.assertEqual(
            ["hindsight-embed", "daemon", "start"], rodar.call_args.args[0]
        )

        with self.assertRaises(provisao.ProvisaoErro):
            provisao._iniciar_hindsight("https://memoria.exemplo:8888", cfg)
        with self.assertRaises(provisao.ProvisaoErro):
            provisao._iniciar_hindsight("http://127.0.0.1:8888?token=privado", cfg)

    def test_provisao_nao_devolve_endpoint_que_possa_conter_segredo(self) -> None:
        projeto = {
            "memoria": {"ativo": True},
            "grafo": {"ativo": False},
        }
        with (
            mock.patch.object(provisao, "_cfg", return_value={"ativo": True}),
            mock.patch.object(provisao, "config", return_value=projeto),
            mock.patch.object(
                provisao.hindsight, "_endpoint",
                return_value="http://127.0.0.1:8888?token=privado",
            ),
            mock.patch.object(provisao, "_porta_aberta", return_value=True),
        ):
            saida = provisao.garantir()

        self.assertNotIn("endpoint", saida["hindsight"])
        self.assertNotIn("privado", repr(saida))


    # --- o motivo da falha nao pode morrer dentro de `_silencioso` ---

    # Ordem real de `documentar.executar`: `validar` e `catraca` imprimem o
    # diagnostico, o rodape vem DEPOIS e so entao o `rc` e decidido. Um fixture que
    # imprimisse o erro por ultimo esconderia justamente o caso que importa.
    SAIDA_REAL_DE_DOCUMENTAR = (
        "Estrutura da documentacao - issqn",
        "ERROS (1):",
        "  x docs/gerado/mapa-diretorios.md: desatualizado ou editado a mao.",
        "Falhou.",
        "Documentacao autonoma",
        "  ~ docs/ESTADO.md",
        "Revisao humana documental: nao obrigatoria.",
        "Fatos sem prova permanecem `indeterminado`; acoes externas mantem autorizacoes.",
    )

    @staticmethod
    def _ciclo_de_atualizacao(documentar_side, canary_ret=(0, {"ok": True})):
        with (
            mock.patch.object(ciclo, "_cfg", return_value={"auto_reparar_no_inicio": True}),
            mock.patch.object(ciclo.adaptadores, "_plataformas", return_value=("codex",)),
            mock.patch.object(
                ciclo.adaptadores, "_perfil_canary", return_value="engenharia-leitura"
            ),
            mock.patch.object(ciclo.provisao, "garantir", return_value={"ok": True}),
            mock.patch.object(ciclo, "_lock_mutacao", return_value=mock.MagicMock()),
            mock.patch.object(ciclo.adaptadores, "canary", return_value=canary_ret),
            mock.patch.object(ciclo.documentar, "executar", side_effect=documentar_side),
        ):
            return ciclo.executar("atualizar", "codex", "engenharia-leitura")

    def test_motivo_sai_do_diagnostico_e_nao_do_rodape(self) -> None:
        def falha(*_a, **_k):
            for linha in CicloAutonomoTest.SAIDA_REAL_DE_DOCUMENTAR:
                print(linha)
            return 1

        rc, saida = self._ciclo_de_atualizacao(falha)

        self.assertEqual(1, rc)
        self.assertFalse(saida["ok"])
        self.assertIn("a atualizacao documental autonoma falhou", _sem_acento(saida["erro"]))
        self.assertIn("mapa-diretorios.md", saida["erro"])
        # O rodape nao pode roubar o lugar do diagnostico.
        self.assertNotIn("Revisao humana documental", saida["erro"])
        self.assertNotIn("Fatos sem prova", saida["erro"])

    def test_erro_sem_nada_impresso_mantem_a_mensagem_limpa(self) -> None:
        rc, saida = self._ciclo_de_atualizacao(lambda *a, **k: 1)

        self.assertEqual(1, rc)
        self.assertEqual(
            "a atualizacao documental autonoma falhou", _sem_acento(saida["erro"])
        )

    def test_endpoint_com_token_nao_vaza_para_o_erro(self) -> None:
        # `provisao.garantir()` omite o endpoint de proposito; o motivo nao pode
        # reabrir esse buraco por outro caminho.
        def falha(*_a, **_k):
            print("ERRO Hindsight - indisponivel em "
                  "http://usuario:segredo@127.0.0.1:8888?token=privado: timeout")
            return 1

        _rc, saida = self._ciclo_de_atualizacao(falha)

        self.assertNotIn("privado", saida["erro"])
        self.assertNotIn("segredo", saida["erro"])
        self.assertNotIn("usuario", saida["erro"])
        self.assertIn("127.0.0.1:8888", saida["erro"])

    def test_motivo_tem_teto_de_tamanho(self) -> None:
        def falha(*_a, **_k):
            print("ERRO " + "z" * 5000)
            return 1

        _rc, saida = self._ciclo_de_atualizacao(falha)

        self.assertLess(len(saida["erro"]), 400)

    def test_motivo_sobrevive_quando_a_etapa_levanta(self) -> None:
        # `lib.morre()` escreve no stderr e levanta SystemExit(2); sem captura no
        # caminho de excecao o operador recebia so `2`.
        def morre(*_a, **_k):
            print("ERRO fatal: `acervos.canonico` precisa ficar dentro da raiz.",
                  file=sys.stderr)
            raise SystemExit(2)

        rc, saida = self._ciclo_de_atualizacao(morre)

        self.assertEqual(1, rc)
        self.assertIn("acervos.canonico", saida["erro"])

    def test_motivo_da_falha_do_canary_chega_ao_erro(self) -> None:
        def canary_ruidoso(*_a, **_k):
            print("ERRO frescor nao confirmado: docs/ESTADO.md")
            return 1, {"ok": False, "falhas": ["frescor"]}

        with (
            mock.patch.object(ciclo, "_cfg", return_value={"auto_reparar_no_inicio": True}),
            mock.patch.object(ciclo.adaptadores, "_plataformas", return_value=("codex",)),
            mock.patch.object(
                ciclo.adaptadores, "_perfil_canary", return_value="engenharia-leitura"
            ),
            mock.patch.object(ciclo.provisao, "garantir", return_value={"ok": True}),
            mock.patch.object(ciclo, "_lock_mutacao", return_value=mock.MagicMock()),
            mock.patch.object(ciclo.adaptadores, "canary", side_effect=canary_ruidoso),
            mock.patch.object(ciclo.documentar, "executar", return_value=0),
        ):
            rc, saida = ciclo.executar("atualizar", "codex", "engenharia-leitura")

        self.assertEqual(1, rc)
        self.assertIn("canary", _sem_acento(saida["erro"]))
        self.assertIn("docs/ESTADO.md", saida["erro"])

    def test_silencioso_nao_deixa_a_etapa_sujar_a_saida_json(self) -> None:
        fluxo = io.StringIO()
        with contextlib.redirect_stdout(fluxo):
            resultado, capturado = ciclo._silencioso(lambda: (print("ruido"), 7)[1])
        self.assertEqual(7, resultado)
        self.assertIn("ruido", capturado)
        self.assertEqual("", fluxo.getvalue())

    def test_janela_comeca_na_marca_e_carrega_o_detalhe(self) -> None:
        NL = chr(10)
        # Forma real de `skill.py`: cabecalho marcado seguido da lista que importa.
        cabecalho_e_lista = NL.join([
            "ERRO - faltam runbooks obrigatorios para gerar a skill:",
            "  - docs/runbooks/sessao.md",
            "  - docs/runbooks/indexacao.md",
        ])
        motivo = ciclo._com_motivo("abc", cabecalho_e_lista)
        self.assertIn("sessao.md", motivo)
        self.assertIn("indexacao.md", motivo)

        # Forma real de `documentar`: a janela para no veredito e nao alcanca o rodape.
        motivo = ciclo._com_motivo(
            "abc", NL.join(CicloAutonomoTest.SAIDA_REAL_DE_DOCUMENTAR)
        )
        self.assertIn("mapa-diretorios.md", motivo)
        self.assertNotIn("Revisao humana", motivo)

        # Sem marca alguma, cai para as ultimas linhas.
        self.assertEqual(
            "abc: b | c | d", ciclo._com_motivo("abc", NL.join(["a", "b", "c", "d"]))
        )
        self.assertEqual("abc", ciclo._com_motivo("abc", "   " + NL + NL + "  "))

    def test_janela_pode_arrastar_uma_linha_seguinte_e_isso_e_aceito(self) -> None:
        # Preco deliberado da janela: uma linha de erro solta arrasta o que vem
        # depois. Vale a pena porque e o mesmo mecanismo que preserva a lista de
        # detalhes do teste acima, e o rodape so entra quando nao ha erro suficiente
        # para encher a janela.
        NL = chr(10)
        motivo = ciclo._com_motivo(
            "abc", NL.join(["relatorio", "", "  x quebrou aqui", "rodape inofensivo"])
        )
        self.assertEqual("abc: x quebrou aqui | rodape inofensivo", motivo)

    def test_segredo_fora_de_url_tambem_e_redigido(self) -> None:
        redigido = ciclo._sem_credencial(
            "detail: bad token=abc123def, Bearer xyz789, api_key: k9"
        )
        for segredo in ("abc123def", "xyz789", "k9"):
            self.assertNotIn(segredo, redigido)

    def test_segredo_em_forma_json_tambem_e_redigido(self) -> None:
        # Shape provavel do corpo que `hindsight._pedir` embute no erro.
        aspas = chr(34)
        corpo = "{" + aspas + "token" + aspas + ":" + aspas + "abc123def" + aspas + "}"
        redigido = ciclo._sem_credencial(corpo)
        self.assertNotIn("abc123def", redigido)
        self.assertIn("[removido]", redigido)
        # A chave e o fechamento continuam legiveis: redigir nao pode virar ruido.
        self.assertIn("token", redigido)
        self.assertTrue(redigido.endswith("}"))

    def test_caminho_com_token_ou_secret_no_nome_nao_e_mutilado(self) -> None:
        # O risco de falso positivo da regra: nome de arquivo nao e credencial.
        for linha in (
            "x docs/politicas/token.md: desatualizado",
            "ERRO - nao existe docs/gerado/secret-map.md",
        ):
            self.assertEqual(linha, ciclo._sem_credencial(linha))

    def test_excecao_sem_mensagem_usa_o_texto_acentuado_do_agendador(self) -> None:
        # `agendador.py` emite a forma acentuada para a mesma condicao; divergir
        # faria a mesma falha aparecer de dois jeitos no journal.
        self.assertEqual(
            "configura\u00e7\u00e3o inv\u00e1lida", ciclo._mensagem_de_excecao(OSError())
        )

    def test_url_de_qualquer_esquema_perde_a_credencial(self) -> None:
        self.assertEqual(
            "postgres://10.0.0.5:5432",
            ciclo._sem_credencial("postgres://usuario:segredo@10.0.0.5:5432/banco"),
        )

    def test_codigo_de_saida_nu_vira_mensagem_legivel(self) -> None:
        self.assertEqual(
            "a etapa encerrou com SystemExit 2", ciclo._mensagem_de_excecao(SystemExit(2))
        )
        self.assertEqual("disco cheio", ciclo._mensagem_de_excecao(OSError("disco cheio")))

    def test_excecao_que_recusa_atributo_nao_mascara_a_falha(self) -> None:
        class Imutavel(Exception):
            def __setattr__(self, nome, valor):
                raise AttributeError("imutavel")

        def levanta(*_a, **_k):
            raise Imutavel("motivo original")

        with self.assertRaises(Imutavel) as capturado:
            ciclo._silencioso(levanta)
        self.assertIn("motivo original", str(capturado.exception))


class CarregamentoDeProvenienciaTest(unittest.TestCase):
    """O corpus e canonico: assercao que nao pode valer tem de ser recusada na carga.

    Um caso invalido que passa na carga nao vira erro — vira metrica verde. Estes
    testes cobrem os dois jeitos de a assercao ser vazia: a que nunca e conferida
    (caso negativo) e a que nunca poderia bater (vocabulario ausente).
    """

    def _corpus(self, extra: dict) -> dict:
        # Minimo que a carga aceita: positivo de engenharia e de automacao, negativo
        # de atendimento. O caso sob teste vem primeiro para que o erro dele seja o
        # que aparece, e nao uma invariante de conjunto mais adiante.
        comum = {
            "pergunta": "p", "resposta_esperada": "r",
            "produto": "x", "tenant": "y",
        }
        return {
            "schema": 1,
            "projeto": "proj",
            "casos": [
                dict(comum, id="sob-teste", **extra),
                dict(comum, id="eng", categoria="engenharia",
                     perfil="engenharia-leitura", fontes_esperadas=["docs/a.md"],
                     termos_esperados=["t"]),
                dict(comum, id="aut", categoria="automacao",
                     perfil="automacao-codigo", fontes_esperadas=["docs/b.md"],
                     termos_esperados=["t"]),
                dict(comum, id="ate", categoria="atendimento",
                     perfil="atendimento", espera_sem_fonte=True),
            ],
        }

    @contextlib.contextmanager
    def _carga(self, extra: dict, vocabulario: list[str]):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "casos.json"
            caminho.write_text(
                json.dumps(self._corpus(extra), ensure_ascii=False), encoding="utf-8"
            )
            with (
                mock.patch.object(avaliacao, "corpus_path", return_value=caminho),
                mock.patch.object(
                    avaliacao, "config",
                    return_value={"projeto": "proj",
                                  "vocabulario": {"status": vocabulario}},
                ),
            ):
                yield

    NEGATIVO = {
        "categoria": "atendimento", "perfil": "atendimento",
        "espera_sem_fonte": True,
    }
    POSITIVO = {
        "categoria": "engenharia", "perfil": "engenharia-leitura",
        "fontes_esperadas": ["docs/a.md"], "termos_esperados": ["t"],
    }
    VOCABULARIO = ["rascunho", "verificado", "superado"]

    def test_caso_negativo_nao_pode_declarar_status_esperado(self) -> None:
        # Caso negativo espera ZERO fontes, logo `status_das_fontes` vem vazio e
        # `status_ok` nem entra no `ok` dele. A assercao seria escrita, versionada e
        # revisada — e nunca conferida.
        with self._carga(dict(self.NEGATIVO, status_esperado=["rascunho"]),
                         self.VOCABULARIO):
            with self.assertRaises(avaliacao.AvaliacaoErro) as erro:
                avaliacao._carregar_corpus()
        self.assertIn("status_esperado", str(erro.exception))

    def test_caso_negativo_sem_o_campo_continua_valido(self) -> None:
        with self._carga(dict(self.NEGATIVO), self.VOCABULARIO):
            dados, _sha = avaliacao._carregar_corpus()
        self.assertEqual(4, len(dados["casos"]))

    def test_indeterminado_e_nomeavel_mesmo_fora_do_vocabulario(self) -> None:
        # `vocabulario.status` descreve o que um AUTOR pode escrever no frontmatter;
        # `indeterminado` e o que o extrator grava quando ele nao escreveu nada. Sem
        # esta uniao o corpus nao consegue afirmar o estado mais comum da base.
        self.assertNotIn(avaliacao.STATUS_SEM_FRONTMATTER, self.VOCABULARIO)
        with self._carga(dict(self.POSITIVO, status_esperado=["indeterminado"]),
                         self.VOCABULARIO):
            dados, _sha = avaliacao._carregar_corpus()
        self.assertEqual(["indeterminado"], dados["casos"][0]["status_esperado"])

    def test_status_esperado_duplicado_e_recusado(self) -> None:
        # O relatorio declara `$defs/textos` (`uniqueItems`), e o schema do corpus
        # tambem — mas nenhum dos dois e lido em execucao. Sem esta recusa a carga
        # aceitava a duplicata e `memoria avaliar` gravava um relatorio que viola o
        # proprio contrato que publica. Toda lista irma do corpus ja passa por
        # `_lista_texto`; esta era a unica excecao.
        for invalido in (["rascunho", "rascunho"], ["rascunho", "   "], ["rascunho", 3]):
            with self.subTest(invalido=invalido):
                with self._carga(dict(self.POSITIVO, status_esperado=invalido),
                                 self.VOCABULARIO):
                    with self.assertRaises(avaliacao.AvaliacaoErro):
                        avaliacao._carregar_corpus()

    def test_status_fora_do_vocabulario_continua_recusado(self) -> None:
        with self._carga(dict(self.POSITIVO, status_esperado=["obsoleto"]),
                         self.VOCABULARIO):
            with self.assertRaises(avaliacao.AvaliacaoErro):
                avaliacao._carregar_corpus()

    def test_status_esperado_null_e_recusado_como_o_schema_recusa(self) -> None:
        # `caso.get(...)` nao separa ausente de `null`, entao `"status_esperado":
        # null` passava calado aqui e era recusado pelo schema publicado. Contrato
        # que aceita num lugar e recusa no outro e pior que qualquer um dos dois.
        with self._carga(dict(self.POSITIVO, status_esperado=None),
                         self.VOCABULARIO):
            with self.assertRaises(avaliacao.AvaliacaoErro):
                avaliacao._carregar_corpus()

    def test_cobertura_esperada_no_negativo_sem_codigo_e_recusada(self) -> None:
        # Espelho da regra do `status_esperado`, e mais perigosa: num perfil sem
        # codigo o negativo perfeito nao tem item nenhum e `_cobertura` devolve
        # `ausente` por construcao. Pedir outra coisa trava o portao em vermelho
        # para sempre — `min_negativos_ok` e 1.0 — sem erro que explique por que.
        self.assertFalse(contexto.PERFIS["atendimento"]["codigo"])
        with self._carga(dict(self.NEGATIVO, cobertura_esperada="parcial"),
                         self.VOCABULARIO):
            with self.assertRaises(avaliacao.AvaliacaoErro) as erro:
                avaliacao._carregar_corpus()
        self.assertIn("cobertura_esperada", str(erro.exception))

    def test_cobertura_esperada_no_negativo_com_codigo_continua_valida(self) -> None:
        # A regra e sobre o perfil, e nao sobre o caso ser negativo: onde o perfil
        # le codigo, um negativo pode ter cobertura diferente de `ausente` e a
        # assercao volta a ter conteudo. Recusar os dois seria simples e errado.
        self.assertTrue(contexto.PERFIS["engenharia-leitura"]["codigo"])
        negativo_com_codigo = {
            "categoria": "engenharia", "perfil": "engenharia-leitura",
            "espera_sem_fonte": True, "cobertura_esperada": "ausente",
        }
        with self._carga(negativo_com_codigo, self.VOCABULARIO):
            dados, _sha = avaliacao._carregar_corpus()
        self.assertEqual("ausente", dados["casos"][0]["cobertura_esperada"])

    def test_vocabulario_com_o_nome_do_sentinela_nao_muda_nada(self) -> None:
        # HIGH-1 da revisao: enquanto a violacao de contrato fosse um VALOR de
        # status, ela dividia espaco com o `vocabulario`, que cada projeto edita.
        # Bastava adotar esse nome para a violacao virar status valido — e para um
        # documento valido virar violacao. O teste anterior aqui passava
        # `indeterminado` no lugar do sentinela e por isso nao media isso.
        for nome in ("sem-status", "indeterminado", "qualquer-coisa"):
            with self.subTest(nome=nome):
                with self._carga(dict(self.POSITIVO, status_esperado=[nome]),
                                 self.VOCABULARIO + [nome]):
                    dados, _sha = avaliacao._carregar_corpus()
                self.assertEqual([nome], dados["casos"][0]["status_esperado"])

    def test_vocabulario_vazio_recusa_em_vez_de_aceitar_tudo(self) -> None:
        # A guarda era `vocabulario and not set(...) <= vocabulario`: projeto sem
        # vocabulario configurado passava a aceitar QUALQUER status. Falha aberta
        # exatamente onde o resto do modulo falha fechada.
        with self._carga(dict(self.POSITIVO, status_esperado=["rascunho"]), []):
            with self.assertRaises(avaliacao.AvaliacaoErro):
                avaliacao._carregar_corpus()


class ProvenienciaNoCorpusTest(unittest.TestCase):
    """Um caso podia exigir que a fonte viesse, nunca que ela fosse proposta.

    Testar proveniencia por `termos_esperados` amarra o teste ao ranqueamento que
    ele deveria avaliar: se o trecho de cabecalho nao for entregue, o caso reprova
    mesmo com o documento certo no topo. Estes campos aferem o `status` e a
    `cobertura` que o envelope ja devolve.
    """

    ENVELOPE = {
        "cobertura": "parcial",
        "fontes": [
            {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
             "status": "rascunho"},
        ],
    }
    BASE = {
        "id": "x", "categoria": "engenharia", "perfil": "engenharia-leitura",
        "pergunta": "p", "resposta_esperada": "r",
        "fontes_esperadas": ["docs/a.md"], "fontes_proibidas": [],
        "termos_esperados": ["adquirente"], "espera_sem_fonte": False,
    }

    def _executar(self, **extra):
        with mock.patch.object(
            avaliacao.contexto, "construir", return_value=self.ENVELOPE
        ):
            return avaliacao._executar_caso(dict(self.BASE, **extra))

    def test_caso_sem_os_campos_novos_nao_muda(self) -> None:
        # Corpus que nao declara proveniencia precisa continuar identico: a baseline
        # guarda o conjunto de metricas, e mudar a forma dela forcaria rebaseline
        # deliberado em todo projeto instalado.
        r = self._executar()
        self.assertTrue(r["ok"])
        self.assertEqual([], r["status_esperado"])
        self.assertIsNone(r["cobertura_esperada"])

    def test_status_esperado_confere_com_o_envelope(self) -> None:
        self.assertTrue(self._executar(status_esperado=["rascunho"])["ok"])
        self.assertEqual(["rascunho"], self._executar()["status_das_fontes"])

    def test_status_divergente_reprova_o_caso(self) -> None:
        # O ponto do campo: afirmar que um FDD bloqueado e comportamento reprova.
        r = self._executar(status_esperado=["verificado"])
        self.assertFalse(r["ok"])

    def test_uma_fonte_fora_do_status_ja_reprova(self) -> None:
        # Com uma fonte so, `all` e `any` sao indistinguiveis e o teste nao mede nada:
        # foi uma mutacao que revelou isso. Aqui a pergunta traz um FDD em rascunho e
        # uma politica verificada; exigir que TUDO seja rascunho tem de reprovar,
        # senao o caso afirmaria proveniencia que metade das fontes nao tem.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": "rascunho"},
                {"source_uri": "docs/b.md#s1", "trecho": "o adquirente na politica",
                 "status": "verificado"},
            ],
        }
        caso = dict(
            self.BASE,
            fontes_esperadas=["docs/a.md", "docs/b.md"],
            status_esperado=["rascunho"],
        )
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(caso)

        self.assertEqual(["rascunho", "verificado"], r["status_das_fontes"])
        self.assertFalse(r["ok"])

    def test_cobertura_esperada_confere_com_o_envelope(self) -> None:
        self.assertTrue(self._executar(cobertura_esperada="parcial")["ok"])
        self.assertFalse(self._executar(cobertura_esperada="confirmada")["ok"])

    def test_status_ausente_e_status_indeterminado_nao_se_confundem(self) -> None:
        # Sao duas coisas: `indeterminado` e o que `fragmentos` grava quando o
        # DOCUMENTO nao declara status — observacao legitima, que um caso pode
        # afirmar. Fonte que chega SEM `status` viola o contrato do envelope, que
        # o exige. Cunhar `indeterminado` para as duas fazia a violacao passar por
        # observacao e, pior, casar com um `status_esperado` que a nomeasse.
        def envelope_com(status):
            return {
                "cobertura": "confirmada",
                "fontes": [
                    {"source_uri": "docs/a.md#s1", "trecho": "o adquirente",
                     "status": status},
                ],
            }

        with mock.patch.object(
            avaliacao.contexto, "construir", return_value=envelope_com("indeterminado")
        ):
            declarado = avaliacao._executar_caso(
                dict(self.BASE, status_esperado=["indeterminado"])
            )
        self.assertEqual(["indeterminado"], declarado["status_das_fontes"])
        self.assertTrue(declarado["ok"])

        with mock.patch.object(
            avaliacao.contexto, "construir", return_value=envelope_com(None)
        ):
            ausente = avaliacao._executar_caso(
                dict(self.BASE, status_esperado=["indeterminado"])
            )
        # A violacao nao aparece como status: some do conjunto e acende um campo
        # proprio. Assim nenhum valor de `vocabulario` consegue imita-la.
        self.assertEqual([], ausente["status_das_fontes"])
        self.assertEqual(["docs/a.md"], ausente["fontes_sem_status"])
        self.assertFalse(ausente["ok"])
        self.assertEqual([], declarado["fontes_sem_status"])

    def test_fonte_inesperada_no_envelope_nao_contamina_o_status(self) -> None:
        # `status_esperado` afirma sobre as fontes que o caso ESPERA. O envelope
        # costuma trazer mais que isso, e uma quarta fonte de ranqueamento nao pode
        # reprovar uma assercao de proveniencia — vazamento e o que `fontes_proibidas`
        # mede. Ate aqui toda fonte da fixture estava em `fontes_esperadas`, entao
        # filtrar e nao filtrar davam o mesmo conjunto e o filtro nao era testado:
        # foi a mutacao que removeu o filtro, e passou, que mostrou isso.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": "rascunho"},
                {"source_uri": "docs/z.md#s1", "trecho": "o adquirente noutro lugar",
                 "status": "verificado"},
            ],
        }
        caso = dict(
            self.BASE,
            fontes_esperadas=["docs/a.md"],
            status_esperado=["rascunho"],
        )
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(caso)

        self.assertEqual(["rascunho"], r["status_das_fontes"])
        self.assertTrue(r["ok"])

    def test_termo_so_da_fonte_inesperada_nao_conta_como_encontrado(self) -> None:
        # Irmao do teste acima, para o outro filtro por `esperadas`: o texto em que
        # `termos_esperados` e procurado tambem so olha as fontes esperadas. Sem
        # isso, um termo que aparece numa quarta fonte qualquer daria o caso por
        # respondido pelo documento errado. Nenhuma fixture distinguia os dois
        # ramos — descoberto quando uma mutacao apagou este filtro e passou.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": "rascunho"},
                {"source_uri": "docs/z.md#s1", "trecho": "a retencao noutro lugar",
                 "status": "rascunho"},
            ],
        }
        caso = dict(
            self.BASE,
            fontes_esperadas=["docs/a.md"],
            termos_esperados=["adquirente", "retencao"],
        )
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(caso)

        self.assertEqual(["adquirente"], r["termos_encontrados"])
        self.assertFalse(r["ok"])

    def test_uma_fonte_sem_status_reprova_mesmo_com_as_outras_certas(self) -> None:
        # Onde `fontes_sem_status` de fato DECIDE. Com uma fonte so, tirar o branco
        # esvazia `status_das_fontes` e a guarda de conjunto vazio ja reprova o
        # caso: a fixture nao conseguia distinguir quem fez o trabalho, e a mutacao
        # que neutralizava `fontes_sem_status` passava. Com duas fontes esperadas,
        # uma valida e uma violando o contrato, `all(...)` passa e so este termo
        # segura — que e o ponto de separar violacao de observacao.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": "rascunho"},
                {"source_uri": "docs/b.md#s1", "trecho": "o adquirente tambem aqui",
                 "status": None},
            ],
        }
        caso = dict(
            self.BASE,
            fontes_esperadas=["docs/a.md", "docs/b.md"],
            status_esperado=["rascunho"],
        )
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(caso)

        self.assertEqual(["rascunho"], r["status_das_fontes"])
        self.assertEqual(["docs/b.md"], r["fontes_sem_status"])
        self.assertFalse(r["ok"])

    def test_status_so_de_espacos_e_violacao_e_nao_um_valor(self) -> None:
        # `.strip()` decide de que lado cai `status: "   "`. Sem ele o branco vira
        # um VALOR em `status_das_fontes` e o relatorio quebra o `minLength: 1` que
        # ele mesmo declara. Apagar o `.strip()` passava na suite inteira.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": "rascunho"},
                {"source_uri": "docs/b.md#s1", "trecho": "o adquirente tambem aqui",
                 "status": "   "},
            ],
        }
        caso = dict(
            self.BASE,
            fontes_esperadas=["docs/a.md", "docs/b.md"],
            status_esperado=["rascunho"],
        )
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(caso)

        self.assertEqual(["rascunho"], r["status_das_fontes"])
        self.assertEqual(["docs/b.md"], r["fontes_sem_status"])
        self.assertFalse(r["ok"])

    def test_violacao_reprova_mesmo_sem_o_caso_afirmar_proveniencia(self) -> None:
        # Fonte sem `status` viola o contrato que `contexto-v2` publica. Medir a
        # violacao, grava-la no relatorio e so agir se o caso por acaso afirmar
        # proveniencia era o pior dos estados: um indice corrompido ficava verde.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": None},
            ],
        }
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(dict(self.BASE))

        self.assertEqual([], r["status_esperado"])
        self.assertEqual(["docs/a.md"], r["fontes_sem_status"])
        self.assertFalse(r["ok"])

    def test_os_dois_produtores_de_doc_status_usam_a_mesma_constante(self) -> None:
        # O que sobra do teste textual, agora sem fingir que cobre o caminho:
        # `fragmentos` e `hindsight` gravam a MESMA chave e `avaliacao` compara os
        # dois. Como literais soltos, um derivou — `hindsight` gravava "" — e todo
        # documento sem status viraria violacao de contrato no dia em que aquele
        # caminho servisse o envelope. Aqui a afirmacao e sobre o MODULO, nao sobre
        # o texto: se alguem reescrever a expressao, isto continua valendo.
        self.assertEqual(lib.STATUS_INDETERMINADO, avaliacao.STATUS_SEM_FRONTMATTER)
        for modulo in (fragmentos, hindsight):
            self.assertEqual(lib.STATUS_INDETERMINADO, modulo.STATUS_INDETERMINADO)
            self.assertEqual(lib.TIPO_INDETERMINADO, modulo.TIPO_INDETERMINADO)

    def test_violacao_em_fonte_nao_esperada_tambem_reprova(self) -> None:
        # A checagem comecou filtrada por `esperadas`, herdando o filtro do campo
        # vizinho. Mas ela nao afirma sobre o caso: confere o contrato que
        # `contexto-v2` publica. Filtrada, um indice corrompido ficava invisivel a
        # menos que algum caso do corpus por acaso apontasse para o documento
        # defeituoso — a garantia dependia da composicao do corpus. Aqui a fonte
        # defeituosa NAO e esperada, e tudo o mais no caso esta certo.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": "rascunho"},
                {"source_uri": "docs/z.md#s1", "trecho": "outra coisa qualquer",
                 "status": None},
            ],
        }
        caso = dict(self.BASE, fontes_esperadas=["docs/a.md"])
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(caso)

        self.assertEqual(["docs/a.md"], r["fontes_citadas"])
        self.assertEqual(["rascunho"], r["status_das_fontes"])
        self.assertEqual(["docs/z.md"], r["fontes_sem_status"])
        self.assertFalse(r["ok"])

    def test_documento_com_dois_fragmentos_ruins_aparece_uma_vez(self) -> None:
        # `_fonte_base` corta a ancora, entao dois fragmentos ruins do MESMO
        # documento colapsam num item so — mas isso e o `sorted({...})` fazendo o
        # trabalho, e nada segurava ele: trocar por `list([...])` passava na suite
        # inteira. O contrato de saida tipa o campo como `$defs/textos`, que exige
        # `uniqueItems`, entao a duplicata gravaria um relatorio que viola o proprio
        # contrato — o mesmo defeito que ja apareceu em `status_esperado`.
        # A lista e conferida inteira, e nao por pertinencia: fixa ordem e unicidade.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": "rascunho"},
                {"source_uri": "docs/z.md#s1", "trecho": "primeiro trecho ruim",
                 "status": None},
                {"source_uri": "docs/z.md#s2", "trecho": "segundo trecho ruim",
                 "status": None},
            ],
        }
        caso = dict(self.BASE, fontes_esperadas=["docs/a.md"])
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(caso)

        self.assertEqual(["docs/z.md"], r["fontes_sem_status"])
        self.assertFalse(r["ok"])

    def test_documentos_ruins_saem_em_ordem_estavel(self) -> None:
        # A ordem entra na `assinatura` do relatorio, e a ordem de iteracao de um
        # `set` de strings varia ENTRE PROCESSOS (hash randomizado). Sem o `sorted`
        # a mesma entrada produziria assinaturas diferentes em execucoes iguais.
        # As fontes chegam fora de ordem alfabetica de proposito.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": "rascunho"},
                {"source_uri": "docs/z.md#s1", "trecho": "ruim", "status": None},
                {"source_uri": "docs/m.md#s1", "trecho": "ruim", "status": None},
                {"source_uri": "docs/b.md#s1", "trecho": "ruim", "status": None},
                {"source_uri": "docs/t.md#s1", "trecho": "ruim", "status": None},
                {"source_uri": "docs/e.md#s1", "trecho": "ruim", "status": None},
            ],
        }
        caso = dict(self.BASE, fontes_esperadas=["docs/a.md"])
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(caso)

        # Cinco documentos, e nao dois: sem `sorted` a ordem vem da iteracao de um
        # `set`, que PODE calhar de sair ordenada. Com 5 isso e 1 em 120 — medido,
        # nao suposto. Ordenacao nao da para detectar de forma determinista.
        self.assertEqual(
            ["docs/b.md", "docs/e.md", "docs/m.md", "docs/t.md", "docs/z.md"],
            r["fontes_sem_status"],
        )

    def test_violacao_reprova_tambem_no_caso_negativo(self) -> None:
        # Sem isto os dois lados do portao se contradizem: um caso pode passar
        # (`ok: True`) e ainda assim aparecer na linha de violacao — portao vermelho
        # nomeando um caso aprovado. A combinacao exige um envelope duplamente
        # malformado (item sem `source_uri` E sem `status`), mas e alcancavel, e o
        # ramo negativo era o unico lugar onde a regra ainda nao valia.
        envelope = {
            "cobertura": "ausente",
            "fontes": [{"source_uri": "", "trecho": "orfao", "status": None}],
        }
        caso = {
            "id": "n", "categoria": "atendimento", "perfil": "atendimento",
            "pergunta": "p", "resposta_esperada": "r",
            "fontes_esperadas": [], "fontes_proibidas": [],
            "termos_esperados": [], "espera_sem_fonte": True,
        }
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(caso)

        # Sem `source_uri` a fonte nao entra em `fontes_retornadas`, entao o caso
        # negativo parecia perfeito. A violacao e a unica coisa que o reprova.
        self.assertEqual([], r["fontes_retornadas"])
        self.assertEqual(["(fonte sem caminho em `source_uri`)"], r["fontes_sem_status"])
        self.assertFalse(r["ok"])

    def test_violacao_e_lista_de_documentos_no_codigo_e_no_contrato(self) -> None:
        # O campo nasceu booleano e virou lista para o portao poder nomear o
        # documento. Codigo e contrato tem de mudar juntos: com o schema ainda
        # tipando booleano, `memoria avaliar` gravaria um relatorio que viola o
        # proprio contrato — foi exatamente assim que o `status_esperado` escapou.
        caminho = (
            REPOSITORIO
            / "memoria_evolutiva/schemas/relatorio-avaliacao-rag-v1.schema.json"
        )
        esquema = json.loads(caminho.read_text(encoding="utf-8"))
        declarado = esquema["$defs"]["caso_resultado"]["properties"]["fontes_sem_status"]
        # Mesmo `$defs` das demais listas de texto: unico, nao vazio por item.
        self.assertEqual({"$ref": "#/$defs/textos"}, declarado)
        self.assertEqual("array", esquema["$defs"]["textos"]["type"])

        produzido = self._executar()["fontes_sem_status"]
        self.assertIsInstance(produzido, list)
        self.assertEqual([], produzido)

    def test_gate_separa_defeito_de_indice_de_regressao_de_recuperacao(self) -> None:
        # O operador via `casos reprovados: eng-x` e mais nada. Corrigir o indice e
        # reajustar o ranqueamento sao acoes opostas, e a mensagem nao apontava para
        # nenhuma. O caso vai com `ok: True` DE PROPOSITO: com `ok: False` a linha
        # "casos reprovados" tambem dispararia e o teste nao saberia qual das duas
        # fez o trabalho.
        relatorio = {
            "metricas": {"global": dict.fromkeys(avaliacao.METRICAS_MAIORES, 1.0)},
            "casos": [
                {"id": "eng-x", "ok": True, "fontes_sem_status": ["docs/ruim.md"]},
                {"id": "eng-z", "ok": True, "fontes_sem_status": ["docs/ruim.md"]},
                {"id": "eng-y", "ok": True, "fontes_sem_status": []},
            ],
        }
        relatorio["metricas"]["global"]["sem_fonte"] = 0.0
        limites = dict.fromkeys(avaliacao.METRICAS_MAIORES, 0.0)
        limites["sem_fonte"] = 1.0
        with (
            mock.patch.object(avaliacao, "_limites_absolutos", return_value=limites),
            mock.patch.object(avaliacao, "_cfg", return_value={}),
        ):
            resultado = avaliacao._aplicar_gate(relatorio, None)

        erros = resultado["gate"]["erros"]
        texto = " | ".join(erros)
        self.assertFalse(resultado["gate"]["aprovado"])
        # O que o operador precisa consertar e o DOCUMENTO. Dois casos compartilham
        # a mesma fonte ruim de proposito: com ids de caso ele teria de cruzar
        # `fontes_retornadas` na mao, e com casos compartilhando fontes isso fica
        # ambiguo. O documento aparece uma vez so.
        self.assertIn("docs/ruim.md", texto)
        self.assertIn("índice desatualizado", texto)
        self.assertEqual(1, texto.count("docs/ruim.md"), "documento repetido")
        self.assertNotIn("eng-x", texto)
        self.assertNotIn("eng-y", texto)
        # Isolamento: se "casos reprovados" tivesse disparado junto, o teste nao
        # saberia qual das duas mensagens fez o trabalho.
        self.assertNotIn("casos reprovados", texto)

    def test_status_esperado_e_um_cardapio_e_nao_uma_igualdade(self) -> None:
        # A razao de o campo ser LISTA e aceitar qualquer um dos valores, nao exigir
        # que todos aparecam. Toda fixture ate aqui usava um unico valor igual ao
        # observado, e nessas `all(... in ...)` e `==` sao indistinguiveis: uma
        # mutacao trocando um pelo outro passava na suite inteira.
        envelope = {
            "cobertura": "confirmada",
            "fontes": [
                {"source_uri": "docs/a.md#s1", "trecho": "o adquirente obrigatorio",
                 "status": "rascunho"},
            ],
        }
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            r = avaliacao._executar_caso(
                dict(self.BASE, status_esperado=["rascunho", "verificado"])
            )
        self.assertEqual(["rascunho"], r["status_das_fontes"])
        self.assertTrue(r["ok"])

    def test_cobertura_esperada_tambem_vale_no_caso_negativo(self) -> None:
        # `cobertura_ok` entra no `ok` do ramo negativo tambem, e nao havia teste
        # nenhum disso: apagar o termo passava na suite inteira. Perfil que le
        # codigo, que e onde a assercao tem conteudo (ver a recusa na carga).
        base = {
            "id": "n", "categoria": "engenharia", "perfil": "engenharia-leitura",
            "pergunta": "p", "resposta_esperada": "r",
            "fontes_esperadas": [], "fontes_proibidas": [],
            "termos_esperados": [], "espera_sem_fonte": True,
        }
        envelope = {"cobertura": "parcial", "fontes": []}
        with mock.patch.object(avaliacao.contexto, "construir", return_value=envelope):
            certo = avaliacao._executar_caso(dict(base, cobertura_esperada="parcial"))
            errado = avaliacao._executar_caso(dict(base, cobertura_esperada="ausente"))
        self.assertTrue(certo["ok"])
        self.assertFalse(errado["ok"])

    # Sementes fixas: escolhidas medindo, e nao chutadas. Com semente aleatoria a
    # deteccao de ordem vira amostragem; fixando o par ela passa a ser determinista.
    SEMENTES_DE_HASH = ("1", "2")

    def _serializado_com_semente(self, semente: str) -> str:
        programa = (
            "import sys\n"
            "from unittest import mock\n"
            "from memoria_evolutiva import avaliacao\n"
            "envelope = {'cobertura': 'confirmada', 'fontes': [\n"
            "    {'source_uri': 'docs/a.md#s1', 'trecho': 'o adquirente obrigatorio',\n"
            "     'status': 'rascunho'},\n"
            "    {'source_uri': 'docs/z.md#s1', 'trecho': 'ruim', 'status': None},\n"
            "    {'source_uri': 'docs/m.md#s1', 'trecho': 'ruim', 'status': None},\n"
            "    {'source_uri': 'docs/b.md#s1', 'trecho': 'ruim', 'status': None},\n"
            "    {'source_uri': 'docs/t.md#s1', 'trecho': 'ruim', 'status': None},\n"
            "    {'source_uri': 'docs/e.md#s1', 'trecho': 'ruim', 'status': None},\n"
            "]}\n"
            "caso = {'id': 'x', 'categoria': 'engenharia',\n"
            "        'perfil': 'engenharia-leitura', 'pergunta': 'p',\n"
            "        'resposta_esperada': 'r', 'fontes_esperadas': ['docs/a.md'],\n"
            "        'fontes_proibidas': [], 'termos_esperados': ['adquirente'],\n"
            "        'espera_sem_fonte': False}\n"
            "with mock.patch.object(avaliacao.contexto, 'construir',\n"
            "                       return_value=envelope):\n"
            "    r = avaliacao._executar_caso(caso)\n"
            "sys.stdout.write(avaliacao._serializar(r))\n"
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPOSITORIO) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUTF8"] = "1"
        env["PYTHONHASHSEED"] = semente
        r = subprocess.run(
            [sys.executable, "-c", programa], cwd=REPOSITORIO, env=env,
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        return r.stdout

    def test_relatorio_serializa_identico_entre_processos(self) -> None:
        """Ordem de lista entra nos BYTES que `verificar()` compara.

        `verificar` (`avaliacao.py`) confronta o relatorio gravado com um recomputado
        byte a byte, e `_serializar` ordena chaves mas PRESERVA a ordem das listas.
        Um campo derivado de `set` sem `sorted` faria `memoria verificar` acusar
        "relatório RAG ausente ou defasado" sobre um relatorio correto — de forma
        intermitente, com cara de CI instavel, nos 12 projetos.

        Este teste nao substitui o de `fontes_sem_status`, que localiza a falha num
        campo. Ele vale para QUALQUER campo derivado de `set` que alguem venha a
        acrescentar e esqueca de ordenar — inclusive os que ninguem lembrou de
        testar, que foi como quase todos os defeitos desta mudanca apareceram.
        """
        primeiro, segundo = (
            self._serializado_com_semente(s) for s in self.SEMENTES_DE_HASH
        )
        self.assertEqual(primeiro, segundo)

    def test_estados_de_cobertura_tem_fonte_unica(self) -> None:
        # Comparar com um literal so provava que o literal do teste e o do codigo.
        # Os dois schemas publicam o mesmo conjunto para consumidores diferentes —
        # o envelope que sai e o corpus que entra —, e e a divergencia ENTRE eles
        # que quebra um projeto instalado.
        def enum(arquivo, *caminho):
            no = json.loads(
                (REPOSITORIO / "memoria_evolutiva/schemas" / arquivo).read_text(
                    encoding="utf-8"
                )
            )
            for chave in caminho:
                no = no[chave]
            return no["enum"]

        envelope = enum("contexto-v2.schema.json", "properties", "cobertura")
        corpus = enum(
            "corpus-avaliacao-rag-v1.schema.json",
            "$defs", "caso", "properties", "cobertura_esperada",
        )
        # Conjunto, e nao lista: em JSON Schema a ordem de um `enum` nao carrega
        # significado, e um teste que quebra por reordenacao cosmetica ensina a
        # equipe a ignora-lo justamente quando ele estiver certo.
        self.assertEqual(set(contexto.COBERTURAS), set(envelope))
        self.assertEqual(set(contexto.COBERTURAS), set(corpus))
        self.assertEqual(len(contexto.COBERTURAS), len(envelope), "enum com repetido")
        self.assertEqual(len(contexto.COBERTURAS), len(corpus), "enum com repetido")

    def test_contrato_do_corpus_proibe_as_assercoes_inertes_do_negativo(self) -> None:
        # A recusa em `_carregar_corpus` so acontece quando alguem roda
        # `memoria avaliar`. O schema e o que valida no editor e na CI dos 12
        # projetos, e ele ja expressa a regra irma (`fontes_esperadas` e
        # `termos_esperados` zerados) — omitir estas dizia, no contrato publicado,
        # que o caso e valido. Sao DUAS regras com condicoes diferentes: uma vale
        # para todo negativo, a outra so onde o perfil nao le codigo.
        caminho = (
            REPOSITORIO / "memoria_evolutiva/schemas/corpus-avaliacao-rag-v1.schema.json"
        )
        esquema = json.loads(caminho.read_text(encoding="utf-8"))
        sem_codigo = sorted(
            nome for nome, perfil in contexto.PERFIS.items() if not perfil["codigo"]
        )

        def ramo(tem_perfil: bool) -> dict:
            achados = [
                r for r in esquema["$defs"]["caso"]["allOf"]
                if r.get("if", {}).get("properties", {}).get(
                    "espera_sem_fonte", {}).get("const") is True
                and ("perfil" in r["if"]["properties"]) is tem_perfil
            ]
            self.assertEqual(1, len(achados))
            return achados[0]

        # Todo negativo: `status_esperado` nunca e conferido.
        self.assertIs(
            False, ramo(False)["then"]["properties"]["status_esperado"]
        )
        # Negativo em perfil sem codigo: `cobertura_esperada` seria tautologia
        # (`ausente`) ou vermelho permanente. A lista de perfis vem de `PERFIS`,
        # para o schema nao ficar mentindo se a tabela mudar.
        restrito = ramo(True)
        self.assertEqual(sem_codigo, sorted(restrito["if"]["properties"]["perfil"]["enum"]))
        self.assertIs(
            False, restrito["then"]["properties"]["cobertura_esperada"]
        )

    def test_contrato_do_relatorio_declara_os_campos(self) -> None:
        # O relatorio tambem e `additionalProperties: false`. Eu conferi o schema de
        # ENTRADA e esqueci o de SAIDA: o corpus validava e o relatorio produzido a
        # partir dele era recusado. Nenhum e obrigatorio — relatorio antigo, gravado
        # antes destes campos, continua valido.
        caminho = (
            REPOSITORIO
            / "memoria_evolutiva/schemas/relatorio-avaliacao-rag-v1.schema.json"
        )
        esquema = json.loads(caminho.read_text(encoding="utf-8"))
        resultado = esquema["$defs"]["caso_resultado"]
        self.assertFalse(resultado["additionalProperties"])
        for chave in ("status_esperado", "status_das_fontes",
                      "cobertura_esperada", "cobertura_envelope",
                      "fontes_sem_status"):
            self.assertIn(chave, resultado["properties"])
            self.assertNotIn(chave, resultado["required"])

    def test_relatorio_produzido_cabe_no_contrato_publicado(self) -> None:
        # O teste acima le o schema; este confere o que o codigo REALMENTE emite.
        # Um campo novo no dicionario de resultado sem entrada no schema so
        # aparecia quando um projeto rodasse a avaliacao.
        caminho = (
            REPOSITORIO
            / "memoria_evolutiva/schemas/relatorio-avaliacao-rag-v1.schema.json"
        )
        esquema = json.loads(caminho.read_text(encoding="utf-8"))
        declaradas = set(esquema["$defs"]["caso_resultado"]["properties"])
        produzidas = set(self._executar(status_esperado=["rascunho"]))
        self.assertEqual(set(), produzidas - declaradas)

    def test_contrato_publicado_declara_os_campos(self) -> None:
        # `additionalProperties: false` no caso: campo que o codigo aceita e o
        # schema nao declara e corpus que valida em um lugar e falha no outro.
        caminho = (
            REPOSITORIO / "memoria_evolutiva/schemas/corpus-avaliacao-rag-v1.schema.json"
        )
        esquema = json.loads(caminho.read_text(encoding="utf-8"))
        caso = esquema["$defs"]["caso"]
        self.assertFalse(caso["additionalProperties"])
        self.assertIn("status_esperado", caso["properties"])
        self.assertIn("cobertura_esperada", caso["properties"])
        self.assertNotIn("status_esperado", caso["required"])
        self.assertNotIn("cobertura_esperada", caso["required"])


class CoberturaReflitaAPerguntaTest(unittest.TestCase):
    """O campo dizia so "devolvi alguma linha?", com o nome de outra coisa."""

    ITENS = [{
        "source_uri": "docs/portal-nacional/FDD_ADQUIRENTE.md#7-regras",
        "doc_id": "FDD-ADQUIRENTE",
        "trecho": "o adquirente obrigatorio no cindop do ibs-cbs",
    }]

    def _estado(self, pergunta: str) -> str:
        return contexto._cobertura(pergunta, self.ITENS)[0]

    def test_sem_fonte_alguma_continua_ausente(self) -> None:
        # Contrato antigo preservado: e o unico estado que ja era honesto, e
        # `CONTEXTO.md` acopla `ausente` a lista vazia.
        self.assertEqual(("ausente", 0, 0), contexto._cobertura("qualquer coisa", []))

    def test_todos_os_termos_presentes_confirma(self) -> None:
        self.assertEqual(
            ("confirmada", 2, 2),
            contexto._cobertura("adquirente obrigatorio", self.ITENS),
        )

    def test_pergunta_alheia_ao_corpus_nao_confirma(self) -> None:
        # Era `confirmada`, igual a pergunta certa, porque uma linha voltou.
        for alheia in ("qual a capital da Mongolia", "zzzqwerty"):
            self.assertEqual("parcial", self._estado(alheia), alheia)

    def test_um_termo_faltando_ja_e_parcial(self) -> None:
        self.assertEqual(
            ("parcial", 1, 2),
            contexto._cobertura("adquirente e revogacao", self.ITENS),
        )

    def test_zero_coberto_se_distingue_de_parcial_de_verdade(self) -> None:
        # Sem a contagem, "nenhum termo bate" lia identico a "tres de quatro batem" —
        # e nenhum termo batendo e exatamente a patologia que motivou a mudanca.
        _e, cobertos_nenhum, _t = contexto._cobertura("mongolia capital", self.ITENS)
        _e, cobertos_metade, _t = contexto._cobertura("adquirente revogacao", self.ITENS)
        self.assertEqual(0, cobertos_nenhum)
        self.assertEqual(1, cobertos_metade)

    def test_termo_so_no_caminho_nao_conta_como_coberto(self) -> None:
        # Mede sobre o trecho, como `avaliacao` ja faz: termo que so aparece no nome
        # do arquivo nao e algo que o agente possa citar.
        self.assertEqual("parcial", self._estado("portal-nacional"))

    def test_pergunta_sem_termo_relevante_nao_confirma(self) -> None:
        self.assertEqual("parcial", self._estado("de o a"))

    def test_schema_publicado_admite_os_tres_estados(self) -> None:
        # O schema e servido como `outputSchema` da ferramenta MCP: emitir `parcial`
        # sem declara-lo faria o servidor violar o proprio contrato anunciado.
        enum = contexto.schema_contexto()["properties"]["cobertura"]["enum"]
        self.assertEqual({"confirmada", "parcial", "ausente"}, set(enum))


class RanqueamentoPorPalavraTest(unittest.TestCase):
    """O casamento era por substring, e o bonus de frase premiava termo solto."""

    # Sem `id` solto, de proposito: o teste de fronteira precisa de um alvo onde
    # `id` SO exista dentro de outra palavra, senao ele mede outra coisa.
    ALVO = (
        "a identidade de o considerado e valida; "
        "ver docs/politicas/token.md e o adquirente obrigatorio no cindop"
    )

    def _pontuar(self, pergunta: str) -> float:
        return contexto._pontuacao_preparada(
            contexto._preparar_pergunta(pergunta), self.ALVO
        )

    def test_termo_nao_casa_dentro_de_outra_palavra(self) -> None:
        # `id` casava em `identidade`; `valid` casava em `valida`.
        self.assertEqual(0.0, self._pontuar("id"))
        self.assertEqual(0.0, self._pontuar("valid"))

    def test_termo_casa_atravessando_pontuacao_do_alfabeto_normalizado(self) -> None:
        # A fronteira e "nao alfanumerico", e nao `\b`: o normalizador mantem
        # `_ . / -` dentro dos tokens, entao `token` precisa achar `token.md`.
        self.assertGreater(self._pontuar("token"), 0.0)
        self.assertGreater(self._pontuar("identidade"), 0.0)

    def test_consulta_so_de_stopwords_nao_pontua(self) -> None:
        # Havia fallback: sem termo relevante, a consulta original voltava inteira,
        # e `de` alcancava o teto da escala.
        for vazia in ("de", "a de o", "que para com"):
            self.assertEqual(0.0, self._pontuar(vazia), vazia)

    def test_termo_unico_nao_ganha_bonus_de_frase(self) -> None:
        # Para um termo, "a frase aparece" e "o termo aparece" sao a mesma medida:
        # contava duas vezes e uma palavra solta superava por 3x uma pergunta
        # bem formada. O teto de um termo passa a ser presenca + frequencia.
        self.assertLess(self._pontuar("adquirente"), 6.0)

    def test_caminho_nao_pontua_termo_dentro_de_outra_palavra(self) -> None:
        # O nome do arquivo tinha o mesmo casamento por substring do texto, e pesa
        # mais depois desta mudanca: a escala de um termo caiu de 10,75 para 4,75,
        # entao 2,0 espurios viraram fracao maior do total.
        self.assertEqual(
            0.0, contexto._pontuacao_caminho("id", "docs/politicas/identidade.md")
        )
        self.assertEqual(
            0.0, contexto._pontuacao_caminho("valid", "src/validacao/Valida.php")
        )

    def test_caminho_ainda_pontua_o_arquivo_com_o_termo(self) -> None:
        self.assertGreater(
            contexto._pontuacao_caminho("token", "docs/politicas/token.md"), 0.0
        )

    def test_conceitos_de_caminho_continuam_casando_por_prefixo(self) -> None:
        # Os stems de CONCEITOS_CAMINHO sao prefixos de proposito: `busc` precisa
        # alcancar `busca_cliente`. Fechar a fronteira no fim mataria os grupos,
        # inclusive o cruzamento entre idiomas.
        self.assertGreater(
            contexto._pontuacao_caminho("buscar", "src/busca_cliente.php"), 0.0
        )
        self.assertGreater(
            contexto._pontuacao_caminho("salvar", "src/persistencia.php"), 0.0
        )
        self.assertGreater(
            contexto._pontuacao_caminho("pesquisar", "src/find_all.php"), 0.0
        )

    def test_frase_de_varios_termos_ainda_ganha_o_bonus(self) -> None:
        # Aqui o bonus e informacao de verdade: os termos aparecem NA ORDEM.
        junta = self._pontuar("adquirente obrigatorio")
        separados = self._pontuar("adquirente cindop")
        self.assertGreater(junta, 6.0)
        self.assertGreater(junta, separados)


class MarcadorNaoPersisteCredencialTest(unittest.TestCase):
    """O marcador e um arquivo versionado e commitado; query nele vira segredo em git."""

    def test_url_sem_query_descarta_query_e_fragmento(self) -> None:
        casos = {
            "http://127.0.0.1:8888": "http://127.0.0.1:8888",
            "http://127.0.0.1:8888?token=privado": "http://127.0.0.1:8888",
            "http://host:1/base#frag": "http://host:1/base",
        }
        for entrada, esperado in casos.items():
            self.assertEqual(esperado, url_sem_query(entrada))

    def test_query_e_descartada_mesmo_sem_esquema(self) -> None:
        # `urlsplit("host:8888?token=x")` reporta scheme vazio E query preenchida.
        # Uma guarda que so olhasse o esquema devolveria o token intacto.
        self.assertEqual("127.0.0.1:8888", url_sem_query("127.0.0.1:8888?token=privado"))
        self.assertEqual("//host/path", url_sem_query("//host/path?token=privado"))

    def test_os_dois_lados_caem_no_mesmo_padrao_sem_a_chave(self) -> None:
        # Sem `memoria.endpoint` no padrao.json e sem variavel de ambiente, a escrita
        # caia no loopback e a leitura em string vazia: marcador defasado para sempre
        # num projeto de config enxuta. Um resolvedor so, um default so.
        ambiente = {
            k: v for k, v in os.environ.items() if k != "MEMORIA_HINDSIGHT_URL"
        }
        with mock.patch.dict(os.environ, ambiente, clear=True):
            with mock.patch.object(hindsight, "_cfg", return_value={"modo": "local"}):
                escrita = hindsight._endpoint_publico()
            leitura = indice._identidade_atual({"banco": "x"})["endpoint"]

        self.assertEqual(escrita, leitura)
        self.assertEqual(lib.ENDPOINT_HINDSIGHT_PADRAO, escrita)

    def test_url_sem_query_devolve_intacto_o_que_nao_e_url(self) -> None:
        # `indice` chama isto sobre um valor de config que pode vir vazio.
        for valor in ("", "nao-e-url", "/caminho/solto"):
            self.assertEqual(valor, url_sem_query(valor))

    def test_prova_gravada_no_marcador_nao_carrega_query(self) -> None:
        # Prende o LADO DA ESCRITA. O teste de simetria abaixo chama o helper direto,
        # entao nao percebia se `verificar_ao_vivo` voltasse a usar `_endpoint()` —
        # foi uma mutacao que revelou o furo. A asercao e sobre o payload inteiro,
        # e nao so sobre o campo, para pegar qualquer outra rota ate o marcador.
        alvo = "http://127.0.0.1:8888?token=privado"
        with (
            mock.patch.dict(os.environ, {"MEMORIA_HINDSIGHT_URL": alvo}),
            mock.patch.object(hindsight, "_cfg", return_value={"modo": "local"}),
            mock.patch.object(
                hindsight, "_documentos",
                return_value=({"docs/A.md": "corpo"}, {"docs/A.md": "hash"}),
            ),
            mock.patch.object(hindsight, "_banco", return_value="teste"),
            mock.patch.object(hindsight, "_conteudo_indexado", return_value="indexado"),
            mock.patch.object(hindsight, "_confirmar_documento", return_value=1),
        ):
            prova = hindsight.verificar_ao_vivo()

        self.assertEqual("http://127.0.0.1:8888", prova["endpoint"])
        self.assertNotIn("privado", json.dumps(prova, ensure_ascii=False))

    def test_escrita_e_leitura_normalizam_igual(self) -> None:
        # A invariante de verdade: o que o marcador grava tem de bater com o que a
        # verificacao reconstroi. Normalizar so um lado deixa o marcador defasado
        # para sempre — que e o motivo de nao ter bastado redigir a escrita.
        alvo = "http://127.0.0.1:8888?token=privado"
        with mock.patch.dict(os.environ, {"MEMORIA_HINDSIGHT_URL": alvo}):
            with mock.patch.object(hindsight, "_cfg", return_value={"modo": "local"}):
                gravado = hindsight._endpoint_publico()
            lido = indice._identidade_atual({"endpoint": alvo, "banco": "x"})["endpoint"]

        self.assertEqual(gravado, lido)
        self.assertNotIn("privado", gravado)


class BancosIndependentesTest(unittest.TestCase):
    """Graphify nao precisa de modelo de linguagem; tem de poder servir sem o Hindsight."""

    def test_validador_nao_amarra_os_dois_bancos(self) -> None:
        fonte = (REPOSITORIO / "memoria_evolutiva" / "validar.py").read_text(encoding="utf-8")
        self.assertNotIn("ambos ativos ou ambos desativados", fonte)

    def test_consulta_aceita_um_banco_so(self) -> None:
        from memoria_evolutiva import bancos
        cfg = {"memoria": {"ativo": False}, "grafo": {"ativo": True}}
        saida = io.StringIO()
        with mock.patch.object(bancos, "config", return_value=cfg), \
                mock.patch.object(bancos, "status", return_value=0), \
                mock.patch.object(bancos.grafo, "consultar", return_value="no X"), \
                mock.patch.object(bancos.hindsight, "consultar") as hind, \
                contextlib.redirect_stdout(saida):
            rc = bancos.consultar("onde fica X")
        self.assertEqual(rc, 0)
        hind.assert_not_called()
        self.assertIn("no X", saida.getvalue())

    def test_consulta_sem_banco_nenhum_recusa(self) -> None:
        from memoria_evolutiva import bancos
        cfg = {"memoria": {"ativo": False}, "grafo": {"ativo": False}}
        with mock.patch.object(bancos, "config", return_value=cfg), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bancos.consultar("x"), 2)


class GrafoAusenteNoCloneTest(unittest.TestCase):
    """O grafo e estado local fora do git; clone limpo nao pode reprovar a conferencia offline."""

    def _status(self, ao_vivo: bool, ausente: bool) -> tuple[int, mock.MagicMock]:
        from memoria_evolutiva import bancos
        with mock.patch.object(bancos.fragmentos, "verificar", return_value=0), \
                mock.patch.object(bancos.indice, "verificar", return_value=0), \
                mock.patch.object(bancos, "config", return_value={"memoria": {"ativo": False}}), \
                mock.patch.object(bancos.grafo, "ausente_neste_clone", return_value=ausente), \
                mock.patch.object(bancos.grafo, "verificar", return_value=1) as verificar, \
                contextlib.redirect_stdout(io.StringIO()):
            return bancos.status(ao_vivo=ao_vivo), verificar

    def test_offline_sem_grafo_local_avisa_e_passa(self) -> None:
        rc, verificar = self._status(ao_vivo=False, ausente=True)
        self.assertEqual(rc, 0)
        verificar.assert_not_called()

    def test_offline_com_grafo_presente_continua_conferindo(self) -> None:
        rc, verificar = self._status(ao_vivo=False, ausente=False)
        self.assertEqual(rc, 1)
        verificar.assert_called_once()

    def test_ao_vivo_sem_grafo_continua_reprovando(self) -> None:
        rc, verificar = self._status(ao_vivo=True, ausente=True)
        self.assertEqual(rc, 1)
        verificar.assert_called_once()


class TipoSpecTest(unittest.TestCase):
    """`spec` e o unico tipo que descreve mudanca futura; precisa nascer igual em todo lugar.

    O tipo e declarado em tres pontos (padrao gerado pelo instalador, stub copiado e
    template). Se um deles esquecer, o projeto novo recusa o documento que o proprio
    padrao ensina a escrever.
    """

    def _conferir(self, config: dict) -> None:
        self.assertIn("spec", config["vocabulario"]["tipo"])
        self.assertIn("spec", config["cadeia"]["livres"])
        self.assertIn("spec", config["cadeia"]["exige_origem"])
        self.assertNotIn("spec", config["cadeia"]["niveis"])
        self.assertIn("docs/specs/", config["memoria"]["nucleo"])

    def test_instalador_gera_o_tipo(self) -> None:
        from memoria_evolutiva import instalar
        with tempfile.TemporaryDirectory() as tmp:
            self._conferir(instalar._config_nova("p", ".", False, tmp, ["php"]))
        self.assertIn("docs/specs", instalar.ARVORE)

    def test_stub_declara_o_tipo(self) -> None:
        stub = REPOSITORIO / "memoria_evolutiva" / "stubs" / "padrao.json"
        self._conferir(json.loads(stub.read_text(encoding="utf-8")))

    def test_template_existe_e_exige_criterio_de_aceite(self) -> None:
        modelo = (REPOSITORIO / "memoria_evolutiva" / "stubs" / "docs" / "_templates" / "spec.md")
        texto = modelo.read_text(encoding="utf-8")
        self.assertIn("tipo: spec", texto)
        self.assertIn("deriva_de:", texto)
        self.assertIn("## Critérios de aceite", texto)


class VersaoUnicaTest(unittest.TestCase):
    """A versao decide coisas, entao nao pode divergir nem parar no tempo.

    `__version__` entra no `motor_versao` do executor, que valida se um checkpoint
    pertence ao motor atual (`executor.py`), e no `gerador_versao` gravado nos
    artefatos de cada projeto (`adaptadores.py`). Declarar em dois lugares foi o que
    fez tres estados de codigo distintos alegarem a mesma versao.
    """

    def _pyproject(self) -> str:
        return (REPOSITORIO / "pyproject.toml").read_text(encoding="utf-8")

    def test_pyproject_nao_declara_versao_literal(self) -> None:
        projeto = self._pyproject().split("[tool.setuptools", 1)[0]
        self.assertNotIn(
            'version = "', projeto,
            "versao literal em [project]: volta a divergir de `__version__`",
        )
        self.assertIn('dynamic = ["version"]', projeto)

    def test_pyproject_le_a_versao_do_pacote(self) -> None:
        self.assertIn(
            'attr = "memoria_evolutiva.__version__"', self._pyproject(),
            "sem o attr, o build nao encontra versao nenhuma",
        )

    def test_metadata_instalada_concorda_com_o_modulo(self) -> None:
        # Verde e mudo no job `regressoes`, que roda sem instalar; assertivo no
        # `fluxo-completo`, que faz `pip install $GITHUB_WORKSPACE`. E o unico ponto
        # que prova que a versao dinamica do pyproject resolveu para o valor certo.
        import importlib.metadata as metadata

        try:
            instalada = metadata.version("memoria-evolutiva")
        except metadata.PackageNotFoundError:
            self.skipTest("pacote nao instalado neste ambiente")
        self.assertEqual(__version__, instalada)

    def test_versao_do_modulo_e_semver(self) -> None:
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")


class ArtefatosDistribuidosTest(unittest.TestCase):
    def test_schema_do_manifesto_de_adaptadores_e_versionado(self) -> None:
        schema = json.loads((
            REPOSITORIO
            / "memoria_evolutiva/schemas/manifesto-adaptadores-v1.schema.json"
        ).read_text(encoding="utf-8"))

        self.assertEqual(1, schema["properties"]["schema"]["const"])
        self.assertIn("gateway", schema["required"])
        self.assertIn("artefatos", schema["required"])
        self.assertEqual(
            ["memoria", "contexto", "mcp"],
            schema["properties"]["gateway"]["properties"]["comando"]["const"],
        )
        self.assertEqual(
            2, schema["properties"]["gateway"]["properties"]["contexto_schema"]["const"]
        )

    def test_schema_do_manifesto_de_fragmentos_e_versionado(self) -> None:
        schema = json.loads((
            REPOSITORIO
            / "memoria_evolutiva/schemas/manifesto-fragmentos-v2.schema.json"
        ).read_text(encoding="utf-8"))

        self.assertEqual(2, schema["properties"]["schema"]["const"])
        self.assertIn("fragment_id", schema["$defs"]["fragmento"]["required"])
        self.assertIn("source_uri", schema["$defs"]["fragmento"]["required"])
        self.assertIn("conteudo_sha256", schema["$defs"]["fragmento"]["required"])
        self.assertIn("perfil_fingerprint", schema["required"])
        self.assertIn("hindsight", schema["properties"]["perfil_indice"]["required"])
        self.assertIn("seguranca", schema["properties"]["perfil_indice"]["required"])
        self.assertIn("tenants", schema["$defs"]["fragmento"]["required"])

    def test_schema_do_gateway_de_contexto_e_versionado(self) -> None:
        schema = json.loads((
            REPOSITORIO / "memoria_evolutiva/schemas/contexto-v2.schema.json"
        ).read_text(encoding="utf-8"))

        self.assertEqual(2, schema["properties"]["schema"]["const"])
        self.assertIn("acoes_permitidas", schema["required"])
        self.assertIn("comparacao_sombra", schema["required"])
        self.assertEqual(0, schema["properties"]["acoes_permitidas"]["maxItems"])
        self.assertIn("source_sha256", schema["$defs"]["fonte"]["required"])
        self.assertIn("escopo", schema["required"])
        self.assertIn("cobertura", schema["required"])
        contrato_externo = schema["allOf"][0]
        self.assertEqual(
            ["atendimento", "operacao-assistida"],
            contrato_externo["if"]["properties"]["perfil"]["enum"],
        )
        escopo_externo = contrato_externo["then"]["properties"]["escopo"]["properties"]
        self.assertEqual("string", escopo_externo["produto"]["type"])
        self.assertEqual("string", escopo_externo["tenant"]["type"])
        entrada = contexto._ferramenta_mcp()["inputSchema"]
        self.assertEqual(
            ["produto", "tenant"], entrada["allOf"][0]["then"]["required"]
        )

    def test_schema_do_executor_e_versionado(self) -> None:
        schema = json.loads((
            REPOSITORIO / "memoria_evolutiva/schemas/executor-run-v1.schema.json"
        ).read_text(encoding="utf-8"))

        self.assertEqual(1, schema["properties"]["schema"]["const"])
        self.assertEqual(False, schema["properties"]["publicado"]["const"])
        self.assertEqual(False, schema["properties"]["commit_criado"]["const"])
        self.assertEqual(
            ["sincronizar-bancos"],
            [schema["properties"]["mutacoes_externas"]["items"]["const"]],
        )
        self.assertIn("preparar-worktree", schema["$defs"]["etapa_nome"]["enum"])
        self.assertIn("registrar-diff", schema["$defs"]["etapa_nome"]["enum"])
        self.assertIn("avaliar-pos-sincronizacao", schema["$defs"]["etapa_nome"]["enum"])
        self.assertEqual(
            [
                "preparar-worktree", "executar-acao", "validar", "registrar-diff",
                "sincronizar-bancos", "avaliar-pos-sincronizacao", "registrar-diff-final",
            ],
            executor._plano("documentar", ["sincronizar-bancos"]),
        )

    def test_schemas_da_avaliacao_rag_sao_versionados(self) -> None:
        for nome in (
            "corpus-avaliacao-rag-v1.schema.json",
            "baseline-avaliacao-rag-v1.schema.json",
            "relatorio-avaliacao-rag-v1.schema.json",
            "manifesto-avaliacao-rag-v1.schema.json",
        ):
            schema = json.loads(
                (REPOSITORIO / "memoria_evolutiva/schemas" / nome).read_text(encoding="utf-8")
            )
            self.assertEqual(1, schema["properties"]["schema"]["const"], nome)

    def test_instalador_detecta_linguagens_sem_decisao_manual(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teste-linguagens-") as tmp:
            projeto = Path(tmp)
            (projeto / "app").mkdir()
            (projeto / "web").mkdir()
            (projeto / "infra").mkdir()
            (projeto / "app/main.py").write_text("print('ok')\n", encoding="utf-8")
            (projeto / "web/app.ts").write_text("export const ok = true;\n", encoding="utf-8")
            (projeto / "infra/Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
            env = os.environ.copy()
            env["PYTHONPATH"] = str(REPOSITORIO) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONUTF8"] = "1"

            r = subprocess.run(
                [sys.executable, "-m", "memoria_evolutiva", "instalar",
                 "--projeto=multistack", "--codigo=.", "--sem-bancos"],
                cwd=projeto, env=env, capture_output=True, text=True,
                encoding="utf-8", timeout=120,
            )

            self.assertEqual(0, r.returncode, r.stdout + r.stderr)
            configuracao = json.loads((projeto / "padrao.json").read_text(encoding="utf-8"))
            self.assertEqual(["py", "ts"], configuracao["gerado"]["extensoes"])
            cobertura = (projeto / "docs/gerado/cobertura-codigo.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("app/main.py", cobertura)
            self.assertIn("web/app.ts", cobertura)
            self.assertIn("infra/Dockerfile", cobertura)

    def test_runbooks_python_nao_mandam_usar_vendor_bin(self) -> None:
        stubs = REPOSITORIO / "memoria_evolutiva/stubs"
        ocorrencias = []
        for arquivo in stubs.rglob("*"):
            if arquivo.is_file():
                texto = arquivo.read_text(encoding="utf-8")
                if "vendor/bin/memoria" in texto:
                    ocorrencias.append(str(arquivo.relative_to(stubs)))

        self.assertEqual([], ocorrencias)

    def test_workflow_distribuido_exige_origem_imutavel(self) -> None:
        workflow = (
            REPOSITORIO / "memoria_evolutiva/stubs/.github/workflows/documentacao.yml"
        ).read_text(encoding="utf-8")

        self.assertIn("<MEMORIA_EVOLUTIVA_ORIGEM_IMUTAVEL>", workflow)
        self.assertIn("memoria bancos status --offline", workflow)
        self.assertIn("memoria skill --conferir", workflow)
        self.assertIn("memoria avaliar verificar", workflow)
        self.assertNotIn("memoria-evolutiva.git@main", workflow)

    def test_workflow_instalado_migra_pin_da_versao_anterior(self) -> None:
        from memoria_evolutiva import instalar

        with tempfile.TemporaryDirectory(prefix="teste-workflow-pin-") as tmp:
            workflow = Path(tmp) / ".github/workflows/documentacao.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text(
                "steps:\n  - name: pacote\n    run: pip install memoria-evolutiva==5.0.0\n",
                encoding="utf-8",
            )
            ajustados: list[str] = []
            with mock.patch.object(
                instalar, "_origem_imutavel_ci", return_value="memoria-evolutiva==6.0.0"
            ):
                instalar._fixar_workflow(tmp, ajustados)

            texto = workflow.read_text(encoding="utf-8")
            self.assertIn("run: pip install memoria-evolutiva==6.0.0", texto)
            self.assertNotIn("==5.0.0", texto)
            self.assertTrue(ajustados)

    def test_workflow_instalado_atualiza_pin_oficial_para_o_commit_atual(self) -> None:
        from memoria_evolutiva import instalar

        with tempfile.TemporaryDirectory(prefix="teste-workflow-sha-") as tmp:
            workflow = Path(tmp) / ".github/workflows/documentacao.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text(
                "steps:\n  - name: pacote\n    run: pip install "
                "git+https://github.com/LastMind-dev/memoria-evolutiva.git@"
                + "a" * 40 + "\n",
                encoding="utf-8",
            )
            origem = (
                "git+https://github.com/LastMind-dev/memoria-evolutiva.git@" + "b" * 40
            )
            ajustados: list[str] = []
            with mock.patch.object(instalar, "_origem_imutavel_ci", return_value=origem):
                instalar._fixar_workflow(tmp, ajustados)

            texto = workflow.read_text(encoding="utf-8")
            self.assertIn("run: pip install " + origem, texto)
            self.assertNotIn("@" + "a" * 40, texto)
            self.assertTrue(ajustados)

    def test_origem_ci_nao_propaga_credencial_embutida(self) -> None:
        from memoria_evolutiva import instalar

        class DistribuicaoFalsa:
            @staticmethod
            def read_text(nome: str) -> str:
                self.assertEqual("direct_url.json", nome)
                return json.dumps({
                    "url": "https://usuario:senha@github.com/exemplo/projeto.git",
                    "vcs_info": {"commit_id": "a" * 40},
                })

        with mock.patch.object(
            instalar.metadata, "distribution", return_value=DistribuicaoFalsa()
        ):
            self.assertEqual(
                f"memoria-evolutiva=={__version__}", instalar._origem_imutavel_ci()
            )

    def test_origem_ci_nao_injeta_metacaractere_no_workflow(self) -> None:
        from memoria_evolutiva import instalar

        class DistribuicaoFalsa:
            @staticmethod
            def read_text(_: str) -> str:
                return json.dumps({
                    "url": "https://github.com/exemplo/projeto.git;comando",
                    "vcs_info": {"commit_id": "b" * 40},
                })

        with mock.patch.object(
            instalar.metadata, "distribution", return_value=DistribuicaoFalsa()
        ):
            self.assertEqual(
                f"memoria-evolutiva=={__version__}", instalar._origem_imutavel_ci()
            )


class EndpointNaoVazaNoErroTest(unittest.TestCase):
    """`_endpoint` recusa userinfo, mas nao recusa query: `?token=...` e valido."""

    def test_endpoint_publico_remove_query_e_fragmento(self) -> None:
        casos = {
            "http://127.0.0.1:8888?token=privado": "http://127.0.0.1:8888",
            "http://127.0.0.1:8888/base#frag": "http://127.0.0.1:8888/base",
            "http://127.0.0.1:8888": "http://127.0.0.1:8888",
        }
        for entrada, esperado in casos.items():
            with mock.patch.dict(os.environ, {"MEMORIA_HINDSIGHT_URL": entrada}):
                with mock.patch.object(hindsight, "_cfg", return_value={}):
                    self.assertEqual(esperado, hindsight._endpoint_publico())

    # `_requisitar` le `timeout_segundos` do proprio `_cfg`, cujo padrao e 300. Os
    # testes abaixo dependem do SO RECUSAR a conexao; num host que a DESCARTA cada um
    # bloquearia cinco minutos. Um segundo basta para provar o caminho de erro.
    CFG_PORTA_FECHADA = {"modo": "local", "timeout_segundos": 1}
    ALVO_FECHADO = "http://127.0.0.1:1?token=privado"

    @classmethod
    def _erro_real_de_indisponibilidade(cls):
        """Excecao que o proprio `_requisitar` produz — nao uma mensagem inventada."""
        with mock.patch.dict(os.environ, {"MEMORIA_HINDSIGHT_URL": cls.ALVO_FECHADO}):
            with mock.patch.object(
                hindsight, "_cfg", return_value=cls.CFG_PORTA_FECHADA
            ):
                try:
                    hindsight._requisitar("GET", "/v1/default/banks")
                except hindsight.HindsightErro as exc:
                    return exc
        raise AssertionError("esperava HindsightErro com a porta fechada")

    def test_erro_de_indisponibilidade_nao_carrega_o_token(self) -> None:
        mensagem = str(self._erro_real_de_indisponibilidade())
        self.assertNotIn("privado", mensagem)
        self.assertNotIn("token", mensagem)
        # Host e porta continuam la: o operador precisa saber onde falhou.
        self.assertIn("127.0.0.1:1", mensagem)

    def test_aviso_do_contexto_nao_propaga_o_token(self) -> None:
        # A cadeia completa: o erro vira aviso e o aviso sai no envelope que os
        # agentes leem. Usa a excecao REAL — fabricar a mensagem aqui tornaria o
        # teste circular.
        erro_real = self._erro_real_de_indisponibilidade()

        with (
            mock.patch.object(
                contexto, "config", return_value={"memoria": {"ativo": True}}
            ),
            mock.patch.object(contexto.indice, "verificar", return_value=0),
            mock.patch.object(contexto.hindsight, "consultar", side_effect=erro_real),
        ):
            _sinais, avisos, _fresco = contexto._sinais_semanticos("pergunta", 2048)

        self.assertTrue(avisos, "esperava um aviso de indisponibilidade")
        for aviso in avisos:
            self.assertNotIn("privado", aviso)
        self.assertTrue(
            any("127.0.0.1:1" in aviso for aviso in avisos),
            "o operador precisa saber onde falhou",
        )


class OrigemResultadoHindsight(unittest.TestCase):
    """Regressão: memórias derivadas do Hindsight só carregam a origem em `tags`."""

    def test_origem_vem_de_metadata_quando_presente(self):
        resultado = {"metadata": {"source_uri": "docs/PROJETO.md"}, "tags": []}
        self.assertEqual(contexto._origens_resultado(resultado), ["docs/PROJETO.md"])

    def test_origem_vem_da_tag_source_quando_metadata_vazio(self):
        # Forma real devolvida por `memories/recall` para `type: observation`.
        resultado = {
            "id": "6f9c199d-ceb8-4b8e-8154-cbc231c4e23e",
            "type": "observation",
            "metadata": {},
            "tags": ["vigente", "projeto:issqn", "commit:d9e1739b0",
                     "source:docs/portal-nacional/FDD_MOTOR_UNICO_IMPORTACAO_NFSE.md"],
        }
        self.assertEqual(
            contexto._origens_resultado(resultado),
            ["docs/portal-nacional/FDD_MOTOR_UNICO_IMPORTACAO_NFSE.md"],
        )

    def test_metadata_tem_precedencia_sobre_a_tag(self):
        resultado = {"metadata": {"source_uri": "docs/A.md"}, "tags": ["source:docs/B.md"]}
        self.assertEqual(contexto._origens_resultado(resultado), ["docs/A.md"])

    def test_sem_origem_devolve_lista_vazia(self):
        self.assertEqual(contexto._origens_resultado({"metadata": {}, "tags": ["vigente"]}), [])
        self.assertEqual(contexto._origens_resultado({"tags": "nao-e-lista"}), [])

    def test_ancora_e_descartada_como_no_caminho_de_metadata(self):
        resultado = {"metadata": {}, "tags": ["source:docs/X.md#secao-7"]}
        self.assertEqual(contexto._origens_resultado(resultado), ["docs/X.md"])

    def test_tag_so_com_ancora_nao_e_origem(self):
        # Normaliza para "": não é origem, e precisa continuar contando como
        # resultado sem origem em vez de virar uma origem vazia silenciosa.
        resultado = {"metadata": {}, "tags": ["source:#secao"]}
        self.assertEqual(contexto._origens_resultado(resultado), [])

    def test_memoria_multi_origem_sinaliza_todas(self):
        resultado = {"metadata": {}, "type": "observation", "tags": [
            "vigente", "source:docs/A.md", "source:docs/sub/B.md#secao-2",
        ]}
        self.assertEqual(
            contexto._origens_resultado(resultado), ["docs/A.md", "docs/sub/B.md"]
        )

    def test_dedup_ocorre_depois_de_normalizar_a_ancora(self):
        # Duas âncoras do mesmo arquivo são a mesma origem.
        resultado = {"metadata": {}, "tags": ["source:docs/A.md#s1", "source:docs/A.md#s2"]}
        self.assertEqual(contexto._origens_resultado(resultado), ["docs/A.md"])


class AvaliacaoIndependeDeProvedores(unittest.TestCase):
    """O relatório de avaliação é versionado e comparado byte a byte com uma
    reconstrução. Se a reconstrução consulta Hindsight ou Graphify, o relatório passa a
    depender de QUAL máquina o gerou: a do desenvolvedor alcança os provedores, o runner
    de CI não, e o mesmo commit fica verde num e vermelho no outro. Aconteceu num projeto
    real — um sinal semântico acrescentava uma fonte a `fontes_retornadas` localmente, e
    o CI (sem Hindsight) reprovava o relatório como defasado em todo commit.
    """

    CASO = {
        "id": "caso", "categoria": "engenharia", "perfil": "engenharia-leitura",
        "pergunta": "pergunta", "fontes_esperadas": [], "termos_esperados": [],
    }

    def test_caso_avaliado_nao_consulta_hindsight_nem_graphify(self) -> None:
        with (
            mock.patch.object(
                contexto, "config", return_value={
                    "memoria": {"ativo": True}, "grafo": {"ativo": True},
                },
            ),
            mock.patch.object(contexto.hindsight, "consultar") as consultar,
            mock.patch.object(contexto.indice, "verificar") as indice_verificar,
            mock.patch.object(contexto, "_verificar_grafo_compartilhado") as grafo_verificar,
            mock.patch.object(contexto, "_carregar_manifesto", return_value={
                "projeto": "fixture", "fragmentos": [],
            }),
            mock.patch.object(contexto.fragmentos, "consultaveis", return_value=[]),
            mock.patch.object(contexto.grafo, "_arquivos", return_value={}),
            mock.patch.object(contexto, "_head_atual", return_value=None),
        ):
            avaliacao._executar_caso(dict(self.CASO))

        consultar.assert_not_called()
        indice_verificar.assert_not_called()
        grafo_verificar.assert_not_called()

    def test_gateway_fora_da_avaliacao_continua_usando_provedores(self) -> None:
        # O desligamento vale só dentro da avaliação: o gateway que os agentes
        # consultam não pode perder o sinal semântico por efeito colateral.
        with (
            mock.patch.object(
                contexto, "config", return_value={"memoria": {"ativo": True}},
            ),
            mock.patch.object(contexto.indice, "verificar", return_value=0),
            mock.patch.object(
                contexto.hindsight, "consultar", return_value={"results": []},
            ) as consultar,
        ):
            with contexto.somente_recuperacao_local():
                pass
            contexto._sinais_semanticos("pergunta", 2048)

        consultar.assert_called_once()

    def test_modo_local_e_restaurado_mesmo_quando_o_caso_falha(self) -> None:
        with mock.patch.object(
            avaliacao.contexto, "construir", side_effect=contexto.ContextoErro("x"),
        ):
            with self.assertRaises(contexto.ContextoErro):
                avaliacao._executar_caso(dict(self.CASO))
        self.assertFalse(contexto._somente_local())


class SinaisSemanticosHindsight(unittest.TestCase):
    """Pina o laço de `_sinais_semanticos`, não só o helper de origem."""

    def _executar(self, resultados):
        with (
            mock.patch.object(contexto, "config", return_value={"memoria": {"ativo": True}}),
            mock.patch.object(contexto.indice, "verificar", return_value=0),
            mock.patch.object(contexto.hindsight, "consultar",
                              return_value={"results": resultados}),
        ):
            return contexto._sinais_semanticos("pergunta", 2048)

    def test_uma_memoria_multi_origem_pontua_cada_origem(self):
        # Dois resultados: o segundo prende o decaimento por ordem, que um resultado
        # só não exercita (`ordem` seria sempre 0).
        sinais, avisos, fresco = self._executar([
            {"metadata": {}, "text": "fato", "tags": ["source:docs/A.md", "source:docs/B.md"]},
            {"metadata": {}, "text": "outro", "tags": ["source:docs/C.md", "source:docs/D.md"]},
        ])
        self.assertTrue(fresco)
        self.assertEqual(sorted(sinais), ["docs/A.md", "docs/B.md", "docs/C.md", "docs/D.md"])
        # Mesmo `base` entre as origens de um resultado: a ordem pertence ao
        # resultado, não ao documento. E decai do primeiro para o segundo.
        self.assertEqual(sinais["docs/A.md"][0][0], sinais["docs/B.md"][0][0])
        self.assertEqual(sinais["docs/C.md"][0][0], sinais["docs/D.md"][0][0])
        self.assertEqual(sinais["docs/A.md"][0][0], 0.25)
        self.assertEqual(sinais["docs/C.md"][0][0], 0.125)
        self.assertEqual(avisos, [])

    def test_resultado_sem_origem_entra_no_aviso(self):
        sinais, avisos, _ = self._executar([
            {"metadata": {}, "text": "a", "tags": ["source:docs/A.md"]},
            {"metadata": {}, "text": "b", "tags": ["vigente"]},
            {"metadata": {}, "text": "c", "tags": ["source:#so-ancora"]},
        ])
        self.assertEqual(list(sinais), ["docs/A.md"])
        self.assertEqual(len(avisos), 1)
        self.assertIn("2 resultado(s) sem origem identificável", avisos[0])


if __name__ == "__main__":
    unittest.main()
