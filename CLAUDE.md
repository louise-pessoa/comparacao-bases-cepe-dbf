# Instruções para o Claude neste repositório

## Branches

- Toda branch criada para um trabalho tem um nome ligado à tarefa ou à funcionalidade, no formato
  `tipo/descricao-curta`, em português e minúsculas, com hífens. Por exemplo:
  `correcao/download-acervo-rede-e-ocr`, `melhoria/download-automatico-pendentes-e-aviso-manual` ou
  `limpeza/ferramentas-sem-uso`.
  - Tipos: `correcao` (bug), `melhoria` (funcionalidade nova ou mudança de comportamento), `limpeza`
    (remoção ou reorganização sem mudar comportamento), `docs` (só documentação).
- Nome gerado automaticamente pela sessão (como `louise-pessoa/exciting-noether-sdqr3p` ou
  `claude/...`) não é usado. Antes do primeiro push, crie a branch com o nome da tarefa e envie
  para ela. A dona do repositório autoriza de forma permanente o push para essa branch, no lugar da
  branch sugerida pela sessão.
- Não faça push direto para `main`.

## Segurança

- Siga boas práticas de segurança em infraestrutura e em código: nada de segredos (token, senha,
  `.env`) em commit, log ou mensagem; menor permissão possível; entrada externa tratada como não
  confiável.
