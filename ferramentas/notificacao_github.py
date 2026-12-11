"""Ferramenta auxiliar: notificação no GitHub do download automático do lote histórico, para
acompanhar as rodadas do Agendador de longe (pelo celular), sem acesso ao PC da automação.

Em que etapa entra: só na 1 (captura), em volta do `lote_historico --automatico`. Nunca muda o
download: falha ao notificar vira aviso no log, e a rodada segue.

Recebe: o .env (NOTIFICACAO_GITHUB_TOKEN, NOTIFICACAO_GITHUB_REPOSITORIO, NOTIFICACAO_GITHUB_ISSUE;
HTTPS_PROXY e SSL_ESTRITO, os mesmos da captura). Devolve: comentários numa issue fixa do
repositório e o título dela atualizado:
  - ao começar: "⏳ Começou ..." com os meses da rodada;
  - ao terminar: "✅ Terminou sem falha" ou "❌ Terminou com falha" (também "❌ Interrompido" e
    "❌ A rodada anterior não terminou"), com o resumo e os avisos e erros da rodada;
  - o título da issue mostra o último estado ("Download automático do histórico — ✅ 11/12 07:58"),
    que aparece na lista de issues sem abrir nada.

Decisões (11/12/2026):
  - uma issue só, aberta para sempre, em vez de uma por rodada: o histórico fica num lugar, e a
    issue pode ser fixada (Pin) no repositório;
  - o GitHub não notifica a pessoa do que ela mesma fez, e o token é dela: os comentários daqui
    não chegam como notificação. Para a falha chegar, o workflow .github/workflows/aviso-download.yml
    responde a todo comentário que começa com "❌" nessa issue como github-actions, e o comentário
    de outra conta notifica quem acompanha a issue (quem a criou acompanha);
  - o token é fine-grained, só deste repositório e só com "Issues: Read and write": vazado, não
    dá acesso ao código nem à base. Fica só no .env;
  - a rodada sem nada a baixar (a fila acabou) só atualiza o título, sem comentário (duas vezes
    por dia, para sempre, seria ruído);
  - textos longos são cortados (limite do GitHub: 65536 caracteres por comentário), e um endereço
    com usuário e senha (proxy) perde a senha antes de sair do PC.

Uso (da raiz do repositório):
    python -m ferramentas.notificacao_github --criar-issue   # cria a issue e mostra o número para o .env
    python -m ferramentas.notificacao_github --testar        # comenta um teste (com ❌) na issue do .env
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
from datetime import datetime
from typing import Any, Callable

from dbf_cepe import captura, proxy, saida
from dbf_cepe.config import Configuracao, ConfiguracaoGithub, ErroConfiguracao, carregar_configuracao

log = logging.getLogger("pipeline")

API = "https://api.github.com"
TITULO = "Download automático do histórico"
MARCA_DE_FALHA = "❌"  # o workflow aviso-download.yml reage a comentário que começa com ela
LIMITE_DO_COMENTARIO = 60000
TIMEOUT_S = 20
# Esquema com tamanho limitado: com `\w+` a busca era quadrática num texto longo sem "://".
_CREDENCIAIS_EM_URL = re.compile(r"\b([A-Za-z][A-Za-z0-9+.-]{0,15}://)[^/\s:@]{1,256}:[^/\s@]{1,256}@")

# (método, caminho da API, corpo) -> resposta já decodificada
Enviar = Callable[[str, str, dict[str, Any]], dict[str, Any]]


class ErroNotificacao(Exception):
    pass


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
    """Os avisos de uma rodada. Desligado (sem token ou sem issue no .env), não faz nada; ligado,
    um erro ao notificar vira aviso no log e não interrompe nada."""

    def __init__(self, cfg: Configuracao, enviar: Enviar | None = None):
        self.github = cfg.github
        self.ativo = self.github is not None and self.github.issue is not None
        self._enviar = enviar
        self._cfg = cfg
        self.inicio: datetime | None = None
        self.falhou_ao_notificar = False
        if self.github is not None and self.github.issue is None:
            saida.aviso(log, "Notificação no GitHub sem issue (NOTIFICACAO_GITHUB_ISSUE vazio): crie com "
                        "python -m ferramentas.notificacao_github --criar-issue")

    def _chamar(self, metodo: str, caminho: str, corpo: dict[str, Any]) -> None:
        if not self.ativo or self.falhou_ao_notificar:
            return
        assert self.github is not None
        try:
            if self._enviar is None:
                self._enviar = enviar_pela_rede(self._cfg, self.github)
            self._enviar(metodo, f"/repos/{self.github.repositorio}/issues/{self.github.issue}{caminho}", corpo)
        except Exception as erro:  # a notificação nunca derruba o download
            self.falhou_ao_notificar = True  # uma vez por rodada: a rede deve estar fora
            saida.aviso(log, "Notificação no GitHub não enviada: %s", limpar(str(erro)))

    def _comentar(self, texto: str) -> None:
        self._chamar("POST", "/comments", {"body": limpar(texto)})

    def _titulo(self, estado: str) -> None:
        self._chamar("PATCH", "", {"title": f"{TITULO} — {estado}", "state": "open"})

    def comecou(self, meses: list[str], progresso: str, rodada_anterior_morta: str = "") -> None:
        self.inicio = _agora()
        if rodada_anterior_morta:
            self._comentar(f"{MARCA_DE_FALHA} **A rodada anterior não terminou** (a trava dela, {rodada_anterior_morta}, "
                           "ficou para trás: PC desligado no meio ou parada pelo limite do Agendador). "
                           "Os meses dela voltam para a fila.")
        self._titulo(f"⏳ baixando desde {self.inicio:%d/%m %H:%M}")
        self._comentar(f"⏳ **Começou** o download automático — {self.inicio:%d/%m/%Y %H:%M} ({socket.gethostname()})\n\n"
                       f"Meses desta rodada: {', '.join(meses)}\n{progresso}")

    def nada_a_baixar(self) -> None:
        self._titulo(f"✅ nada a baixar (conferido em {_agora():%d/%m %H:%M})")

    def terminou(self, ok: bool, linhas: list[str], interrompido: str = "") -> None:
        fim = _agora()
        duracao = f" ({_duracao(fim - self.inicio)})" if self.inicio else ""
        if interrompido:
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


def _duracao(delta: Any) -> str:
    minutos = int(delta.total_seconds() // 60)
    return f"{minutos // 60}h{minutos % 60:02d}" if minutos >= 60 else f"{minutos} min"


TEXTO_DA_ISSUE = """Cada rodada do download automático do lote histórico (`python -m ferramentas.lote_historico \
--automatico`, pelo Agendador do Windows) comenta aqui quando começa e quando termina.

- ⏳ começou; ✅ terminou sem falha; ❌ terminou com falha, foi interrompida ou a anterior não terminou.
- O título mostra o último estado.
- Comentário com ❌ recebe uma resposta do github-actions (workflow `aviso-download.yml`): é ela que \
chega como notificação no celular e no e-mail.
- O detalhe de cada rodada fica em `logs\\pipeline.log`, no PC da automação.

Não feche esta issue: cada rodada a reabre. Para desligar, apague `NOTIFICACAO_GITHUB_TOKEN` do `.env`."""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    acao = parser.add_mutually_exclusive_group(required=True)
    acao.add_argument("--criar-issue", action="store_true", help="cria a issue das notificações e mostra o número")
    acao.add_argument("--testar", action="store_true",
                      help="comenta um teste na issue do .env, com a marca de falha: o workflow responde e notifica")
    args = parser.parse_args(argv)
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
        if args.criar_issue:
            if github.issue is not None:
                saida.imprimir_aviso(f"o .env já aponta para a issue {github.issue}; criando outra assim mesmo.")
            issue = enviar("POST", f"/repos/{github.repositorio}/issues", {"title": TITULO, "body": TEXTO_DA_ISSUE})
            print(f"Issue criada: {issue.get('html_url')}")
            print(f"Ponha no .env:  NOTIFICACAO_GITHUB_ISSUE={issue.get('number')}")
            print("Depois, fixe a issue (Pin issue) e teste com: python -m ferramentas.notificacao_github --testar")
            return 0
        if github.issue is None:
            saida.imprimir_erro("NOTIFICACAO_GITHUB_ISSUE está vazio: rode antes o --criar-issue.")
            return 2
        resposta = enviar("POST", f"/repos/{github.repositorio}/issues/{github.issue}/comments",
                          {"body": f"{MARCA_DE_FALHA} 🧪 **Teste da notificação** (não é uma falha de verdade) — "
                                   f"{_agora():%d/%m/%Y %H:%M} ({socket.gethostname()})"})
        print(f"Comentário de teste enviado: {resposta.get('html_url')}")
        print("Em até 1 ou 2 minutos, o github-actions responde na issue e a notificação chega no celular e no "
              "e-mail. Se não chegar: o workflow aviso-download.yml já está na main? (aba Actions do repositório)")
        return 0
    except ErroNotificacao as erro:
        saida.imprimir_erro(limpar(str(erro)))
        return 1


if __name__ == "__main__":
    sys.exit(main())
