# Mapa do sistema e cobertura pela documentação

`cobertura-codigo` prova que cada arquivo do repositório foi **lido**. Não prova que o
sistema foi **descrito**. Este recurso fecha essa diferença em três peças:

| Peça | O que é | Quem produz |
|---|---|---|
| **Mapa** | o que existe: tabelas e colunas, rotas, telas, comandos | `memoria gerar`, do código |
| **Descrição** | para que serve cada coisa | documento escrito e verificado (FDD, LLD de dados, glossário) |
| **Cobertura** | o que existe no mapa e nenhum documento cita | `memoria gerar` e `memoria catraca` |

A divisão é a do resto do método: o que dá para extrair do código é gerado e nunca
editado à mão; o que exige julgamento é escrito e nunca gerado.

## Ligar

Em `padrao.json` → `gerado.extratores`, acrescente os que quiser:

```json
"extratores": [
    "mapa-diretorios", "cadeia-documentos", "diagnostico-projeto",
    "analise-inicial", "cobertura-codigo",
    "mapa-banco", "mapa-rotas", "mapa-telas", "mapa-comandos", "cobertura-sistema"
]
```

Rode `memoria gerar` e commite a saída. `memoria validar` passa a reprovar mapa
desatualizado, como já faz com os outros derivados.

| Arquivo em `docs/gerado/` | Conteúdo |
|---|---|
| `mapa-banco.md` | cada tabela com colunas, tipo, nulo, descrição vinda do código, arquivo que a define e model |
| `mapa-rotas.md` | método, URI, nome, ação, middleware e arquivo:linha |
| `mapa-telas.md` | cada view, se é tela ou apoio, e quem a chama |
| `mapa-comandos.md` | comandos de console com a descrição do código |
| `cobertura-sistema.md` | por mapa: itens, citados, e a lista do que falta documentar |
| `mapa-sistema-v1.json` | os quatro mapas para máquina, escrito junto com qualquer `mapa-*` |

`memoria sistema` imprime o resumo no terminal sem escrever nada; `memoria sistema --json`
imprime o manifesto.

## O que o mapa lê

Leitura estática: o projeto não é executado e nenhum banco é consultado. Funciona no CI,
sem `vendor/` e sem `.env`.

| Mapa | Fonte |
|---|---|
| banco | `Schema::create` e `Schema::table` (o `up()` e os métodos que ele chama, com `dropColumn` aplicado; o `down()` não); `CREATE TABLE`, `COMMENT ON TABLE` e `COMMENT ON COLUMN` em `.sql` ou em string PHP; models com `protected $table` (e `$fillable` quando não há outra definição) |
| rotas | arquivos sob `routes/`, com prefixo, nome, controlador e middleware herdados dos grupos do mesmo arquivo e, quando o arquivo é incluído por outro com `require __DIR__.'/x.php'`, dos grupos de quem o inclui |
| telas | `resources/views/**/*.blade.php`, chamadas com `view('nome')`; páginas de Inertia em `resources/js/pages/**` (`.vue`, `.tsx`, `.jsx`, `.svelte`), chamadas com `Inertia::render('pasta/Pagina')` |
| comandos | classes com `protected $signature` |

A descrição de coluna vem de onde o código já a guarda: `->comment('...')`,
`COMMENT ON COLUMN`, ou o `-- ...` no fim da linha da coluna num `CREATE TABLE`.

O nome da tabela ou da coluna não precisa estar escrito no lugar: vale constante
(`self::COLUNA`), propriedade (`$this->tabela`) e `foreach` sobre lista literal
(`foreach ($this->tabelas as $t) Schema::table($t, ...)`). Nome que só existe em execução
(vindo de `config()`, de consulta, de função) fica de fora.

Dois avisos aparecem na própria tabela do `mapa-banco`:

- **origem `teste`** — a definição está numa pasta de teste (`tests/`). Tabela que só tem
  essa origem pode ser um recorte da real, com menos colunas. O que um teste remove com
  `dropColumn` não sai do mapa.
- **mais de um esquema** — o mesmo nome existe em esquemas diferentes e o mapa soma as
  colunas de todos numa entrada só.

**Fica de fora, e o mapa diz isso no cabeçalho:** tabela criada à mão no servidor, coluna
alterada fora de migração, prefixo de rota aplicado por provider, rota montada em laço
(aparece com `$variável` no lugar do valor). Projeto que precise disso escreve um
extrator próprio em `gerado.extensao_do_projeto` com o mesmo nome — ele sobrescreve o
embutido.

## Descrever

O mapa não explica nada. O significado vai em documento da cadeia:

| O que descrever | Onde |
|---|---|
| o que a tela faz, para quem, com que regra | FDD (`docs/funcional/`) |
| o que cada tabela e coluna significa no negócio | LLD de dados — molde em `docs/_templates/dados.md` |
| siglas e códigos que aparecem em coluna e tela | `docs/GLOSSARIO.md` |

Cite cada item pelo nome exato em código: `` `tbnota` ``, `` `admin.notas.index` ``,
`` `notas.index` ``. É a citação que a cobertura procura.

## Cobertura

Um item está **citado** quando o nome aparece entre crases em pelo menos um documento
canônico com status aceito. Valem como citação:

| Mapa | Grafias aceitas |
|---|---|
| tabelas | `` `tbnota` ``, `` `esquema.tbnota` `` |
| rotas | nome (`` `admin.notas.index` ``), URI (`` `/admin/notas` ``), `` `GET /admin/notas` ``, ação (`` `NotaController@index` ``) |
| telas | `` `notas.index` ``, `` `notas/index` ``, `` `resources/views/notas/index.blade.php` ``; página de Inertia: `` `public/Home` ``, `` `resources/js/pages/public/Home.vue` `` |
| comandos | `` `notas:importar` `` |

Não contam: `docs/gerado/` (um mapa gerado cita tudo e provaria o que ninguém escreveu),
`_templates/`, `_arquivo/`, e documento fora dos status aceitos.

**Citar não é descrever.** O número é o teto da cobertura: serve para achar o que ninguém
mencionou, não para provar que a descrição está boa. A qualidade continua sendo o
`status: verificado` do documento.

Ajustes em `padrao.json`:

```json
"sistema": {
    "status_que_contam": ["verificado"],
    "ignorar": {
        "tabelas": ["^migrations$", "^failed_jobs$", "^cache"],
        "rotas": ["^debugbar\\."]
    }
}
```

`ignorar` aceita expressões regulares por mapa, para o que é do framework e não do
negócio.

`"rotas_por_controlador": true` (desligado por padrão) faz a rota contar como citada quando
o documento cita o controlador que a atende: `NotaController`,
`App\Http\Controllers\NotaController` ou `app/Http/Controllers/NotaController.php`. Serve
para sistema com centenas de rotas, onde listar uma a uma polui o documento. Rota em
closure, `Route::view` e redirecionamento não têm controlador e continuam contando uma a uma.

## Congelar a dívida

Projeto existente nasce com centenas de itens sem documento. Reprovar tudo trava o time,
então a regra entra como catraca:

```json
"catraca": {
    "contadores": [
        { "chave": "tabelas_sem_doc", "rotulo": "sistema · tabela sem documento",
          "tipo": "mapa_sem_documento", "mapa": "tabelas" },
        { "chave": "telas_sem_doc", "rotulo": "sistema · tela sem documento",
          "tipo": "mapa_sem_documento", "mapa": "telas" }
    ]
}
```

`memoria catraca --medir` grava o número de hoje. A partir daí, tabela, rota ou tela nova
que chega sem ser citada num documento aceito quebra o build; o passivo antigo só pode
diminuir.

## Para agentes de atendimento

`mapa-sistema-v1.json` é o inventário que uma ferramenta de agente pode servir (por
exemplo `mapa_do_sistema`) para responder "que telas existem?" ou "onde fica tal dado?"
sem reler o repositório. Ele é `interno`: nomes de tabela e de rota não são conteúdo para
usuário final. O que o agente entrega à pessoa continua saindo dos documentos liberados
para o perfil dele; o mapa serve para o agente se localizar e para medir o que falta
documentar.
