from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memoria_evolutiva import catraca, diagnosticar, gerar, lib, sistema


MIGRACAO = """<?php
use Illuminate\\Database\\Schema\\Blueprint;
use Illuminate\\Support\\Facades\\Schema;

return new class extends Migration {
    public function up()
    {
        Schema::create('fiscal.tbnota', function (Blueprint $table) {
            $table->id();
            $table->string('nota_num', 20)->comment('Número da nota');
            $table->decimal('nota_vlr', 10, 2)->nullable();
            // $table->string('comentada');
            $table->string('provisoria');
            $table->index(['nota_num']);
            $table->timestamps();
        });
        Schema::table('fiscal.tbnota', function (Blueprint $table) {
            $table->dropColumn('provisoria');
            $table->foreignId('prf_id')->constrained();
        });
    }

    public function down()
    {
        Schema::table('fiscal.tbnota', function (Blueprint $table) {
            $table->string('so_no_down');
        });
        Schema::dropIfExists('fiscal.tbnota');
    }
};
"""

SQL = """/* carga inicial */
CREATE TABLE public.clientes
(
  id serial NOT NULL,
  clicnpj character varying(20) NOT NULL, -- CNPJ
  clinom character varying(60), -- R.Social
  CONSTRAINT clientes_pkey PRIMARY KEY (id)
);
COMMENT ON TABLE public.clientes IS 'Cadastro de clientes';
COMMENT ON COLUMN public.clientes.id IS 'Chave';
"""

MODEL = """<?php
namespace App\\Models;
class Legado extends Model
{
    protected $connection = 'antigo';
    protected $table = 'tblegado';
    protected $fillable = ['leg_cod', 'leg_nome'];
}
"""

ROTAS = """<?php
use App\\Http\\Controllers\\NotaController;

Route::get('/', 'HomeController@index')->name('home');
// Route::get('/morta', 'X@y')->name('morta');
Route::prefix('admin')->name('admin.')->middleware(['auth', 'perfil'])->group(function () {
    Route::get('/notas', [NotaController::class, 'index'])->name('notas.index');
    Route::post('/notas', [NotaController::class, 'store']);
    Route::group(['prefix' => 'fiscal', 'as' => 'fiscal.'], function () {
        Route::get('/malha/{id}', 'MalhaController@ver')->name('malha.ver');
    });
    Route::resource('clientes', ClienteController::class);
});
Route::get('/saude', function () {
    return 'ok';
})->name('saude');
"""


class SistemaTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="teste-sistema-")
        self.addCleanup(self._tmp.cleanup)
        self.projeto = Path(self._tmp.name).resolve()
        self.padrao = {
            "projeto": "fixture-sistema",
            "acervos": {"canonico": "docs"},
            "vocabulario": {},
            "gerado": {"diretorio": "docs/gerado", "raiz": "app", "extensoes": ["php"],
                       "extratores": ["mapa-banco", "mapa-rotas", "mapa-telas",
                                      "mapa-comandos", "cobertura-sistema"]},
        }
        self.gravar_padrao()
        self.escrever("database/migrations/2026_01_01_000000_create_tbnota.php", MIGRACAO)
        self.escrever("database/schema/clientes.sql", SQL)
        self.escrever("app/Models/Legado.php", MODEL)
        self.escrever("routes/web.php", ROTAS)
        self.escrever("routes/api.php", "<?php\nRoute::get('/ping', 'PingController@ver');\n")
        self.escrever("app/Http/Controllers/NotaController.php",
                      "<?php class NotaController { function index() { return view('notas.index'); } }\n")
        self.escrever("resources/views/notas/index.blade.php", "<h1>Notas</h1>\n")
        self.escrever("resources/views/notas/orfa.blade.php", "<h1>Órfã</h1>\n")
        self.escrever("resources/views/layouts/app.blade.php", "<html></html>\n")
        self.escrever("app/Console/Importar.php",
                      "<?php class Importar { protected $signature = 'notas:importar {arquivo}';\n"
                      "protected $description = 'Importa notas'; }\n")
        self.doc("docs/funcional/FDD-0001.md", "verificado",
                 "A tela `notas.index` lista a tabela `tbnota` pela rota `admin.notas.index`.\n")
        self.doc("docs/funcional/FDD-0002.md", "rascunho",
                 "Rascunho cita `clientes` e `notas/orfa`, mas rascunho não conta.\n")
        ambiente = mock.patch.dict(os.environ, {"MEMORIA_PROJETO_RAIZ": str(self.projeto)})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        self.limpar()
        self.addCleanup(self.limpar)

    @staticmethod
    def limpar() -> None:
        lib.raiz.cache_clear()
        lib.config.cache_clear()
        diagnosticar._arquivos.cache_clear()
        diagnosticar.inventario_projeto.cache_clear()
        diagnosticar.inventario_codigo.cache_clear()
        sistema.limpar_cache()

    def gravar_padrao(self) -> None:
        self.escrever("padrao.json", json.dumps(self.padrao))

    def escrever(self, nome: str, texto: str) -> Path:
        arquivo = self.projeto / nome
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        arquivo.write_text(texto, encoding="utf-8")
        return arquivo

    def doc(self, nome: str, status: str, corpo: str) -> None:
        self.escrever(nome, f"---\nid: {Path(nome).stem}\ntipo: fdd\nprojeto: fixture-sistema\n"
                            f"titulo: t\nstatus: {status}\n---\n\n# t\n\n{corpo}")

    # ------------------------------------------------------------------ banco
    def tabela(self, nome: str) -> dict:
        return next(t for t in sistema.mapa()["tabelas"] if t["nome"] == nome)

    def test_migracao_le_so_o_up_e_aplica_dropcolumn(self) -> None:
        t = self.tabela("tbnota")
        colunas = [c["nome"] for c in t["colunas"]]
        self.assertEqual(colunas, ["id", "nota_num", "nota_vlr", "created_at", "updated_at", "prf_id"])
        self.assertEqual(t["esquemas"], ["fiscal"])
        self.assertNotIn("so_no_down", colunas)
        self.assertNotIn("comentada", colunas)
        num = next(c for c in t["colunas"] if c["nome"] == "nota_num")
        self.assertEqual((num["tipo"], num["nulo"], num["comentario"]),
                         ("string(20)", False, "Número da nota"))
        self.assertTrue(next(c for c in t["colunas"] if c["nome"] == "nota_vlr")["nulo"])

    def test_sql_le_colunas_e_comentarios(self) -> None:
        t = self.tabela("clientes")
        self.assertEqual([c["nome"] for c in t["colunas"]], ["id", "clicnpj", "clinom"])
        self.assertEqual(t["comentario"], "Cadastro de clientes")
        cnpj = t["colunas"][1]
        self.assertEqual((cnpj["tipo"], cnpj["nulo"], cnpj["comentario"]),
                         ("character varying(20)", False, "CNPJ"))
        self.assertEqual(t["colunas"][0]["comentario"], "Chave")
        self.assertTrue(t["colunas"][2]["nulo"])

    def test_model_sem_definicao_usa_fillable(self) -> None:
        t = self.tabela("tblegado")
        self.assertEqual(t["origens"], ["model"])
        self.assertEqual(t["conexoes"], ["antigo"])
        self.assertEqual([c["nome"] for c in t["colunas"]], ["leg_cod", "leg_nome"])

    # ------------------------------------------------------------------ rotas
    def rota(self, uri: str, metodo: str = "GET") -> dict:
        return next(r for r in sistema.mapa()["rotas"] if r["uri"] == uri and r["metodo"] == metodo)

    def test_rotas_herdam_prefixo_nome_e_middleware_do_grupo(self) -> None:
        r = self.rota("/admin/notas")
        self.assertEqual((r["nome"], r["acao"]), ("admin.notas.index", "NotaController@index"))
        self.assertEqual(r["middleware"], ["auth", "perfil"])
        self.assertEqual(self.rota("/admin/notas", "POST")["nome"], "")
        aninhada = self.rota("/admin/fiscal/malha/{id}")
        self.assertEqual((aninhada["nome"], aninhada["acao"]),
                         ("admin.fiscal.malha.ver", "MalhaController@ver"))

    def test_rotas_fora_do_grupo_resource_closure_e_api(self) -> None:
        self.assertEqual(self.rota("/")["nome"], "home")
        self.assertEqual(self.rota("/")["middleware"], [])
        recurso = self.rota("/admin/clientes", "RESOURCE")
        self.assertEqual((recurso["nome"], recurso["acao"]), ("admin.clientes.*", "ClienteController"))
        saude = self.rota("/saude")
        self.assertEqual((saude["nome"], saude["acao"]), ("saude", "(closure)"))
        self.assertEqual(self.rota("/api/ping")["acao"], "PingController@ver")
        self.assertFalse([r for r in sistema.mapa()["rotas"] if "morta" in r["uri"]])

    # ------------------------------------------------------ telas e comandos
    def test_telas_separam_apoio_e_acham_quem_chama(self) -> None:
        telas = {t["nome"]: t for t in sistema.mapa()["telas"]}
        self.assertEqual(telas["layouts.app"]["tipo"], "apoio")
        self.assertEqual(telas["notas.index"]["chamada_por"],
                         ["app/Http/Controllers/NotaController.php"])
        self.assertEqual(telas["notas.orfa"]["chamada_por"], [])
        self.assertEqual(sistema.mapa()["comandos"][0]["nome"], "notas:importar")

    # --------------------------------------------------------------- cobertura
    def test_cobertura_so_conta_citacao_em_documento_aceito(self) -> None:
        self.assertEqual(sistema.sem_documento("tabelas"), ["clientes", "tblegado"])
        self.assertEqual(sistema.sem_documento("telas"), ["notas.orfa"])
        self.assertNotIn("admin.notas.index", sistema.sem_documento("rotas"))
        self.assertIn("home", sistema.sem_documento("rotas"))

    def test_cobertura_aceita_status_e_ignorados_configurados(self) -> None:
        self.padrao["sistema"] = {"status_que_contam": ["verificado", "rascunho"],
                                  "ignorar": {"tabelas": ["^tbleg"]}}
        self.gravar_padrao()
        self.limpar()
        self.assertEqual(sistema.sem_documento("tabelas"), [])
        self.assertEqual(sistema.sem_documento("telas"), [])

    def test_rotas_por_controlador_e_opcional_e_cobre_as_rotas_dele(self) -> None:
        self.doc("docs/funcional/FDD-0003.md", "verificado",
                 "O `app/Http/Controllers/NotaController.php` grava; `MalhaController` consulta.\n")
        self.limpar()
        self.assertIn("POST /admin/notas", sistema.sem_documento("rotas"))
        self.assertIn("admin.fiscal.malha.ver", sistema.sem_documento("rotas"))

        self.padrao["sistema"] = {"rotas_por_controlador": True}
        self.gravar_padrao()
        self.limpar()
        faltam = sistema.sem_documento("rotas")
        self.assertNotIn("POST /admin/notas", faltam)
        self.assertNotIn("admin.fiscal.malha.ver", faltam)
        # Controlador que ninguém citou e rota sem controlador continuam na fila.
        self.assertIn("home", faltam)
        self.assertIn("saude", faltam)
        self.assertIn("admin.clientes", faltam)

    def test_mapa_gerado_nao_conta_como_documento(self) -> None:
        gerar.main(silencioso=True)
        self.limpar()
        self.assertEqual(sistema.sem_documento("tabelas"), ["clientes", "tblegado"])

    # ------------------------------------------------------------ gerar/catraca
    def test_gerar_e_reprodutivel_e_escreve_o_manifesto(self) -> None:
        a, b = self.projeto / "saida-a", self.projeto / "saida-b"
        self.assertEqual(gerar.main(saida_override=a, silencioso=True), 0)
        self.limpar()
        self.assertEqual(gerar.main(saida_override=b, silencioso=True), 0)
        nomes = sorted(p.name for p in a.iterdir())
        self.assertEqual(nomes, ["cobertura-sistema.md", "mapa-banco.md", "mapa-comandos.md",
                                 "mapa-rotas.md", "mapa-sistema-v1.json", "mapa-telas.md"])
        for nome in nomes:
            if nome.endswith(".json"):
                self.assertEqual((a / nome).read_bytes(), (b / nome).read_bytes())
        manifesto = json.loads((a / "mapa-sistema-v1.json").read_text(encoding="utf-8"))
        self.assertEqual(manifesto["schema"], "mapa-sistema-v1")
        self.assertNotIn(str(self.projeto), (a / "mapa-sistema-v1.json").read_text(encoding="utf-8"))
        banco = (a / "mapa-banco.md").read_text(encoding="utf-8")
        self.assertIn("| `clicnpj` | character varying(20) | não | CNPJ |", banco)
        self.assertIn("## tabelas sem documento (2)",
                      (a / "cobertura-sistema.md").read_text(encoding="utf-8"))

    def test_catraca_congela_e_falha_quando_nasce_tabela_sem_documento(self) -> None:
        self.padrao["catraca"] = {"linha_de_base": "docs/politicas/baseline.json", "contadores": [
            {"chave": "tabelas_sem_doc", "tipo": "mapa_sem_documento", "mapa": "tabelas"}]}
        self.gravar_padrao()
        self.limpar()
        with mock.patch("builtins.print"):
            self.assertEqual(catraca.main(["--medir"]), 0)
            base = json.loads((self.projeto / "docs/politicas/baseline.json").read_text(encoding="utf-8"))
            self.assertEqual(base["contagens"], {"tabelas_sem_doc": 2})
            self.assertEqual(catraca.main([]), 0)
            self.escrever("database/schema/nova.sql", "CREATE TABLE nova (id int);\n")
            self.limpar()
            self.assertEqual(catraca.main([]), 1)
            self.doc("docs/funcional/FDD-0003.md", "verificado", "Descreve `nova`.\n")
            self.limpar()
            self.assertEqual(catraca.main([]), 0)


if __name__ == "__main__":
    unittest.main()
