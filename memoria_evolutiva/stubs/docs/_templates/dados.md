---
id: LLD-00XX
tipo: lld
projeto: <nome>
titulo: Dados do módulo <módulo> — o que cada tabela significa
status: rascunho
classificacao: interno
verificado_em: AAAA-MM-DD
verificado_commit: <sha>
deriva_de:
  - FDD-00XX
supersede: []
ancoras:
  - <as migrações, arquivos .sql ou models que definem estas tabelas>
---

# <título>

> **Este documento não lista colunas e tipos.** Isso está em
> `docs/gerado/mapa-banco.md`, extraído do código, e copiar para cá cria uma segunda
> fonte que diverge na primeira migração.
>
> **Escreva só o que o código não diz:** para que a tabela serve no negócio, o que uma
> linha representa, o que os códigos e siglas das colunas significam, de onde o dado vem
> e quem pode alterá-lo.
>
> Cite cada tabela pelo nome exato em código (`` `tbexemplo` ``): é assim que
> `cobertura-sistema` e a catraca sabem que ela foi documentada.

## Tabelas deste módulo

| Tabela | Uma linha é | Quem grava | Tela ou rotina que usa |
|---|---|---|---|
| `<tabela>` | <o que uma linha representa no negócio> | <tela, importação, rotina> | `<rota ou view>` |

## <tabela>

**Para que serve:** <a pergunta de negócio que esta tabela responde.>

**Uma linha é:** <ex.: uma declaração mensal de um contribuinte numa prefeitura.>

**Chave de negócio:** <as colunas que identificam a linha para uma pessoa, não o `id`.>

**Isolamento:** <qual coluna separa prefeitura/unidade/cliente, e se todo acesso filtra por ela.>

### Colunas que precisam de explicação

Só as que o nome não explica. Coluna óbvia (`created_at`, `nome`) fica de fora.

| Coluna | Significa | Valores possíveis | Observação |
|---|---|---|---|
| `<coluna>` | <significado no negócio> | <domínio: `A` = ativo, `C` = cancelado…> | <de onde vem, quando muda> |

### Regras que os dados obedecem

<O que precisa ser sempre verdade e o banco não garante sozinho: "toda parcela tem um
parcelamento da mesma prefeitura", "valor atualizado nunca é menor que o original".>

## Dado pessoal ou sigiloso

| Tabela.coluna | O que é | Quem pode ver | Aparece em resposta de atendimento? |
|---|---|---|---|
| `<tabela.coluna>` | <CPF, endereço, dado fiscal> | <perfil> | <não / só mascarado / sim> |

## O que este documento não cobre

<Tabelas do módulo que ainda não foram descritas. Lista explícita é melhor que silêncio:
quem lê sabe que a ausência é lacuna, não inexistência.>
