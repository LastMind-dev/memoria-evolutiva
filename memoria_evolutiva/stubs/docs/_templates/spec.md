---
id: SPEC-00XX
tipo: spec
projeto: <nome>
titulo: <a mudança em uma frase, no infinitivo>
status: rascunho
verificado_em: AAAA-MM-DD
verificado_commit: <sha em que a spec foi escrita>
deriva_de:
  - <PRD, FDD, ADR ou outro documento que motiva esta mudança>
supersede: []
ancoras:
  - <arquivo ou diretório que esta mudança vai tocar e que JÁ existe>
---

# <título>

> **Spec descreve uma mudança que ainda não aconteceu.** É o único documento do padrão
> que fala do futuro, e é o que se entrega a quem vai executar — pessoa ou agente.
>
> O teste: alguém que nunca viu a conversa consegue executar só com isto, e um terceiro
> consegue dizer "pronto" ou "não pronto" sem perguntar nada? Se não, falta critério de
> aceite, não falta texto.
>
> Vida curta de propósito. Publicada a mudança, a spec recebe `status: superado` e o que
> é durável sobe: comportamento para o FDD, desenho para HLD/LLD, decisão para ADR.

## Problema

<O que está errado ou faltando hoje, e para quem. Duas ou três frases. Se veio de um item
de `docs/ABERTO.md`, de um chamado ou de uma pergunta que ficou sem resposta, cite.>

## Escopo

<O que esta mudança entrega. Em lista, cada item observável.>

- <entrega>

### Fora do escopo

<O que alguém vai supor que está incluído e não está. Esta seção é a que mais evita
retrabalho: é onde se impede que a tarefa cresça no meio do caminho.>

- <o que não será feito, e para onde vai>

## Critérios de aceite

> **Cada critério é verificável por quem não escreveu o código.** "Funciona bem" não é
> critério; "dado X, quando Y, então Z" é. Um critério que não dá para conferir é um
> desejo.

| # | Dado que | Quando | Então | Como conferir |
|---|---|---|---|---|
| A1 | <estado inicial> | <ação> | <resultado observável> | <teste, comando ou passo manual> |

## O que muda

| Onde | O que muda | Documento que precisa acompanhar |
|---|---|---|
| <arquivo, tela, tabela ou rotina> | <a alteração> | <FDD/HLD/LLD/ADR a atualizar, ou "nenhum"> |

## Restrições

<O que não pode ser quebrado no caminho: regra de negócio, compatibilidade, dado existente,
prazo de publicação, ambiente. Aponte o ADR ou a política quando houver.>

## Riscos e reversão

| Risco | Como perceber | Como desfazer |
|---|---|---|
| <o que pode dar errado> | <sinal> | <passo de volta> |

## Plano de teste

<O que será executado para dizer "pronto": testes automatizados (aponte o arquivo), passos
manuais, e em qual ambiente. O resultado executado vira um documento em `docs/evidencia/`.>

## Autonomia

<Quem pode executar e até onde, sem perguntar. Exemplo: "agente pode implementar e abrir
pull request; publicar em produção exige autorização". Sem esta seção, vale a política de
`docs/politicas/AUTONOMIA.md`.>

## Encerramento

<Preenchido na entrega: commit ou pull request, evidência gerada, documentos atualizados.
Depois disto o `status` passa a `superado`.>
