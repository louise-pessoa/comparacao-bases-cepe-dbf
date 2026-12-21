"""Vigia das issues de notificação (roda no GitHub Actions): quando uma issue conta como atrasada e
quando o vigia comenta. Sem rede: a API é trocada por um dicionário."""

from __future__ import annotations

import os
from datetime import datetime, time, timedelta

import pytest

import notificacao_github as ng
import vigia_das_notificacoes as vigia
from vigia_das_notificacoes import AGENDAS, FUSO

DOWNLOAD, ROTINA = AGENDAS
RAIZ = os.path.join(os.path.dirname(__file__), "..")


def quando(texto: str) -> datetime:
    return datetime.fromisoformat(texto).replace(tzinfo=FUSO)


def test_os_titulos_batem_com_a_notificacao():
    assert [a.titulo for a in AGENDAS] == [a.titulo for a in ng.AGENDADOS]
    assert [a.opcao for a in AGENDAS] == [a.opcao for a in ng.AGENDADOS]


def test_os_horarios_batem_com_os_scripts_do_agendador():
    download = open(os.path.join(RAIZ, "ferramentas", DOWNLOAD.script), encoding="utf-8-sig").read()
    assert '$Manha = "07:30"' in download and '$Noite = "19:30"' in download
    assert DOWNLOAD.horarios == (time(7, 30), time(19, 30))
    rotina = open(os.path.join(RAIZ, "ferramentas", ROTINA.script), encoding="utf-8-sig").read()
    assert '$Hora = "22:00"' in rotina and "Tuesday" in rotina and "Saturday" in rotina
    # O limite de tempo da tarefa, que diz até quando uma execução em andamento está viva.
    assert "-ExecutionTimeLimit (New-TimeSpan -Hours 11)" in download and DOWNLOAD.limite == timedelta(hours=11)
    assert "-ExecutionTimeLimit (New-TimeSpan -Hours 4)" in rotina and ROTINA.limite == timedelta(hours=4)


def test_ultimo_horario():
    assert vigia.ultimo_horario(DOWNLOAD, quando("2026-12-14 10:00")) == quando("2026-12-14 07:30")
    assert vigia.ultimo_horario(DOWNLOAD, quando("2026-12-14 07:29")) == quando("2026-12-13 19:30")
    assert vigia.ultimo_horario(DOWNLOAD, quando("2026-12-14 19:30")) == quando("2026-12-14 19:30")
    # Rotina: terça a sábado. Segunda 14/12 cai no sábado 12/12; domingo, também.
    assert vigia.ultimo_horario(ROTINA, quando("2026-12-14 23:00")) == quando("2026-12-12 22:00")
    assert vigia.ultimo_horario(ROTINA, quando("2026-12-15 23:00")) == quando("2026-12-15 22:00")


@pytest.mark.parametrize(("titulo", "esperado"), [
    ("Download automático do histórico — ✅ ok em 14/12 19:42", "2026-12-14 19:42"),
    ("Download automático do histórico — ⏳ em andamento desde 14/12 12:14", "2026-12-14 12:14"),
    ("Rotina diária — ⏸ desligada (conferido em 12/12 22:00)", "2026-12-12 22:00"),
    ("Download automático do histórico — ✅ nada a baixar (conferido em 31/12 07:30)", "2025-12-31 07:30"),
    ("Download automático do histórico — ⏳ outra rodada ainda em andamento (conferido em 14/12 07:30)",
     "2026-12-14 07:30"),
])
def test_data_do_titulo(titulo, esperado):
    assert vigia.data_do_titulo(titulo, quando("2026-12-14 20:00")) == quando(esperado)


def test_data_do_titulo_sem_data_ou_invalida():
    agora = quando("2026-12-14 20:00")
    assert vigia.data_do_titulo("Download automático do histórico", agora) is None
    assert vigia.data_do_titulo("Rotina diária — ✅ ok em 31/02 22:00", agora) is None


def test_atraso_com_tolerancia():
    titulo = "Download automático do histórico — ✅ ok em 14/12 07:35"
    criada = quando("2026-12-01 00:00")
    assert vigia.atraso(DOWNLOAD, titulo, criada, quando("2026-12-14 21:00")) is None  # 19:30 + 2 h ainda não passou
    assert vigia.atraso(DOWNLOAD, titulo, criada, quando("2026-12-14 21:31")) == (
        quando("2026-12-14 07:35"), quando("2026-12-14 19:30"))
    # O relógio do PC um pouco atrasado não conta como atraso.
    assert vigia.atraso(DOWNLOAD, "Download automático do histórico — ⏳ em andamento desde 14/12 19:25",
                        criada, quando("2026-12-14 23:00")) is None


def test_rodada_em_andamento_que_passa_pelo_horario_seguinte_nao_e_atraso():
    # 18/12/2026: rodada iniciada à mão às 13:58 (Start-ScheduledTask), com OCR até umas 23h. A tarefa
    # tem IgnoreNew: o Windows descartou o horário das 19:30 e o título ficou parado em ⏳.
    titulo = "Download automático do histórico — ⏳ em andamento desde 18/12 13:58"
    criada = quando("2026-12-01 00:00")
    assert vigia.atraso(DOWNLOAD, titulo, criada, quando("2026-12-18 21:43")) is None
    assert vigia.atraso(DOWNLOAD, titulo, criada, quando("2026-12-19 02:57")) is None  # 11 h + 2 h - 1 min
    # Passado o limite da tarefa (11 h) e a tolerância, o Agendador já a matou: é atraso.
    assert vigia.atraso(DOWNLOAD, titulo, criada, quando("2026-12-19 02:58")) == (
        quando("2026-12-18 13:58"), quando("2026-12-18 19:30"))


def test_so_o_titulo_de_execucao_em_andamento_ganha_o_limite_da_tarefa():
    # "outra rodada ainda em andamento" é a execução que não fez nada: o sinal é só o horário dela.
    titulo = "Download automático do histórico — ⏳ outra rodada ainda em andamento (conferido em 18/12 07:30)"
    assert vigia.atraso(DOWNLOAD, titulo, quando("2026-12-01 00:00"), quando("2026-12-18 21:43")) == (
        quando("2026-12-18 07:30"), quando("2026-12-18 19:30"))


def test_rotina_no_fim_de_semana_nao_e_atraso():
    titulo = "Rotina diária — ✅ ok em 12/12 22:40"
    assert vigia.atraso(ROTINA, titulo, quando("2026-12-01 00:00"), quando("2026-12-15 08:00")) is None


def test_issue_recem_criada_vale_a_data_de_criacao():
    assert vigia.atraso(DOWNLOAD, "Download automático do histórico", quando("2026-12-14 08:00"),
                        quando("2026-12-14 10:00")) is None
    assert vigia.atraso(DOWNLOAD, "Download automático do histórico", quando("2026-12-14 08:00"),
                        quando("2026-12-14 22:00")) is not None


class ApiFalsa:
    def __init__(self, issues, comentarios=None):
        self.issues = issues
        self.comentarios = comentarios or {}
        self.chamadas: list[tuple[str, str, dict | None]] = []

    def __call__(self, metodo, caminho, corpo):
        self.chamadas.append((metodo, caminho, corpo))
        if metodo == "GET" and caminho.startswith("/repos/dona/repo/issues?"):
            return self.issues
        if metodo == "GET":
            numero = int(caminho.split("/issues/")[1].split("/")[0])
            return self.comentarios.get(numero, [])
        return {}

    @property
    def avisos(self):
        return [(caminho, corpo["body"]) for metodo, caminho, corpo in self.chamadas if metodo == "POST"]


def issue(numero, titulo, criada="2026-12-01T12:00:00Z", **extra):
    return {"number": numero, "title": titulo, "created_at": criada, **extra}


AGORA = quando("2026-12-15 10:00")  # terça; a última rodada prevista do download foi às 07:30


def test_vigiar_comenta_so_na_atrasada():
    api = ApiFalsa([
        issue(54, "Download automático do histórico — ⏳ em andamento desde 14/12 12:14"),
        issue(60, "Rotina diária — ⏸ desligada (conferido em 12/12 22:00)"),
        issue(70, "Rotina diária: o resumo está confuso"),  # outra issue, não é de notificação
        issue(71, "Download automático do histórico — x", pull_request={}),
    ])
    resumo = vigia.vigiar("dona/repo", api, AGORA)
    assert [caminho for caminho, _ in api.avisos] == ["/repos/dona/repo/issues/54/comments"]
    texto = api.avisos[0][1]
    assert texto.startswith(vigia.MARCA + " do download automático")
    assert "15/12 07:30" in texto and "14/12 12:14" in texto and "agendar_download_historico.ps1" in texto
    assert "--testar`" in texto
    assert resumo == ["#54 Download automático do histórico — ⏳ em andamento desde 14/12 12:14: ATRASADA desde "
                      "15/12 07:30 (aviso comentado)",
                      "#60 Rotina diária — ⏸ desligada (conferido em 12/12 22:00): em dia"]
    # Os comentários procurados são os de depois do último sinal (14/12 12:14 em Recife = 15:14 UTC).
    assert any("since=2026-12-14T15%3A14%3A00Z" in caminho for _, caminho, _ in api.chamadas)


def test_vigiar_nao_repete_o_aviso_antes_de_24h():
    titulo = "Download automático do histórico — ✅ ok em 14/12 07:40"
    aviso_do_vigia = {"user": {"type": "Bot"}, "body": vigia.MARCA + " ...", "created_at": "2026-12-14T23:23:00Z"}
    api = ApiFalsa([issue(54, titulo)], {54: [aviso_do_vigia]})
    assert vigia.vigiar("dona/repo", api, AGORA)[0].endswith("(já avisada)")
    assert api.avisos == []
    # 24 h depois do aviso, avisa de novo.
    assert vigia.vigiar("dona/repo", api, quando("2026-12-15 20:24"))[0].endswith("(aviso comentado)")


def test_vigiar_ignora_comentario_da_pessoa_com_o_mesmo_texto():
    titulo = "Download automático do histórico — ✅ ok em 14/12 07:40"
    da_pessoa = {"user": {"type": "User"}, "body": vigia.MARCA, "created_at": "2026-12-15T12:00:00Z"}
    api = ApiFalsa([issue(54, titulo)], {54: [da_pessoa]})
    vigia.vigiar("dona/repo", api, AGORA)
    assert len(api.avisos) == 1


def test_vigiar_sem_issue():
    assert vigia.vigiar("dona/repo", ApiFalsa([]), AGORA) == ["Nenhuma issue de notificação aberta."]


def test_o_workflow_roda_o_vigia_de_hora_em_hora():
    workflow = open(os.path.join(RAIZ, ".github", "workflows", "vigia-das-notificacoes.yml"), encoding="utf-8").read()
    assert 'cron: "23 * * * *"' in workflow and "workflow_dispatch" in workflow
    assert "python3 ferramentas/vigia_das_notificacoes.py" in workflow and "issues: write" in workflow


def test_o_vigia_so_usa_a_biblioteca_padrao():
    """No workflow não há pip install: o script não pode importar o projeto nem pacotes de fora."""
    codigo = open(os.path.join(RAIZ, "ferramentas", "vigia_das_notificacoes.py"), encoding="utf-8").read()
    importados = {linha.split()[1].split(".")[0] for linha in codigo.splitlines()
                  if linha.startswith(("import ", "from "))}
    assert importados <= {"__future__", "json", "os", "re", "sys", "urllib", "dataclasses", "datetime", "typing"}


def test_a_chamada_nao_segue_redirecionamento():
    """O urllib reenviaria o token ao novo endereço, mesmo de outro servidor: o vigia recusa."""
    import urllib.error
    import urllib.request

    pedido = urllib.request.Request(vigia.API + "/repos/dona/repo/issues", headers={"Authorization": "Bearer x"})
    with pytest.raises(urllib.error.HTTPError, match="redirecionamento recusado"):
        vigia._SemRedirecionamento().redirect_request(pedido, None, 302, "Found", {}, "https://outro.exemplo/x")
