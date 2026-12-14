"""Notificação no GitHub do download automático: o que cada rodada comenta e o que acontece
quando o GitHub não responde. Sem rede: a chamada à API é trocada por uma lista."""

from __future__ import annotations

import io
import json
import os
import urllib.error
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

import lote_historico as lh
from dbf_cepe.config import ConfiguracaoGithub
from test_lote_historico import Roteiro, cfg  # noqa: F401 (fixture)

# Os mesmos módulos que o lote_historico usa (importados como ferramentas.*): trocar a função
# no `notificacao_github` importado direto não valeria para ele, e o teste iria para a rede.
ng = lh.notificacao_github
fila = lh.fila

GITHUB = ConfiguracaoGithub(repositorio="dona/repo", token="segredo", issue=52)


class GitHubFalso:
    def __init__(self, erro: Exception | None = None):
        self.chamadas: list[tuple[str, str, dict]] = []
        self.erro = erro

    def __call__(self, metodo, caminho, corpo):
        self.chamadas.append((metodo, caminho, corpo))
        if self.erro:
            raise self.erro
        return {}

    @property
    def comentarios(self) -> list[str]:
        return [c["body"] for m, _, c in self.chamadas if m == "POST"]

    @property
    def titulos(self) -> list[str]:
        return [c["title"] for m, _, c in self.chamadas if m == "PATCH"]


@pytest.fixture(autouse=True)
def _ambiente(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(lh, "_hoje", lambda: date(2026, 12, 11))

    def sem_rede(proxy, estrito):
        pytest.fail("o teste tentou chamar a API do GitHub de verdade")

    monkeypatch.setattr(ng.captura, "criar_opener", sem_rede)


@pytest.fixture
def github(cfg, monkeypatch):  # noqa: F811
    falso = GitHubFalso()
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, github=GITHUB))
    monkeypatch.setattr(ng, "enviar_pela_rede", lambda cfg, github: falso)
    return falso


def test_rodada_sem_falha_comenta_o_comeco_e_o_fim(github, monkeypatch):
    Roteiro(monkeypatch)
    assert lh.main(["--automatico", "--de", "2004-01"]) == 0
    assert all(caminho == "/repos/dona/repo/issues/52" + ("/comments" if m == "POST" else "")
               for m, caminho, _ in github.chamadas)
    comeco, fim = github.comentarios
    assert comeco.startswith("⏳ **Começou**") and "Meses desta rodada: 2004-01, 2004-02, 2004-03" in comeco
    assert "Histórico: 0 de 275 mês(es) baixados" in comeco
    assert fim.startswith("✅ **Terminou sem falha**") and "2004-03: 5 caderno(s) | ok" in fim
    assert "Histórico: 3 de 275" in fim
    assert github.titulos[0].startswith("Download automático do histórico — ⏳ em andamento desde")
    assert github.titulos[-1].startswith("Download automático do histórico — ✅ ok em")


def test_rodada_com_falha_comeca_com_a_marca_que_o_workflow_procura(github, monkeypatch):
    Roteiro(monkeypatch, sem_conexao_em={"2004-02"})
    assert lh.main(["--automatico", "--de", "2004-01"]) == 1
    fim = github.comentarios[-1]
    assert fim.startswith(ng.MARCA_DE_FALHA + " **Terminou com falha**")
    assert "2004-02: 5 caderno(s) | FALHA NO DOWNLOAD" in fim and "Avisos e erros:" in fim
    assert "❌ FALHA em" in github.titulos[-1]


def test_a_marca_e_o_titulo_batem_com_o_workflow():
    workflow = open(os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", "aviso-de-falha.yml"),
                    encoding="utf-8").read()
    for assunto in ng.ASSUNTOS:
        assert f"startsWith(github.event.issue.title, '{assunto.titulo}')" in workflow
    assert f"startsWith(github.event.comment.body, '{ng.MARCA_DE_FALHA}')" in workflow


def test_github_fora_do_ar_nao_para_o_download(github, monkeypatch, capsys):
    github.erro = ng.ErroNotificacao("sem resposta do GitHub: timeout")
    r = Roteiro(monkeypatch)
    assert lh.main(["--automatico", "--de", "2004-01"]) == 0
    assert len(r.chamadas) == 3
    assert len(github.chamadas) == 1  # desiste na primeira falha, sem esperar de novo a cada aviso
    assert "Notificação no GitHub não enviada: sem resposta do GitHub" in capsys.readouterr().out


def test_sem_nada_a_baixar_so_atualiza_o_titulo(github, monkeypatch):
    Roteiro(monkeypatch)
    assert lh.main(["--automatico", "--de", "2026-11", "--ate", "2026-11"]) == 0
    assert lh.main(["--automatico", "--de", "2026-11", "--ate", "2026-11"]) == 0
    assert len(github.comentarios) == 2  # só a primeira rodada
    assert "nada a baixar" in github.titulos[-1]


def test_rodada_anterior_que_morreu_vira_falha(github, monkeypatch):
    Roteiro(monkeypatch)
    lh.PASTA_HISTORICO.mkdir(parents=True)
    trava = lh.PASTA_HISTORICO / fila.NOME_TRAVA
    trava.write_text("pid 1, desde ontem", encoding="utf-8")
    velha = (datetime.now() - fila.TRAVA_VENCIDA - timedelta(minutes=1)).timestamp()
    os.utime(trava, (velha, velha))
    assert lh.main(["--automatico", "--de", "2004-01"]) == 0
    assert github.comentarios[0].startswith("❌ **A rodada anterior não terminou**")
    assert "pid 1, desde ontem" in github.comentarios[0]


def test_erro_antes_de_comecar_tambem_notifica(github, monkeypatch):
    Roteiro(monkeypatch)
    lh.PASTA_HISTORICO.mkdir(parents=True)
    (lh.PASTA_HISTORICO / fila.NOME_ESTADO).write_text("{", encoding="utf-8")
    assert lh.main(["--automatico"]) == 2
    assert github.comentarios == [github.comentarios[-1]]  # sem o "Começou"
    assert github.comentarios[-1].startswith("❌ **Não começou**") and "não pôde ser lido" in github.comentarios[-1]
    assert "❌ NÃO COMEÇOU em" in github.titulos[-1]


def test_env_recusado_tambem_notifica(github, cfg, monkeypatch, capsys):  # noqa: F811
    """carregar_configuracao recusou o .env (uma pasta inválida, por exemplo): o token ainda é lido."""
    def recusa():
        raise lh.ErroConfiguracao("PASTA_DBF='G:\\base' é um caminho do Windows")

    monkeypatch.setattr(lh, "carregar_configuracao", recusa)
    minima = replace(cfg, github=GITHUB)
    monkeypatch.setattr(lh, "configuracao_para_avisar", lambda: minima)
    monkeypatch.setattr(ng, "configuracao_para_avisar", lambda: minima)
    assert lh.main(["--automatico"]) == 2
    assert len(github.comentarios) == 1
    assert github.comentarios[0].startswith("❌ **Não começou**: .env com problema: PASTA_DBF=")
    assert "caminho do Windows" in capsys.readouterr().err


def test_pastas_no_formato_antigo_tambem_notificam(github, monkeypatch):
    Roteiro(monkeypatch)
    (lh.PASTA_HISTORICO / "2004-01").mkdir(parents=True)
    assert lh.main(["--automatico"]) == 2
    assert github.comentarios[-1].startswith("❌ **Não começou**") and "--reorganizar" in github.comentarios[-1]


def test_outra_rodada_em_andamento_so_atualiza_o_titulo(github, monkeypatch):
    """Sem comentário (não é falha), mas com a hora no título: o vigia vê que o PC está rodando."""
    Roteiro(monkeypatch)
    with fila.Trava(lh.PASTA_HISTORICO) as livre:
        assert livre
        assert lh.main(["--automatico", "--de", "2004-01"]) == 0
    assert github.comentarios == []
    assert github.titulos[-1].startswith("Download automático do histórico — ⏳ outra rodada ainda em andamento "
                                         "(conferido em ")


def test_desligada_nao_chama_o_github(cfg, monkeypatch):  # noqa: F811
    Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    monkeypatch.setattr(ng, "enviar_pela_rede", lambda *a: pytest.fail("chamou o GitHub"))
    assert lh.main(["--automatico", "--de", "2004-01"]) == 0


def test_sem_issue_avisa_e_nao_chama(cfg, monkeypatch, capsys):  # noqa: F811
    Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, github=replace(GITHUB, issue=None)))
    monkeypatch.setattr(ng, "enviar_pela_rede", lambda *a: pytest.fail("chamou o GitHub"))
    assert lh.main(["--automatico", "--de", "2004-01"]) == 0
    assert "--criar-issue" in capsys.readouterr().out


def test_limpar_tira_a_senha_e_corta():
    assert ng.limpar("proxy http://eu:s3nh4@10.0.0.1:8080 fora") == "proxy http://10.0.0.1:8080 fora"
    longo = ng.limpar("x" * (ng.LIMITE_DO_COMENTARIO + 10))
    assert len(longo) < ng.LIMITE_DO_COMENTARIO + 100 and longo.endswith("pipeline.log)")


class OpenerFalso:
    def __init__(self, resposta=b'{"number": 52}', erro=None):
        self.pedidos = []
        self.resposta, self.erro = resposta, erro

    def open(self, pedido, timeout):
        self.pedidos.append(pedido)
        if self.erro:
            raise self.erro
        return io.BytesIO(self.resposta)


def test_enviar_pela_rede_monta_o_pedido(cfg, monkeypatch):  # noqa: F811
    opener = OpenerFalso()
    monkeypatch.setattr(ng.captura, "criar_opener", lambda proxy, estrito: opener)
    enviar = ng.enviar_pela_rede(cfg, GITHUB)
    assert enviar("POST", "/repos/dona/repo/issues/52/comments", {"body": "oi"}) == {"number": 52}
    pedido = opener.pedidos[0]
    assert pedido.full_url == "https://api.github.com/repos/dona/repo/issues/52/comments"
    assert pedido.get_method() == "POST" and pedido.get_header("Authorization") == "Bearer segredo"
    assert json.loads(pedido.data) == {"body": "oi"}


@pytest.mark.parametrize(("codigo", "trecho"), [(401, "token inválido"), (403, "Issues: Read and write"),
                                                (404, "não encontrados")])
def test_enviar_pela_rede_explica_o_erro(cfg, monkeypatch, codigo, trecho):  # noqa: F811
    erro = urllib.error.HTTPError("u", codigo, "x", {}, io.BytesIO(b'{"message": "Bad credentials"}'))
    monkeypatch.setattr(ng.captura, "criar_opener", lambda proxy, estrito: OpenerFalso(erro=erro))
    with pytest.raises(ng.ErroNotificacao, match=trecho):
        ng.enviar_pela_rede(cfg, GITHUB)("POST", "/x", {})


def test_criar_issue_e_testar(cfg, monkeypatch, capsys):  # noqa: F811
    falso = GitHubFalso()
    respostas = {"POST": {"number": 53, "html_url": "https://github.com/dona/repo/issues/53"}}

    def enviar(metodo, caminho, corpo):
        falso.chamadas.append((metodo, caminho, corpo))
        return respostas[metodo]

    monkeypatch.setattr(ng, "carregar_configuracao", lambda: replace(cfg, github=replace(GITHUB, issue=None)))
    monkeypatch.setattr(ng, "enviar_pela_rede", lambda cfg, github: enviar)
    assert ng.main(["--criar-issue"]) == 0
    assert falso.chamadas[0][1] == "/repos/dona/repo/issues" and falso.chamadas[0][2]["title"] == ng.TITULO
    assert "NOTIFICACAO_GITHUB_ISSUE=53" in capsys.readouterr().out
    assert ng.main(["--testar"]) == 2  # sem a issue no .env ainda
    monkeypatch.setattr(ng, "carregar_configuracao", lambda: replace(cfg, github=GITHUB))
    assert ng.main(["--testar"]) == 0
    assert falso.chamadas[-1][1] == "/repos/dona/repo/issues/52/comments"


def test_sem_token_o_comando_explica(cfg, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(ng, "carregar_configuracao", lambda: cfg)
    assert ng.main(["--testar"]) == 2
    assert "NOTIFICACAO_GITHUB_TOKEN" in capsys.readouterr().err


def test_criar_issue_e_testar_da_rotina(cfg, monkeypatch, capsys):  # noqa: F811
    chamadas = []

    def enviar(metodo, caminho, corpo):
        chamadas.append((caminho, corpo))
        return {"number": 61, "html_url": "https://github.com/dona/repo/issues/61"}

    monkeypatch.setattr(ng, "enviar_pela_rede", lambda cfg, github: enviar)
    monkeypatch.setattr(ng, "carregar_configuracao", lambda: replace(cfg, github=GITHUB))
    assert ng.main(["--criar-issue", "--rotina"]) == 0
    assert chamadas[0][1]["title"] == "Rotina diária" and "rotina_diaria" in chamadas[0][1]["body"]
    saida = capsys.readouterr().out
    assert "NOTIFICACAO_GITHUB_ISSUE_ROTINA=61" in saida and "--testar --rotina" in saida
    assert ng.main(["--testar", "--rotina"]) == 2  # a issue da rotina ainda não está no .env
    monkeypatch.setattr(ng, "carregar_configuracao", lambda: replace(cfg, github=replace(GITHUB, issue_rotina=60)))
    assert ng.main(["--testar", "--rotina"]) == 0
    assert chamadas[-1][0] == "/repos/dona/repo/issues/60/comments"
    assert chamadas[-1][1]["body"].startswith("❌ 🧪 **Teste da notificação** de a rotina diária")
