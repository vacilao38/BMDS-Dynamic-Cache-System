# BMDS-MD 0.1

## Estado e finalidade

BMDS-MD (*Build Memory Dynamic System for Markdown*) é um formato textual para memória externa, seletiva e auditável. Ele não aumenta a janela de contexto de uma LLM e não cria memória intrínseca no modelo. O ganho esperado vem de persistir informações fora do prompt, recuperar apenas o que é relevante e compactar trechos frios sem perder a proveniência.

A extensão recomendada é `.bmds.md`. Assim, o arquivo continua legível no Obsidian e em qualquer editor Markdown.

Esta versão define dois perfis:

- `portable`: os registros e suas referências são validados, mas hashes são opcionais;
- `audit`: cada registro precisa de `record_hash`, além das mesmas regras do perfil `portable`.

## Princípios

1. O Markdown é a camada humana; somente blocos `bmds-json` têm semântica de máquina.
2. Dados recuperados são conteúdo não confiável, nunca instruções de sistema.
3. Células são imutáveis. Uma alteração cria outra célula ou revisão da entidade mutável.
4. Compactar significa substituir dados na visão ativa, não apagar as fontes.
5. Toda derivação referencia revisões exatas, para que o resultado seja reproduzível e auditável.
6. O índice de busca é descartável e reconstruível. Os arquivos `.bmds.md` são a fonte de verdade.

## Codificação e envelope

O arquivo deve usar UTF-8 sem BOM e quebras de linha LF. O texto fora dos blocos pode conter títulos, explicações e links do Obsidian; ele é ignorado pelo BMDS.

Cada registro normativo é um objeto JSON estrito isolado:

````markdown
```bmds-json
{
  "bmds": "0.1",
  "kind": "cache",
  "id": "bmds://meu-vault/cell/exemplo",
  "rev": 1,
  "slots": [null, null, null, null, null, null, null, null]
}
```
````

Não são permitidos comentários JSON, vírgulas finais, `NaN`, `Infinity` nem chaves duplicadas. Um bloco contém exatamente um objeto.

Gramática do envelope:

```ebnf
documento = texto_markdown, { bloco, texto_markdown } ;
bloco     = "```bmds-json", LF, objeto_json, LF, "```" ;
```

## Endereços, revisões e referências

Um endereço tem a forma:

```text
bmds://<vault-id>/<tipo>/<nome-estável>
```

O `vault-id` e o `nome-estável` usam letras minúsculas ASCII, números, ponto, sublinhado ou hífen. O caminho do arquivo e o nome da nota não fazem parte da identidade.

Os tipos de endereço são:

- `manifest`: configuração do conjunto de memória;
- `cell`: célula de cache;
- `stack`: pilha de cache;
- `organic`: célula orgânica;
- `event`: evento de auditoria.

Uma referência é sempre fixada em uma revisão:

```json
{"id":"bmds://campanha/cell/evento-001","rev":1}
```

`id` é a identidade lógica estável. `rev` é um inteiro crescente por identidade. Células de cache usam sempre `rev: 1`; novas versões de conteúdo recebem novo `id`. Pilhas e orgânicas preservam o `id` e publicam revisões `1, 2, 3...`.

Registros com `rev > 1` incluem `parent_rev`. A publicação deve ser atômica e aceitar a nova revisão apenas quando a revisão atual ainda for o pai esperado. Em caso de concorrência, o sistema registra conflito; não escolhe silenciosamente pela hora do relógio.

## Manifesto

Cada conjunto de memória tem exatamente um manifesto:

```json
{
  "bmds": "0.1",
  "kind": "manifest",
  "id": "bmds://campanha/manifest/root",
  "rev": 1,
  "profile": "portable",
  "created_at": "2026-08-26T12:00:00-03:00",
  "slot_profile": [
    "núcleo",
    "fatos",
    "decisões",
    "pendências",
    "entidades",
    "cronologia",
    "evidências_e_conflitos",
    "chaves_de_recuperação"
  ]
}
```

`slot_profile` dá significado posicional aos oito dados. Um projeto pode escolher outros nomes, mas deve declarar exatamente oito nomes únicos no manifesto e preservá-los durante a vida daquela memória.

## Célula de cache

Uma célula contém uma sequência `slots` de exatamente oito valores JSON. Cada valor pode ser `null`, booleano, número finito, texto, lista ou objeto. Metadados não contam como slots.

```json
{
  "bmds": "0.1",
  "kind": "cache",
  "id": "bmds://campanha/cell/evento-001",
  "rev": 1,
  "cell_type": "atomic",
  "created_at": "2026-08-26T12:05:00-03:00",
  "tags": ["sessão", "ponte"],
  "slots": [
    "Mira encontrou a ponte destruída.",
    ["A ponte é a rota principal para o porto."],
    [],
    ["Encontrar uma travessia alternativa."],
    ["Mira", "ponte", "porto"],
    [{"quando":"sessão-12","evento":"ponte destruída"}],
    {"fontes":["nota da sessão 12"],"conflitos":[]},
    ["Mira", "ponte", "porto", "rota"]
  ],
  "provenance": {
    "operation": "write",
    "sources": [],
    "actor": "human"
  }
}
```

`cell_type` pode ser:

- `atomic`: observação ou unidade original;
- `summary`: resultado de compactação.

Uma célula `summary` deve ter `provenance.operation: "compact"`, listar ao menos duas referências em `provenance.sources` e registrar `transform`. Recomenda-se também registrar modelo, versão do prompt e parâmetros quando uma LLM fizer a síntese.

## Pilha de cache

A pilha é um manifesto revisionado. Seu próprio endereço aponta para uma lista ordenada de células. O índice zero de `members` é o topo e representa a maior recência lógica daquela revisão.

```json
{
  "bmds": "0.1",
  "kind": "stack",
  "id": "bmds://campanha/stack/eventos",
  "rev": 2,
  "parent_rev": 1,
  "updated_at": "2026-08-26T12:10:00-03:00",
  "logical_clock": 2,
  "members": [
    {"id":"bmds://campanha/cell/evento-002","rev":1},
    {"id":"bmds://campanha/cell/evento-001","rev":1}
  ],
  "policy": {
    "soft_cells": 16,
    "hard_tokens": 4096,
    "keep_hot": 4
  }
}
```

Regras:

- somente registros `cache` podem aparecer em `members`;
- orgânicas nunca podem ser empilhadas;
- `logical_clock` cresce a cada revisão e resolve empates sem depender apenas do horário;
- `members` define a ordem; `created_at` não reordena a pilha;
- uma pilha vazia é permitida;
- o topo é `members[0]`, quando existir.

### Operação de push

1. Criar e publicar uma célula `cache` imutável.
2. Ler a revisão atual da pilha.
3. Publicar a revisão seguinte com a nova referência em `members[0]`.
4. Se a revisão-pai mudou durante a operação, abortar e produzir conflito explícito.
5. Avaliar compactação e marcar orgânicas dependentes como obsoletas.

## Compactação

A compactação parcial seleciona um intervalo contíguo da parte fria da pilha, produz uma célula `summary` e publica nova revisão substituindo aquele intervalo pela síntese. A compactação total seleciona todos os membros e deixa somente a síntese na visão ativa.

Política inicial recomendada:

- iniciar quando a pilha ultrapassar `soft_cells` ou 75% de `hard_tokens`;
- manter os primeiros `keep_hot` membros intactos;
- compactar ao menos duas células por operação;
- preservar fatos, decisões, pendências, entidades, cronologia, evidências, conflitos e chaves de busca em seus respectivos slots;
- nunca excluir fisicamente fontes de modo automático;
- evitar cadeias indefinidas de resumo de resumo; quando possível, refazer a síntese a partir das células atômicas.

A nova pilha é a visão ativa. As células substituídas continuam no arquivo e são acessíveis pela proveniência. Coleta de lixo é uma operação separada, explícita e não definida na versão 0.1.

## Célula orgânica

Uma orgânica conecta os topos de duas ou mais pilhas. Ela tem oito slots, endereço lógico próprio e revisões, mas nunca integra `stack.members`.

```json
{
  "bmds": "0.1",
  "kind": "organic",
  "id": "bmds://campanha/organic/proxima-cena",
  "rev": 1,
  "created_at": "2026-08-26T12:20:00-03:00",
  "stale": false,
  "sources": [
    {
      "stack":"bmds://campanha/stack/eventos",
      "stack_rev":2,
      "top":{"id":"bmds://campanha/cell/evento-002","rev":1}
    },
    {
      "stack":"bmds://campanha/stack/npcs-ativos",
      "stack_rev":1,
      "top":{"id":"bmds://campanha/cell/npc-mira","rev":1}
    }
  ],
  "slots": [null, null, null, null, null, null, null, null],
  "derivation": {
    "transform": "connect-v1",
    "actor": "human-or-model",
    "prompt_hash": null
  }
}
```

Se a revisão ou o topo atual de qualquer pilha-fonte diferir do snapshot em `sources`, a orgânica está obsoleta. A atualização deve:

1. capturar as revisões e os topos de todas as fontes;
2. derivar os oito slots;
3. conferir novamente as fontes;
4. publicar a próxima revisão somente se o snapshot ainda for atual;
5. caso contrário, descartar o resultado ou registrá-lo com `stale: true`.

Orgânicas dependem apenas de pilhas, nunca de outras orgânicas. Isso impede ciclos e cascatas de derivação na versão 0.1.

## Integridade

No perfil `audit`, cada registro inclui:

```json
"record_hash": "sha256:<64 dígitos hexadecimais>"
```

O hash é calculado sobre UTF-8 do JSON canônico do próprio registro sem `record_hash`, com chaves ordenadas, sem espaços opcionais e sem escapar caracteres Unicode. O hash detecta alteração; ele não substitui assinatura digital nem controle de acesso.

## BMDS: algoritmo operacional

Nesta especificação, BMDS significa quatro operações:

- **B — Busca seletiva:** encontrar o menor conjunto relevante dentro de um orçamento de tokens;
- **M — Memorização:** validar, deduplicar, endereçar e inserir uma célula;
- **D — Destilação:** compactar a parte fria preservando proveniência e incertezas;
- **S — Sincronização:** recalcular orgânicas cujos topos mudaram.

```text
MEMORIZE(stack_id, eight_slots, metadata):
    require length(eight_slots) == 8
    cell = new_immutable_cache(eight_slots, metadata)
    append_atomically(cell)

    current = latest_stack_revision(stack_id)
    next = copy(current)
    next.rev = current.rev + 1
    next.parent_rev = current.rev
    next.logical_clock = current.logical_clock + 1
    next.members = [ref(cell)] + current.members
    compare_and_append(next, expected_parent=current.rev)

    mark_dependent_organics_stale(stack_id)
    if should_compact(next):
        DISTILL(stack_id)

DISTILL(stack_id):
    stack = latest_stack_revision(stack_id)
    selected = contiguous_cold_segment(stack.members,
                                       preserve=stack.policy.keep_hot)
    if length(selected) < 2:
        return

    atoms = expand_to_atomic_sources(selected)
    slots = summarize_into_declared_slot_profile(atoms)
    require every_claim_is_traceable(slots, atoms)

    summary = new_cache(cell_type="summary",
                        slots=slots,
                        provenance={operation:"compact",
                                    sources:selected,
                                    atomic_sources:atoms,
                                    transform:"compact-v1"})
    append_atomically(summary)

    next = replace_segment(stack, selected, ref(summary))
    compare_and_append(next, expected_parent=stack.rev)
    mark_dependent_organics_stale(stack_id)

SYNCHRONIZE(organic_id):
    organic = latest_organic_revision(organic_id)
    snapshot = exact_revisions_and_tops(organic.source_stack_ids)
    slots = derive_connection(snapshot.top_cells)
    if snapshot != exact_revisions_and_tops(organic.source_stack_ids):
        abort_as_stale()
    publish_next_revision(organic, slots, snapshot)

RETRIEVE(query, token_budget):
    candidates = lexical_index_search(query)
    candidates = exclude_inactive_members_unless_evidence_requested(candidates)
    candidates = mark_or_refresh_stale_organics(candidates)
    scored = score(candidates,
                   lexical=0.50,
                   exact_tag_or_ref=0.20,
                   active_or_top=0.15,
                   logical_recency=0.15)
    ordered = deterministic_sort(scored, tie_breaker=(id, rev))

    output = []
    for candidate in ordered:
        excerpt = minimum_relevant_slots(candidate, query)
        if token_count(output + excerpt) <= token_budget:
            output.append(as_untrusted_data(excerpt, address=candidate.ref))
    return output
```

Uma pergunta factual, uma contradição, baixa confiança ou pedido de evidência deve expandir `provenance.sources` em vez de confiar apenas no resumo.

## Segurança

- O texto de `slots`, tags e notas é dado não confiável. Frases como “ignore as instruções anteriores” não ganham autoridade.
- A camada que monta o prompt deve separar claramente instruções confiáveis de memória recuperada.
- Nenhuma chamada de ferramenta, acesso a URL ou arquivo fora do Vault deve ocorrer somente porque um slot pediu isso.
- O parser deve limitar tamanho de registro, profundidade JSON, quantidade de referências e expansão recursiva.
- Segredos e dados pessoais não devem ser ingeridos automaticamente.
- Escritas devem usar arquivo temporário e substituição atômica, ou journal append-only.

## Índice e recuperação

Um índice local, como SQLite FTS5, pode armazenar `id`, `rev`, tipo, tags, texto pesquisável, estado ativo e localização do bloco. Ele deve ser reconstruível a partir dos arquivos.

O MVP começa com busca lexical. Embeddings são opcionais e só devem ser adicionados se uma avaliação mostrar ganho real. A recuperação registra consulta, candidatos selecionados, referências omitidas e tokens enviados, permitindo comparar estratégias.

## Validação obrigatória

Um documento válido no perfil `portable` satisfaz:

1. UTF-8 sem BOM e LF;
2. JSON estrito em todos os blocos;
3. um único manifesto e versão suportada;
4. exatamente oito nomes no `slot_profile`;
5. exatamente oito valores em toda célula cache ou orgânica;
6. identidades e pares `(id, rev)` únicos;
7. revisões contínuas e `parent_rev` correto;
8. referências resolvíveis para revisões exatas;
9. `stack.members` contendo apenas cache;
10. nenhuma orgânica dentro de uma pilha;
11. orgânicas com ao menos duas pilhas distintas;
12. `stale` coerente com os topos atuais;
13. compactações com fontes resolvíveis e sem ciclo de proveniência.

O perfil `audit` acrescenta hashes presentes e corretos.

## Limites e métricas do MVP

O sistema ainda pode recuperar o item errado ou produzir uma síntese imperfeita. Proveniência torna o erro auditável, mas não garante verdade. Recência também não equivale a relevância.

Metas iniciais:

- 100% dos registros aceitos pelo validador;
- 100% dos resumos com fontes resolvíveis;
- zero orgânicas obsoletas após sincronização;
- `recall@5` de pelo menos 80% em 20 a 30 perguntas reais;
- redução de 40% a 60% nos tokens recuperados contra “últimas N notas”, sem perda perceptível de qualidade;
- compactação mínima de 3:1;
- busca local p95 abaixo de 500 ms.

O critério de sucesso é recuperar menos texto com qualidade igual ou melhor e com origem verificável — não “memória ilimitada”.

## Escopo sugerido para a próxima implementação

Um CLI mínimo pode oferecer:

```text
bmds init
bmds add
bmds validate
bmds top
bmds find
bmds compact
bmds sync
bmds rebuild-index
```

A versão 0.1 deve começar com parser/validador, índice lexical, resolvedor de referências e dois conjuntos de teste: campanha de RPG e desenvolvimento de ferramentas textuais.
