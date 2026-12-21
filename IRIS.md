# Ferramenta `documentacao` da Iris

A Iris de cada sistema responde "como funciona" e "qual a regra" lendo o `docs/` do próprio
sistema por uma ferramenta chamada `documentacao`. Essa ferramenta é um arquivo PHP que
mora no repositório do sistema, mas **quem o escreve é a biblioteca**: o molde fica em
`memoria_evolutiva/moldes/iris/DocumentacaoIris.php.molde` e é igual para todos.

O motivo é histórico. A ferramenta nasceu copiada de sistema em sistema; em dezembro de
2026 havia quatro cópias com até 128 linhas de diferença, e a regra que decide se um
documento chega ao usuário final não era a mesma em todas.

## O que a ferramenta entrega

- Só lê `docs/funcional/`, `docs/produto/` e `docs/GLOSSARIO.md`. Cronologia, arquitetura,
  runbooks, políticas e `docs/gerado/` ficam de fora.
- Dentro dessa lista, só o documento que o cabeçalho libera: `classificacao: publico`,
  `status: verificado`, `audience` vazia ou com `atendimento`/`iris`, `produtos` vazio ou
  com o produto do sistema, `tenants` vazio. Sem `classificacao`, vale `interno`.
- O texto passa por um filtro que tira endereço de servidor, caminho, nome de
  configuração e valor de segredo.
- Cada resposta traz o id do documento e `verificado_em`, para a Iris citar a origem.

## Configuração

No `padrao.json` do sistema:

```json
"iris": {
  "documentacao": {
    "destino": "app/Iris/Ferramentas/DocumentacaoIris.php",
    "namespace": "App\\Iris\\Ferramentas",
    "produto": "maisstransp",
    "numeros": "App\\Iris\\Guardas\\ConferenciaNumeros::extrair",
    "sistema": "MAISSTransp",
    "assuntos": "regras de cada módulo (viagens, agendamentos, pacientes)",
    "exemplo_busca": "viagem cancelar",
    "exemplo_documento": "FDD-0001",
    "dominios_publicos": ["gov.br", "saude.gov.br"]
  }
}
```

| Chave | Para que serve |
|---|---|
| `destino` | caminho do arquivo PHP gerado, dentro do projeto |
| `namespace`, `classe` | onde a classe mora; `classe` é opcional (`DocumentacaoIris`) |
| `produto` | slug comparado com `produtos` do cabeçalho dos documentos |
| `numeros`, `numeros_campo` | a função do sistema que extrai números de um texto e o campo do valor (`valor` por omissão) |
| `sistema`, `assuntos`, `exemplo_busca`, `exemplo_documento` | texto da descrição que o agente lê |
| `dominios_publicos` | domínios que podem aparecer no texto; os demais viram `[endereço interno]` |

## Comandos

```
memoria iris gerar       escreve o arquivo a partir do molde e da configuração
memoria iris verificar   reprova quando o arquivo difere do que o molde gera
```

`memoria verificar` chama `memoria iris verificar`. Projeto sem `iris.documentacao` não é
cobrado.

O arquivo gerado não se edita à mão. Para mudar algo de um sistema, mude a configuração;
para mudar o comportamento, mude o molde aqui e regenere em todos.

## O que continua no sistema

Registrar a ferramenta no servidor de ferramentas da Iris (`tools/list` e `tools/call`,
sempre depois de conferir o `escopo`), a chave `iris.documentacao.classificacoes` em
`config/iris.php` e o teste do sistema.
