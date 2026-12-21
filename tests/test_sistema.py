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

    def test_arquivo_incluido_com_require_herda_o_grupo_de_quem_inclui(self) -> None:
        self.escrever("routes/web.php", ROTAS + "Route::prefix('academia')->name('academia.')"
                      "->middleware('auth')->group(function () {\n"
                      "    require __DIR__.'/academia.php';\n});\n")
        self.escrever("routes/academia.php", "<?php\nRoute::middleware('papel:dono')->group(function () {\n"
                      "    require __DIR__.'/academia-conteudo.php';\n});\n"
                      "Route::get('/alunos', 'AlunoController@index')->name('alunos.index');\n")
        self.escrever("routes/academia-conteudo.php",
                      "<?php\nRoute::get('/conteudo', 'ConteudoController@index')->name('conteudo.index');\n")
        self.limpar()
        alunos = self.rota("/academia/alunos")
        self.assertEqual((alunos["nome"], alunos["middleware"]), ("academia.alunos.index", ["auth"]))
        conteudo = self.rota("/academia/conteudo")
        self.assertEqual((conteudo["nome"], conteudo["middleware"]),
                         ("academia.conteudo.index", ["auth", "papel:dono"]))
        self.assertEqual(conteudo["fonte"], "routes/academia-conteudo.php:2")
        # O arquivo incluído não é lido de novo sozinho, sem o grupo.
        self.assertFalse([r for r in sistema.mapa()["rotas"] if r["uri"] in ("/alunos", "/conteudo")])

    # ------------------------------------------------------ telas e comandos
    def test_telas_separam_apoio_e_acham_quem_chama(self) -> None:
        telas = {t["nome"]: t for t in sistema.mapa()["telas"]}
        self.assertEqual(telas["layouts.app"]["tipo"], "apoio")
        self.assertEqual(telas["notas.index"]["chamada_por"],
                         ["app/Http/Controllers/NotaController.php"])
        self.assertEqual(telas["notas.orfa"]["chamada_por"], [])
        self.assertEqual(sistema.mapa()["comandos"][0]["nome"], "notas:importar")

    def test_paginas_de_inertia_sao_telas_e_acham_quem_chama(self) -> None:
        self.escrever("resources/js/pages/public/Home.vue", "<template><h1>Início</h1></template>\n")
        self.escrever("resources/js/pages/settings/Profile.vue", "<template/>\n")
        self.escrever("resources/js/pages/components/Botao.vue", "<template/>\n")
        self.escrever("resources/js/components/Fora.vue", "<template/>\n")
        self.escrever("app/Http/Controllers/HomeController.php",
                      "<?php class HomeController { function index() {\n"
                      "  return Inertia::render('public/Home', ['a' => 1]); } }\n")
        self.limpar()
        telas = {t["nome"]: t for t in sistema.mapa()["telas"]}
        self.assertEqual(telas["public/Home"]["arquivo"], "resources/js/pages/public/Home.vue")
        self.assertEqual(telas["public/Home"]["chamada_por"],
                         ["app/Http/Controllers/HomeController.php"])
        self.assertEqual(telas["settings/Profile"]["chamada_por"], [])
        self.assertEqual(telas["components/Botao"]["tipo"], "apoio")
        self.assertFalse([n for n in telas if "Fora" in n])
        self.assertIn("public/Home", sistema.sem_documento("telas"))
        self.doc("docs/funcional/FDD-0003.md", "verificado", "A página `public/Home` é a entrada.\n")
        self.limpar()
        self.assertNotIn("public/Home", sistema.sem_documento("telas"))
        self.assertIn("settings/Profile", sistema.sem_documento("telas"))

    # ------------------------------------------- banco: nomes fora do lugar
    def test_tabela_e_coluna_nomeadas_por_propriedade_e_constante(self) -> None:
        self.escrever("database/migrations/2026_01_02_000000_create_estoques.php", """<?php
class CreateEstoques extends Migration {
    public $set_schema_table = 'estoques';
    private const COLUNA = 'chave_externa';
    public function up() {
        Schema::create($this->set_schema_table, function (Blueprint $table) {
            $table->increments('idestoques');
            $table->string(self::COLUNA, 40)->nullable();
        });
    }
    public function down() { Schema::dropIfExists($this->set_schema_table); }
}
""")
        self.limpar()
        self.assertEqual([c["nome"] for c in self.tabela("estoques")["colunas"]],
                         ["idestoques", "chave_externa"])

    def test_up_dividido_em_metodos_e_lido_e_o_down_nao(self) -> None:
        self.escrever("database/migrations/2026_01_03_000000_pncp.php", """<?php
return new class extends Migration {
    public function up(): void
    {
        $this->criarLotes();
    }
    public function down(): void
    {
        $this->desfazer();
    }
    private function criarLotes(): void
    {
        Schema::create('lotes', function (Blueprint $table): void {
            $table->id();
            $table->string('codigo');
        });
        $this->completar();
    }
    private function completar(): void
    {
        Schema::table('lotes', function (Blueprint $table): void {
            $table->text('observacao')->nullable();
        });
    }
    private function desfazer(): void
    {
        Schema::table('lotes', function (Blueprint $table): void {
            $table->dropColumn(['codigo']);
            $table->string('so_no_desfazer');
        });
    }
};
""")
        self.limpar()
        self.assertEqual([c["nome"] for c in self.tabela("lotes")["colunas"]],
                         ["id", "codigo", "observacao"])

    def test_foreach_sobre_lista_literal_aplica_em_cada_tabela(self) -> None:
        self.escrever("database/migrations/2026_01_04_000000_tenant.php", """<?php
return new class extends Migration {
    protected array $tabelas = [
        'tbnota',
        'viagens',
    ];
    public function up(): void
    {
        foreach ($this->tabelas as $nome) {
            if (Schema::hasTable($nome) && !Schema::hasColumn($nome, 'tenant_id')) {
                Schema::table($nome, function (Blueprint $table) {
                    $table->foreignId('tenant_id')->nullable();
                });
            }
        }
        foreach (['viagens' => 'idx', 'rotas' => 'idx2'] as $tabela => $indice) {
            Schema::table($tabela, function (Blueprint $table) {
                $table->boolean('ativo');
            });
        }
        foreach ($this->emExecucao() as $dinamica) {
            Schema::table($dinamica, function (Blueprint $table) {
                $table->boolean('nunca');
            });
        }
    }
};
""")
        self.limpar()
        self.assertIn("tenant_id", [c["nome"] for c in self.tabela("tbnota")["colunas"]])
        self.assertEqual([c["nome"] for c in self.tabela("viagens")["colunas"]], ["tenant_id", "ativo"])
        self.assertEqual([c["nome"] for c in self.tabela("rotas")["colunas"]], ["ativo"])
        todas = [c["nome"] for t in sistema.mapa()["tabelas"] for c in t["colunas"]]
        self.assertNotIn("nunca", todas)

    def test_dropcolumn_com_lista_remove_todas(self) -> None:
        self.escrever("database/migrations/2026_01_05_000000_limpa.php", """<?php
return new class extends Migration {
    public function up() {
        Schema::table('fiscal.tbnota', function (Blueprint $table) {
            $table->dropColumn(['nota_vlr', 'prf_id']);
        });
    }
};
""")
        self.limpar()
        self.assertEqual([c["nome"] for c in self.tabela("tbnota")["colunas"]],
                         ["id", "nota_num", "created_at", "updated_at"])

    def test_arquivo_de_teste_nao_remove_coluna_e_entra_como_teste(self) -> None:
        self.escrever("tests/Feature/NotaTest.php", """<?php
class NotaTest extends TestCase {
    protected function setUp(): void {
        Schema::create('so_de_teste', function (Blueprint $table) { $table->id(); });
        Schema::table('tbnota', function (Blueprint $table) {
            $table->dropColumn('nota_num');
        });
    }
}
""")
        self.limpar()
        t = self.tabela("tbnota")
        self.assertIn("nota_num", [c["nome"] for c in t["colunas"]])
        self.assertEqual(t["origens"], ["migração", "teste"])
        self.assertEqual(self.tabela("so_de_teste")["origens"], ["teste"])
        self.assertIn("Definida só em arquivo de teste", sistema.extrator_mapa_banco({})[1])

    def test_schema_de_uma_linha_nao_herda_o_bloco_da_chamada_seguinte(self) -> None:
        self.escrever("database/migrations/2026_01_06_000000_quadros.php", """<?php
return new class extends Migration {
    public function up(): void
    {
        Schema::table('colunas', fn (Blueprint $t) => $t->foreignId('quadro_id')->nullable()->constrained('quadros'));
        Schema::create('cartoes', function (Blueprint $table) {
            $table->id();
            $table->string('titulo');
        });
    }
};
""")
        self.limpar()
        self.assertEqual([c["nome"] for c in self.tabela("colunas")["colunas"]], ["quadro_id"])
        self.assertEqual([c["nome"] for c in self.tabela("cartoes")["colunas"]], ["id", "titulo"])

    def test_alter_table_em_statement_e_em_sql(self) -> None:
        self.escrever("database/migrations/2026_01_07_000000_busca.php", """<?php
return new class extends Migration {
    private const TABELAS = [
        'tbnota' => "coalesce(nota_num, '') || ' ' || coalesce(obs, '')",
        'cartoes_busca' => "coalesce(titulo, '')",
    ];
    public function up(): void
    {
        DB::statement('alter table arquivos add column texto text');
        DB::statement("alter table arquivos add constraint arquivos_chk check (texto <> '')");
        DB::statement('alter table tbnota drop column nota_vlr');
        foreach (self::TABELAS as $tabela => $expressao) {
            DB::statement("alter table {$tabela} add column busca tsvector generated always as (f({$expressao})) stored");
        }
    }
    public function down(): void
    {
        DB::statement('alter table arquivos add column so_no_down text');
    }
};
""")
        self.escrever("database/schema/ajuste.sql",
                      "ALTER TABLE public.clientes ADD COLUMN cli_obs character varying(80) NOT NULL,\n"
                      "  ADD cli_ativo boolean DEFAULT true;\n"
                      "ALTER TABLE tblegado ADD COLUMN leg_extra integer;\n"
                      "-- roteiro de reversão: não se sabe se rodou\n"
                      "ALTER TABLE public.clientes DROP COLUMN clinom;\n")
        self.limpar()
        # .sql não remove coluna, e ALTER avulso não esconde o `$fillable` do model.
        self.assertIn("clinom", [c["nome"] for c in self.tabela("clientes")["colunas"]])
        self.assertEqual(sorted(c["nome"] for c in self.tabela("tblegado")["colunas"]),
                         ["leg_cod", "leg_extra", "leg_nome"])
        self.assertEqual([c["nome"] for c in self.tabela("arquivos")["colunas"]], ["texto"])
        nota = [c["nome"] for c in self.tabela("tbnota")["colunas"]]
        self.assertIn("busca", nota)
        self.assertNotIn("nota_vlr", nota)
        self.assertEqual([c["nome"] for c in self.tabela("cartoes_busca")["colunas"]], ["busca"])
        clientes = {c["nome"]: c["tipo"] for c in self.tabela("clientes")["colunas"]}
        self.assertEqual(clientes["cli_obs"], "character varying(80)")
        self.assertEqual(clientes["cli_ativo"], "boolean")

    def test_create_table_separa_por_virgula_e_nao_por_linha(self) -> None:
        self.escrever("database/schema/formas.sql", """
CREATE TABLE uma_linha (a integer, b numeric(18,2) NOT NULL, c text);
CREATE TABLE quebrada
(
  id serial NOT NULL, -- Chave
  cli_id integer, nota_chave text, -- Chave da nota
  CONSTRAINT fk_cli FOREIGN KEY (cli_id)
      REFERENCES public.clientes (id) MATCH SIMPLE
      ON UPDATE NO ACTION ON DELETE NO ACTION,
  valor numeric(18,2)
      DEFAULT 0
);
""")
        self.limpar()
        self.assertEqual([(c["nome"], c["tipo"]) for c in self.tabela("uma_linha")["colunas"]],
                         [("a", "integer"), ("b", "numeric(18,2)"), ("c", "text")])
        q = self.tabela("quebrada")["colunas"]
        self.assertEqual([c["nome"] for c in q], ["id", "cli_id", "nota_chave", "valor"])
        self.assertEqual([c["comentario"] for c in q], ["Chave", "", "Chave da nota", ""])
        self.assertEqual(q[3]["tipo"], "numeric(18,2)")

    def test_mesmo_nome_em_dois_esquemas_e_avisado(self) -> None:
        self.escrever("database/schema/outro.sql",
                      "CREATE TABLE fgexec.clientes (id serial NOT NULL, cli_exec integer);\n")
        self.limpar()
        self.assertEqual(self.tabela("clientes")["esquemas"], ["fgexec", "public"])
        self.assertIn("mais de um esquema (`fgexec`, `public`)", sistema.extrator_mapa_banco({})[1])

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
