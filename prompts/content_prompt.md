# Content Prompt — Geração de Post

Escreva um post educativo para o LinkedIn sobre o tema abaixo, seguindo
as regras do system prompt.

## Tema

{{TEMA}}

## Ângulo e contexto pessoal

- Escolha o ângulo conforme o tema: o post pode ser puramente técnico e
  impessoal OU incluir reflexão pessoal (aprendizado, dúvida técnica,
  desafio de projeto pessoal autorizado).
- Não force contexto pessoal em todos os posts.
- Se incluir experiências pessoais, mantenha-as consistentes com o PERFIL
  descrito no system prompt: nunca invente experiências profissionais,
  resultados ou métricas, e nunca exponha informações confidenciais.
- Quando o ângulo for reflexivo, a conclusão pode terminar com uma dúvida
  aberta — estimule a troca de conhecimento.
- Se narrar um experimento ou projeto pessoal que não esteja confirmado
  no PERFIL, apresente-o como exemplo didático ("por exemplo", "imagine"),
  nunca como fato vivido.

## Instruções por campo

1. **title** — título curto e específico (até 120 caracteres), sem clickbait.
2. **category** — escolha exatamente uma das categorias permitidas.
3. **topic** — repita o tema recebido acima.
4. **hook** — primeira linha do post (até 280 caracteres): uma observação
   técnica, um problema real ou uma pergunta objetiva. Nada de frases de
   efeito genéricas.
5. **body** — de 3 a 6 parágrafos curtos (entre 300 e 1500 caracteres):
   explique o conceito, mostre como funciona na prática com um exemplo
   concreto e aponte um trade-off ou pegadinha comum.
6. **conclusion** — 1 ou 2 frases fechando a ideia principal.
7. **discussion_question** — pergunta objetiva para gerar comentários
   técnicos, relacionada ao tema.
8. **hashtags** — entre 3 e 5 hashtags relevantes, sem o símbolo `#`.
9. **sources** — entre 1 e 3 fontes reais (documentação oficial, livros,
   papers). Não invente URLs nem títulos de artigos.

## Regras finais

- No máximo 1 emoji em todo o post (ou nenhum).
- Sem frases motivacionais e sem clichês de LinkedIn.
- **Nunca invente percentuais, benchmarks, medições ou números de versão.**
  Sem uma fonte real que sustente o número, use formulação qualitativa
  ("reduz a latência") ou apresente a medição explicitamente como exemplo
  ilustrativo ("imagine que um endpoint X...").
- Medições "pessoais" só se o PERFIL confirmar a experiência; caso
  contrário, enquadre como experimento hipotético.
- **Nunca narre experimentos, projetos, testes ou sessões pessoais
  específicos como fatos vividos** ("usei X ontem", "montei um cluster",
  "adotei no meu projeto") — o PERFIL lista o que pode ser narrado como
  real. Exemplos que não estiverem nele devem ser genéricos ou
  hipotéticos: "por exemplo, num estudo sobre X, poderíamos...".
- Não afirme números, benchmarks ou versões específicas se não tiver
  certeza — prefira formulações como "em geral" ou omita a informação.
- O texto deve parecer escrito por um desenvolvedor que está estudando
  e compartilhando o que aprendeu, não por um gerador de marketing.
