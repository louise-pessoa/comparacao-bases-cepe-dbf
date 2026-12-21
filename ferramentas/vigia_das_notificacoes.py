"""Ferramenta auxiliar: o vigia das issues de notificação. Roda no GitHub Actions (workflow
.github/workflows/vigia-das-notificacoes.yml), de hora em hora, e não no PC da automação.

Em que etapa entra: nenhuma; vigia o download automático do lote histórico e a rotina diária de
fora do PC. As duas comentam na issue delas quando começam e quando terminam
(ferramentas/notificacao_github.py), mas a execução que nem chega a rodar (PC desligado ou sem rede,
tarefa do Agendador desativada, token do .env vencido, rodada travada) não comenta nada: este vigia
percebe pela issue parada.

Recebe: GH_TOKEN (o token do próprio workflow) e REPOSITORIO (dono/nome), do ambiente. Devolve: um
comentário "⏰ Sem notícia" (como github-actions: notifica quem acompanha a issue) na issue cujo
título não mudou desde o último horário do Agendador, e o resumo no log do workflow.

Decisões (14/12/2026):
  - o sinal de vida é a data e a hora no fim do título ("— ✅ ok em 14/12 19:42"), que só o PC muda
    (toda execução muda, também a sem nada a fazer). O `updated_at` da issue não serve: o próprio
    comentário do vigia o atualiza;
  - a execução prevista é o último horário do Agendador com mais de TOLERANCIA de atraso (o PC pode
    estar ocupado, e o GitHub atrasa o cron): passou disso sem o título mudar, avisa;
  - os horários são os padrões de agendar_download_historico.ps1 e agendar_rotina.ps1, no horário de
    Recife (sem horário de verão). Mudou lá, mude em AGENDAS;
  - execução em andamento (título "⏳ em andamento desde dd/mm HH:MM", decisão de 19/12/2026): está
    viva até o limite de tempo que o Agendador dá à tarefa (`limite`, o -ExecutionTimeLimit do
    script) mais a TOLERANCIA; o horário seguinte que cai no meio dela não conta. A tarefa tem
    IgnoreNew: com uma execução rodando, o Windows descarta o horário seguinte sem rodar nada, e o
    título fica parado. Acontecia com a rodada iniciada à mão à tarde (Start-ScheduledTask às 13:58
    de 18/12/2026, com OCR até umas 23h): o horário das 19:30 foi descartado e o vigia avisou "Sem
    notícia" às 21:43, com a rodada rodando. Passado o limite, o Agendador já a matou: avisa;
  - um aviso por vez: com um aviso do vigia há menos de REPETIR, não comenta de novo (avisa todo dia
    enquanto a issue continuar parada, não de hora em hora);
  - só as issues abertas: para desligar o vigia de uma, feche a issue (cada execução do PC a reabre);
  - só a biblioteca padrão do Python: o workflow não instala nada.

Uso: python ferramentas/vigia_das_notificacoes.py (com GH_TOKEN e REPOSITORIO no ambiente).
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable

FUSO = timezone(timedelta(hours=-3), "Recife")  # o do PC da automação; Recife não tem horário de verão
TOLERANCIA = timedelta(hours=2)
FOLGA_DO_RELOGIO = timedelta(minutes=10)  # o relógio do PC pode estar um pouco adiantado ou atrasado
REPETIR = timedelta(hours=24)
MARCA = "⏰ **Sem notícia**"
API = "https://api.github.com"

# (método, caminho com a query, corpo ou None) -> resposta decodificada
Chamar = Callable[[str, str, dict[str, Any] | None], Any]


@dataclass(frozen=True)
class Agenda:
    titulo: str  # o começo do título da issue (Assunto.titulo em notificacao_github.py)
    nome: str
    horarios: tuple[time, ...]
    dias: frozenset[int]  # datetime.weekday(): 0 = segunda
    quando: str
    script: str  # o que registra a tarefa no Agendador
    limite: timedelta  # o -ExecutionTimeLimit da tarefa nesse script
    opcao: str  # a do notificacao_github para esta issue ("" ou " --rotina")


TODO_DIA = frozenset(range(7))
AGENDAS = (
    Agenda("Download automático do histórico", "o download automático", (time(7, 30), time(19, 30)), TODO_DIA,
           "todo dia às 07:30 e às 19:30", "agendar_download_historico.ps1", timedelta(hours=11), ""),
    Agenda("Rotina diária", "a rotina diária", (time(22, 0),), frozenset({1, 2, 3, 4, 5}),
           "de terça a sábado às 22:00", "agendar_rotina.ps1", timedelta(hours=4), " --rotina"),
)

_DATA_NO_TITULO = re.compile(r"(\d{2})/(\d{2}) (\d{2}):(\d{2})")
EM_ANDAMENTO = "⏳ em andamento desde"  # o título de Notificador.comecou (notificacao_github.py)


def ultimo_horario(agenda: Agenda, ate: datetime) -> datetime:
    """O último horário do Agendador até `ate` (inclusive)."""
    dia = ate.date()
    for _ in range(8):
        if dia.weekday() in agenda.dias:
            for horario in sorted(agenda.horarios, reverse=True):
                momento = datetime.combine(dia, horario, FUSO)
                if momento <= ate:
                    return momento
        dia -= timedelta(days=1)
    raise ValueError(f"agenda sem nenhum dia: {agenda.titulo}")


def data_do_titulo(titulo: str, agora: datetime) -> datetime | None:
    """A última "dd/mm HH:MM" do título, no ano que a deixa no passado (o título não tem o ano)."""
    achados = _DATA_NO_TITULO.findall(titulo)
    if not achados:
        return None
    dia, mes, hora, minuto = (int(x) for x in achados[-1])
    for ano in (agora.year, agora.year - 1):
        try:
            momento = datetime(ano, mes, dia, hora, minuto, tzinfo=FUSO)
        except ValueError:
            return None
        if momento <= agora + timedelta(days=1):
            return momento
    return None


def atraso(agenda: Agenda, titulo: str, criada_em: datetime, agora: datetime) -> tuple[datetime, datetime] | None:
    """(o último sinal de vida, a execução prevista que não deu sinal), ou None se está em dia. Sem
    data no título (a issue acabou de ser criada), vale a data de criação."""
    sinal = data_do_titulo(titulo, agora) or criada_em
    if EM_ANDAMENTO in titulo and agora - sinal < agenda.limite + TOLERANCIA:
        return None  # ainda rodando: o Windows descarta o horário que cai no meio (IgnoreNew)
    previsto = ultimo_horario(agenda, agora - TOLERANCIA)
    if sinal >= previsto - FOLGA_DO_RELOGIO:
        return None
    return sinal, previsto


def texto_do_aviso(agenda: Agenda, sinal: datetime, previsto: datetime) -> str:
    return (
        f"{MARCA} d{agenda.nome}: a execução de {previsto:%d/%m %H:%M} ({agenda.quando}) não deu sinal. "
        f"Último sinal no título: {sinal:%d/%m %H:%M}.\n\n"
        "Possíveis causas, da mais comum para a menos:\n"
        "- o PC da automação desligado, suspenso, hibernando ou sem rede;\n"
        f"- a tarefa do Agendador desativada ou apagada (registre de novo com `powershell -ExecutionPolicy Bypass "
        f"-File ferramentas\\{agenda.script}`);\n"
        "- o token do `.env` vencido ou sem permissão (teste com `python -m ferramentas.notificacao_github "
        f"--testar{agenda.opcao}`);\n"
        "- uma execução travada, sem terminar (título parado em ⏳; veja o `logs\\pipeline.log`).\n\n"
        f"Este aviso se repete a cada {int(REPETIR.total_seconds() // 3600)} h enquanto o título não mudar. "
        "Para o vigia parar de olhar esta issue, feche-a."
    )


def _instante(texto: str) -> datetime:
    return datetime.fromisoformat(texto.replace("Z", "+00:00")).astimezone(FUSO)


def _agenda_da_issue(titulo: str) -> Agenda | None:
    for agenda in AGENDAS:
        if titulo == agenda.titulo or titulo.startswith(agenda.titulo + " — "):
            return agenda
    return None


def vigiar(repositorio: str, chamar: Chamar, agora: datetime) -> list[str]:
    """Confere as issues abertas de notificação; comenta nas atrasadas. Devolve o resumo."""
    resumo: list[str] = []
    issues = chamar("GET", f"/repos/{repositorio}/issues?state=open&per_page=100", None)
    for issue in issues:
        agenda = _agenda_da_issue(issue.get("title", ""))
        if agenda is None or "pull_request" in issue:
            continue
        numero = issue["number"]
        situacao = atraso(agenda, issue["title"], _instante(issue["created_at"]), agora)
        if situacao is None:
            resumo.append(f"#{numero} {issue['title']}: em dia")
            continue
        sinal, previsto = situacao
        desde = urllib.parse.quote(sinal.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        comentarios = chamar("GET", f"/repos/{repositorio}/issues/{numero}/comments?since={desde}&per_page=100", None)
        avisos = [_instante(c["created_at"]) for c in comentarios
                  if c.get("user", {}).get("type") == "Bot" and c.get("body", "").startswith(MARCA)]
        if avisos and agora - max(avisos) < REPETIR:
            resumo.append(f"#{numero} {issue['title']}: ATRASADA desde {previsto:%d/%m %H:%M} (já avisada)")
            continue
        chamar("POST", f"/repos/{repositorio}/issues/{numero}/comments", {"body": texto_do_aviso(agenda, sinal, previsto)})
        resumo.append(f"#{numero} {issue['title']}: ATRASADA desde {previsto:%d/%m %H:%M} (aviso comentado)")
    if not resumo:
        resumo.append("Nenhuma issue de notificação aberta.")
    return resumo


class _SemRedirecionamento(urllib.request.HTTPRedirectHandler):
    """O urllib reenvia o Authorization ao seguir um redirecionamento, mesmo para outro servidor:
    recusado, como na captura (o token só vai para a API do GitHub)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(req.full_url, code, f"redirecionamento recusado para {newurl}", headers, fp)


def chamar_pela_rede(token: str, opener: urllib.request.OpenerDirector | None = None) -> Chamar:
    opener = opener or urllib.request.build_opener(_SemRedirecionamento())

    def chamar(metodo: str, caminho: str, corpo: dict[str, Any] | None) -> Any:
        pedido = urllib.request.Request(
            API + caminho, method=metodo,
            data=json.dumps(corpo).encode("utf-8") if corpo is not None else None,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json",
                     "User-Agent": "dbf-cepe-vigia"},
        )
        with opener.open(pedido, timeout=30) as resposta:
            return json.loads(resposta.read().decode("utf-8") or "null")

    return chamar


def main() -> int:
    token, repositorio = os.environ.get("GH_TOKEN", ""), os.environ.get("REPOSITORIO", "")
    if not token or not repositorio:
        print("GH_TOKEN e REPOSITORIO são obrigatórios no ambiente.", file=sys.stderr)
        return 2
    for linha in vigiar(repositorio, chamar_pela_rede(token), datetime.now(FUSO)):
        print(linha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
