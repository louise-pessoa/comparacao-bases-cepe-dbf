"""Ferramenta auxiliar: notificação no GitHub das execuções do Agendador (o download automático
do lote histórico e a rotina diária), para acompanhá-las de longe (pelo celular), sem acesso ao PC
da automação.

Em que etapa entra: em volta do `lote_historico --automatico` (etapa 1) e da `rotina_diaria`
(etapas 1 a 5). Nunca muda o que elas fazem: falha ao notificar vira aviso no log, e a execução segue.

Recebe: o .env (NOTIFICACAO_GITHUB_TOKEN, NOTIFICACAO_GITHUB_REPOSITORIO, NOTIFICACAO_GITHUB_ISSUE e
NOTIFICACAO_GITHUB_ISSUE_ROTINA; HTTPS_PROXY e SSL_ESTRITO, os mesmos da captura). Devolve:
comentários numa issue fixa do repositório, uma para cada assunto (DOWNLOAD, ROTINA), e o título
dela atualizado:
  - ao começar: "⏳ Começou ..." com o que a execução vai fazer;
  - ao terminar: "✅ Terminou sem falha" ou "❌ Terminou com falha" (também "❌ Interrompido",
    "❌ Não começou", com o .env recusado, por exemplo, e "❌ A rodada anterior não terminou"),
    com o resumo e os avisos e erros;
  - o título da issue mostra o último estado ("Rotina diária — ✅ ok em 11/12 22:05"), que
    aparece na lista de issues sem abrir nada.

Decisões (11/12/2026):
  - uma issue por assunto, aberta para sempre, em vez de uma por execução: o histórico fica num
    lugar, o título de cada uma mostra o estado dela, e as duas podem ser fixadas (Pin);
  - o GitHub não notifica a pessoa do que ela mesma fez, e o token é dela: os comentários daqui
    não chegam como notificação. Para a falha chegar, o workflow .github/workflows/aviso-de-falha.yml
    responde a todo comentário que começa com "❌" nessa issue como github-actions, e o comentário
    de outra conta notifica quem acompanha a issue (quem a criou acompanha);
  - o token é fine-grained, só deste repositório e só com "Issues: Read and write": vazado, não
    dá acesso ao código nem à base. Fica só no .env;
  - a execução sem nada a fazer (a fila do download acabou, a rotina está desligada) só atualiza
    o título, sem comentário (todo dia, para sempre, seria ruído);
  - a execução que nem chega a rodar fica sem notificação daqui (PC desligado, tarefa do
    Agendador desativada, token vencido): o workflow .github/workflows/vigia-das-notificacoes.yml
    (ferramentas/vigia_das_notificacoes.py) confere de hora em hora se o título de cada issue
    mudou depois do último horário do Agendador e, se não mudou, comenta como github-actions
    (14/12/2026). Por isso todo título leva a data e a hora da última execução;
  - textos longos são cortados (limite do GitHub: 65536 caracteres por comentário), e um endereço
    com usuário e senha (proxy) perde a senha antes de sair do PC.

Uso (da raiz do repositório):
    python -m ferramentas.notificacao_github --criar-issue [--rotina]  # cria a issue e mostra o número
    python -m ferramentas.notificacao_github --testar [--rotina]       # comenta um teste (com ❌) nela
Sem --rotina, a issue do download automático; com --rotina, a da rotina diária.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import socket
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from dbf_cepe import captura, proxy, saida
from dbf_cepe.config import (
    Configuracao,
    ConfiguracaoGithub,
    ErroConfiguracao,
    carregar_configuracao,
    configuracao_para_avisar,
)

log = logging.getLogger("pipeline")

API = "https://api.github.com"
MARCA_DE_FALHA = "❌"  # o workflow aviso-de-falha.yml reage a comentário que começa com ela
LIMITE_DO_COMENTARIO = 60000
TIMEOUT_S = 20
# Esquema com tamanho limitado: com `\w+` a busca era quadrática num texto longo sem "://".
_CREDENCIAIS_EM_URL = re.compile(r"\b([A-Za-z][A-Za-z0-9+.-]{0,15}://)[^/\s:@]{1,256}:[^/\s@]{1,256}@")

# (método, caminho da API, corpo) -> resposta já decodificada
Enviar = Callable[[str, str, dict[str, Any]], dict[str, Any]]


class ErroNotificacao(Exception):
    pass


@dataclass(frozen=True)
class Assunto:
    """O que é notificado e em que issue. O título é o começo do título da issue, e é por ele que o
    workflow aviso-de-falha.yml reconhece as issues de notificação."""
    titulo: str
    campo: str  # atributo de ConfiguracaoGithub com o número da issue
    variavel: str  # a variável do .env com o mesmo número
    opcao: str  # a opção deste comando para o assunto ("" ou " --rotina")
    nome: str  # "o download automático"
    descricao: str  # o texto da issue, na criação

    def issue(self, github: ConfiguracaoGithub) -> int | None:
        return getattr(github, self.campo)


_RODAPE = """
- ⏳ começou; ✅ terminou sem falha; ❌ terminou com falha, foi interrompida ou a anterior não terminou.
- O título mostra o último estado.
- Comentário com ❌ recebe uma resposta do github-actions (workflow `aviso-de-falha.yml`): é ela que \
chega como notificação no celular e no e-mail.

- O workflow `vigia-das-notificacoes.yml` confere de hora em hora se o título mudou depois do último \
horário do Agendador; se não mudou (PC desligado, tarefa desativada, token vencido), comenta aqui \
"⏰ Sem notícia".

Não feche esta issue enquanto a automação roda: cada execução a reabre. Para desligar, apague \
`NOTIFICACAO_GITHUB_TOKEN` do `.env` e depois feche a issue (o vigia só confere as issues abertas)."""

DOWNLOAD = Assunto(
    titulo="Download automático do histórico", campo="issue", variavel="NOTIFICACAO_GITHUB_ISSUE", opcao="",
    nome="o download automático",
    descricao="""Cada rodada do download automático do lote histórico (`python -m ferramentas.lote_historico \
--automatico`, pelo Agendador do Windows) comenta aqui quando começa e quando termina. O detalhe de cada \
rodada fica em `logs\\pipeline.log`, no PC da automação.
""" + _RODAPE,
)
ROTINA = Assunto(
    titulo="Rotina diária", campo="issue_rotina", variavel="NOTIFICACAO_GITHUB_ISSUE_ROTINA", opcao=" --rotina",
    nome="a rotina diária",
    descricao="""Cada execução da rotina diária (`python -m ferramentas.rotina_diaria`, pelo Agendador do \
Windows, de terça a sábado às 22h) comenta aqui quando começa e quando termina: os meses rodados, o que foi \
gravado na base, o que ficou para o `--conferir` e onde parou. O detalhe fica em `logs\\rotina_diaria.log` e \
`logs\\pipeline.log`, no PC da automação. Enquanto a rotina está desligada (`ROTINA_DIARIA_ATIVA=nao`), só o \
título muda.
""" + _RODAPE,
)
ASSUNTOS = (DOWNLOAD, ROTINA)
TITULO = DOWNLOAD.titulo


def _agora() -> datetime:
    return datetime.now()


def limpar(texto: str) -> str:
    """Tira usuário e senha de endereços (http://u:s@host -> http://host) e corta o texto longo."""
    texto = _CREDENCIAIS_EM_URL.sub(r"\1", texto)
    if len(texto) > LIMITE_DO_COMENTARIO:
        texto = texto[:LIMITE_DO_COMENTARIO] + "\n\n(cortado: o resto está no logs\\pipeline.log)"
    return texto


def enviar_pela_rede(cfg: Configuracao, github: ConfiguracaoGithub) -> Enviar:
    """Chamadas à API do GitHub pelo mesmo proxy e política TLS da captura."""
    endereco = proxy.resolver_proxy(cfg.proxy_https, API) if cfg.proxy_https else None
    opener = captura.criar_opener(endereco, cfg.ssl_estrito)

    def enviar(metodo: str, caminho: str, corpo: dict[str, Any]) -> dict[str, Any]:
        pedido = urllib.request.Request(
            API + caminho, data=json.dumps(corpo).encode("utf-8"), method=metodo,
            headers={
                "Authorization": f"Bearer {github.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Content-Type": "application/json",
                "User-Agent": "dbf-cepe-notificacao",
            },
        )
        try:
            with opener.open(pedido, timeout=TIMEOUT_S) as resposta:
                return json.loads(resposta.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as erro:
            detalhe = erro.read().decode("utf-8", "replace")[:300]
            dica = {401: " (token inválido ou vencido)",
                    403: " (o token não tem a permissão Issues: Read and write neste repositório)",
                    404: " (repositório ou issue não encontrados, ou o token não dá acesso a eles)"}
            raise ErroNotificacao(f"GitHub respondeu {erro.code}{dica.get(erro.code, '')}: {detalhe}") from erro
        except (urllib.error.URLError, OSError, ValueError) as erro:
            raise ErroNotificacao(f"sem resposta do GitHub: {erro}") from erro

    return enviar


class Notificador:
    """Os avisos de uma execução. Desligado (sem token ou sem a issue do assunto no .env), não faz
    nada; ligado, um erro ao notificar vira aviso no log e não interrompe nada."""

    def __init__(self, cfg: Configuracao, assunto: Assunto = DOWNLOAD, enviar: Enviar | None = None):
        self.github = cfg.github
        self.assunto = assunto
        self.issue = assunto.issue(self.github) if self.github is not None else None
        self.ativo = self.issue is not None
        self._enviar = enviar
        self._cfg = cfg
        self.inicio: datetime | None = None
        self.falhou_ao_notificar = False
        if self.github is not None and self.issue is None:
            saida.aviso(log, "Notificação no GitHub sem issue (%s vazio): crie com "
                        "python -m ferramentas.notificacao_github --criar-issue%s", assunto.variavel, assunto.opcao)

    def _chamar(self, metodo: str, caminho: str, corpo: dict[str, Any]) -> None:
        if not self.ativo or self.falhou_ao_notificar:
            return
        assert self.github is not None
        try:
            if self._enviar is None:
                self._enviar = enviar_pela_rede(self._cfg, self.github)
            self._enviar(metodo, f"/repos/{self.github.repositorio}/issues/{self.issue}{caminho}", corpo)
        except Exception as erro:  # a notificação nunca derruba a execução
            self.falhou_ao_notificar = True  # uma vez por rodada: a rede deve estar fora
            saida.aviso(log, "Notificação no GitHub não enviada: %s", limpar(str(erro)))

    def _comentar(self, texto: str) -> None:
        self._chamar("POST", "/comments", {"body": limpar(texto)})

    def _titulo(self, estado: str) -> None:
        self._chamar("PATCH", "", {"title": f"{self.assunto.titulo} — {estado}", "state": "open"})

    def comecou(self, detalhes: str, rodada_anterior_morta: str = "") -> None:
        """`detalhes`: o que a execução vai fazer (os meses). `rodada_anterior_morta`: a trava de
        uma execução anterior que não terminou, se houver."""
        self.inicio = _agora()
        if rodada_anterior_morta:
            self._comentar(f"{MARCA_DE_FALHA} **A rodada anterior não terminou** (a trava dela, {rodada_anterior_morta}, "
                           "ficou para trás: PC desligado no meio ou parada pelo limite do Agendador). "
                           "O que ela não terminou é feito de novo.")
        self._titulo(f"⏳ em andamento desde {self.inicio:%d/%m %H:%M}")
        self._comentar(f"⏳ **Começou** {self.assunto.nome} — {self.inicio:%d/%m/%Y %H:%M} "
                       f"({socket.gethostname()})\n\n{detalhes}")

    def nada_a_fazer(self, estado: str) -> None:
        """Só o título ("✅ nada a baixar", "⏸ desligada"), com a hora: a execução rodou e não tinha o que fazer."""
        self._titulo(f"{estado} (conferido em {_agora():%d/%m %H:%M})")

    def terminou(self, ok: bool, linhas: list[str], interrompido: str = "") -> None:
        fim = _agora()
        duracao = f" ({_duracao(fim - self.inicio)})" if self.inicio else ""
        if interrompido and self.inicio is None:  # parou antes do comecou(): .env, fila, pastas...
            cabecalho, estado = f"{MARCA_DE_FALHA} **Não começou**: {interrompido}", f"❌ NÃO COMEÇOU em {fim:%d/%m %H:%M}"
        elif interrompido:
            cabecalho, estado = f"{MARCA_DE_FALHA} **Interrompido**: {interrompido}", f"❌ INTERROMPIDO em {fim:%d/%m %H:%M}"
        elif ok:
            cabecalho, estado = "✅ **Terminou sem falha**", f"✅ ok em {fim:%d/%m %H:%M}"
        else:
            cabecalho, estado = f"{MARCA_DE_FALHA} **Terminou com falha**", f"❌ FALHA em {fim:%d/%m %H:%M}"
        corpo = f"{cabecalho} — {fim:%d/%m/%Y %H:%M}{duracao}"
        if linhas:
            corpo += "\n\n```text\n" + "\n".join(linhas).replace("```", "'''") + "\n```"
        self._comentar(corpo)
        self._titulo(estado)


def avisar_que_nao_comecou(assunto: Assunto, motivo: str) -> None:
    """Para o erro de antes do Notificador existir, sobretudo o .env que `carregar_configuracao`
    recusou: comenta "❌ Não começou" com o que der para ler do .env (ver `configuracao_para_avisar`).
    Sem token válido no .env, não há como avisar daqui: o workflow vigia-das-notificacoes.yml
    percebe pela issue parada."""
    Notificador(configuracao_para_avisar(), assunto).terminou(False, [], interrompido=motivo)


def _duracao(delta: Any) -> str:
    minutos = int(delta.total_seconds() // 60)
    return f"{minutos // 60}h{minutos % 60:02d}" if minutos >= 60 else f"{minutos} min"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    acao = parser.add_mutually_exclusive_group(required=True)
    acao.add_argument("--criar-issue", action="store_true", help="cria a issue das notificações e mostra o número")
    acao.add_argument("--testar", action="store_true",
                      help="comenta um teste na issue do .env, com a marca de falha: o workflow responde e notifica")
    parser.add_argument("--rotina", action="store_true",
                        help="a issue da rotina diária (sem isto, a do download automático do lote histórico)")
    args = parser.parse_args(argv)
    assunto = ROTINA if args.rotina else DOWNLOAD
    try:
        cfg = carregar_configuracao()
    except ErroConfiguracao as erro:
        saida.imprimir_erro(str(erro))
        return 2
    github = cfg.github
    if github is None:
        saida.imprimir_erro("NOTIFICACAO_GITHUB_TOKEN está vazio no .env (veja docs/uso.md, \"Notificação no GitHub\").")
        return 2
    enviar = enviar_pela_rede(cfg, github)
    try:
        numero = assunto.issue(github)
        if args.criar_issue:
            if numero is not None:
                saida.imprimir_aviso(f"o .env já aponta para a issue {numero}; criando outra assim mesmo.")
            issue = enviar("POST", f"/repos/{github.repositorio}/issues",
                           {"title": assunto.titulo, "body": assunto.descricao})
            print(f"Issue criada: {issue.get('html_url')}")
            print(f"Ponha no .env:  {assunto.variavel}={issue.get('number')}")
            print("Depois, fixe a issue (Pin issue) e teste com: "
                  f"python -m ferramentas.notificacao_github --testar{assunto.opcao}")
            return 0
        if numero is None:
            saida.imprimir_erro(f"{assunto.variavel} está vazio: rode antes o --criar-issue{assunto.opcao}.")
            return 2
        resposta = enviar("POST", f"/repos/{github.repositorio}/issues/{numero}/comments",
                          {"body": f"{MARCA_DE_FALHA} 🧪 **Teste da notificação** de {assunto.nome} "
                                   "(não é uma falha de verdade) — "
                                   f"{_agora():%d/%m/%Y %H:%M} ({socket.gethostname()})"})
        print(f"Comentário de teste enviado: {resposta.get('html_url')}")
        print("Em até 1 ou 2 minutos, o github-actions responde na issue e a notificação chega no celular e no "
              "e-mail. Se não chegar: o workflow aviso-de-falha.yml já está na main? (aba Actions do repositório)")
        return 0
    except ErroNotificacao as erro:
        saida.imprimir_erro(limpar(str(erro)))
        return 1


if __name__ == "__main__":
    sys.exit(main())
