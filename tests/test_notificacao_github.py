"""Notificação no GitHub do download automático: o que cada rodada comenta e o que acontece
quando o GitHub não responde. Sem rede: a chamada à API é trocada por uma lista."""

from __future__ import annotations

import io
import json
import os
import urllib.error
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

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
    assert comeco.startswith("⏳ **Começou**") and "Meses desta rodada: 2004-01, 2004-02, 2004-03, 2004-04, 2004-05, 2004-06" in comeco
    assert "Histórico: 0 de 275 mês(es) baixados" in comeco
    assert fim.startswith("✅ **Terminou sem falha**") and "2004-06: 5 caderno(s) | ok" in fim
    assert "Histórico: 6 de 275" in fim
    assert github.titulos[0].startswith("Download automático do histórico — ⏳ em andamento desde")
    assert github.titulos[-1].startswith("Download automático do histórico — ✅ ok em")


def test_rodada_com_falha_comeca_com_a_marca_que_o_workflow_procura(github, monkeypatch):
    Roteiro(monkeypatch, sem_conexao_em={"2004-02"})
    assert lh.main(["--automatico", "--de", "2004-01"]) == 1
    fim = github.comentarios[-1]
    assert fim.startswith(ng.MARCA_DE_FALHA + " **Terminou com falha**")
    assert "2004-02: 5 caderno(s) | FALHA NO DOWNLOAD" in fim
    # A lista de pendentes vem uma vez só: os avisos não repetem as linhas do resumo (16 e 17/12/2026).
    assert fim.count("Pendentes de download") == 1 and "Os meses com falha vão primeiro" not in fim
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
    assert len(r.chamadas) == 6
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


def test_erro_inesperado_no_meio_da_rodada_notifica_e_desfaz_a_trava(github, monkeypatch, caplog):
    # 22 e 23/12/2026: duas rodadas saíram por um erro sem tratamento, sem nenhum comentário na issue.
    Roteiro(monkeypatch)

    def quebra(_cfg, mes, **_):
        raise ValueError("pagina do acervo sem o formulario")

    monkeypatch.setattr(lh, "baixar_mes", quebra)
    assert lh.main(["--automatico", "--de", "2004-01", "--ate", "2004-02"]) == 1
    comeco, fim = github.comentarios
    assert comeco.startswith("⏳ **Começou**")
    assert fim.startswith("❌ **Interrompido**: erro inesperado (ValueError: pagina do acervo sem o formulario) em "
                          "test_notificacao_github.py:")
    assert "(quebra)" in fim and "logs\\pipeline.log" in fim and "/" not in fim.split(" em ", 1)[1].split(" ")[0]
    assert "❌ INTERROMPIDO em" in github.titulos[-1]
    assert not (lh.PASTA_HISTORICO / fila.NOME_TRAVA).exists()  # a próxima rodada não fica travada
    assert "Traceback (most recent call last)" in caplog.text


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


def test_limpar_troca_os_caminhos_locais(monkeypatch):
    """O repositório é público: nem o nome do usuário do PC nem as pastas dele vão para a issue."""
    monkeypatch.setattr(ng, "RAIZ", Path(r"C:\Users\Fulana\repos\comparacao"))
    monkeypatch.setattr(ng.Path, "home", classmethod(lambda cls: Path(r"C:\Users\Fulana")))
    dbf = Path(r"G:\Meu Drive\DBF\Decretos")
    texto = ng.limpar(
        r"erro em C:\Users\Fulana\repos\comparacao\logs\pipeline.log; "
        r"base: g:\meu drive\DBF\Decretos\Decreto 1.pdf; "
        r"venv: C:/Users/Fulana/.venv; outro: C:\Users\Beltrano\x.txt; wsl: /home/fulana/x e /mnt/c/Users/ciclano/y; "
        r"vizinha: C:\Users\Fulana\repos\comparacao2\z; site: https://acervo.sdoe.com.br/home/x",
        [("<PASTA_DBF>", dbf)],
    )
    assert texto == (
        r"erro em .\logs\pipeline.log; "
        r"base: <PASTA_DBF>\Decreto 1.pdf; "
        r"venv: ~/.venv; outro: ~\x.txt; wsl: ~/x e ~/y; "
        r"vizinha: ~\repos\comparacao2\z; site: https://acervo.sdoe.com.br/home/x"
    )
    assert "fulana" not in texto.casefold() and "drive" not in texto.casefold()


def test_comentario_sem_o_nome_do_pc_e_sem_a_pasta_dbf(cfg, monkeypatch):  # noqa: F811
    monkeypatch.setattr("socket.gethostname", lambda: "pc-secreto")
    falso = GitHubFalso()
    notificador = ng.Notificador(replace(cfg, github=GITHUB), enviar=falso)
    notificador.comecou("Meses desta rodada: 2004-01")
    notificador.terminou(False, [f"2004-01 | sem acesso a {cfg.pasta_dbf / 'Decreto 1.pdf'}"])
    assert falso.comentarios and all("pc-secreto" not in c for c in falso.comentarios)
    assert f"<PASTA_DBF>{os.sep}Decreto 1.pdf" in falso.comentarios[-1]
    assert str(cfg.pasta_dbf) not in falso.comentarios[-1]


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


# ---- issue do download manual (meses que saíram da fila) -------------------------------------

GITHUB_COM_MANUAL = replace(GITHUB, issue_manual=77)


def _na_issue(github: GitHubFalso, numero: int) -> GitHubFalso:
    so = GitHubFalso()
    so.chamadas = [c for c in github.chamadas if c[1].startswith(f"/repos/dona/repo/issues/{numero}")]
    return so


def _desistir_de(meses: list[str]) -> None:
    fila.gravar_estado(lh.PASTA_HISTORICO, {
        nome: {"situacao": "falha", "tentativas": fila.LIMITE_DE_TENTATIVAS, "motivo": "sem conexão"}
        for nome in meses})


def test_mes_que_sai_da_fila_avisa_uma_vez_na_issue_do_download_manual(github, cfg, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, github=GITHUB_COM_MANUAL))
    _anotar = {"2004-01": {"situacao": "falha", "tentativas": fila.LIMITE_DE_TENTATIVAS - 1, "motivo": "x"}}
    fila.gravar_estado(lh.PASTA_HISTORICO, _anotar)
    Roteiro(monkeypatch, sem_conexao_em={"2004-01"})
    assert lh.main(["--automatico", "--de", "2004-01", "--ate", "2004-12"]) == 1
    manual = _na_issue(github, 77)
    (aviso,) = manual.comentarios
    assert aviso.startswith("❌ 🛠️ **Download manual necessário**") and "**2004-01**" in aviso
    assert "python -m ferramentas.lote_historico --de 2004-01 --ate 2004-01 --so-baixar" in aviso
    assert manual.titulos[-1].startswith("Download manual pendente — ❌ 1 mês(es) para baixar à mão: 2004-01")
    assert manual.chamadas[-1][2]["state"] == "open"
    assert fila.ler_estado(lh.PASTA_HISTORICO)["2004-01"].get("avisado")

    # A rodada seguinte não avisa de novo.
    github.chamadas.clear()
    Roteiro(monkeypatch)
    assert lh.main(["--automatico", "--de", "2004-01", "--ate", "2004-12"]) == 0
    assert _na_issue(github, 77).chamadas == []


def test_download_manual_que_da_certo_tira_o_mes_da_lista_e_fecha_a_issue(github, cfg, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, github=GITHUB_COM_MANUAL))
    _desistir_de(["2004-01", "2004-05"])
    Roteiro(monkeypatch)
    assert lh.main(["--de", "2004-01", "--ate", "2004-01", "--so-baixar"]) == 0
    manual = _na_issue(github, 77)
    assert manual.comentarios == ["✅ **Baixado à mão**: 2004-01 — " + manual.comentarios[0].split(" — ")[1]]
    assert "Ainda faltam: 2004-05." in manual.comentarios[0]
    assert "❌ 1 mês(es) para baixar à mão: 2004-05" in manual.titulos[-1]

    github.chamadas.clear()
    assert lh.main(["--de", "2004-05", "--ate", "2004-05", "--so-baixar"]) == 0
    manual = _na_issue(github, 77)
    assert "Nada mais a baixar à mão." in manual.comentarios[0]
    assert "✅ nada pendente" in manual.titulos[-1] and manual.chamadas[-1][2]["state"] == "closed"


def test_falha_manual_de_mes_ja_avisado_nao_avisa_de_novo(github, cfg, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, github=GITHUB_COM_MANUAL))
    _desistir_de(["2004-01"])
    estado = fila.ler_estado(lh.PASTA_HISTORICO)
    fila.marcar_avisados(estado, ["2004-01"])
    fila.gravar_estado(lh.PASTA_HISTORICO, estado)
    Roteiro(monkeypatch, sem_conexao_em={"2004-01"})
    assert lh.main(["--de", "2004-01", "--ate", "2004-01", "--so-baixar"]) == 1
    assert fila.ler_estado(lh.PASTA_HISTORICO)["2004-01"].get("avisado")
    Roteiro(monkeypatch)
    assert lh.main(["--automatico", "--de", "2004-01", "--ate", "2004-12"]) == 0
    assert _na_issue(github, 77).chamadas == []


def test_sem_a_issue_do_download_manual_avisa_quando_ela_for_configurada(github, cfg, monkeypatch):  # noqa: F811
    _desistir_de(["2004-01"])  # o GitHUB da fixture não tem issue_manual
    Roteiro(monkeypatch)
    assert lh.main(["--automatico", "--de", "2004-01", "--ate", "2004-12"]) == 0
    assert _na_issue(github, 77).chamadas == []
    assert not fila.ler_estado(lh.PASTA_HISTORICO)["2004-01"].get("avisado")  # fica para depois
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, github=GITHUB_COM_MANUAL))
    assert lh.main(["--automatico", "--de", "2004-01", "--ate", "2004-12"]) == 0
    assert "**2004-01**" in _na_issue(github, 77).comentarios[0]


def test_github_fora_do_ar_deixa_o_aviso_manual_para_a_rodada_seguinte(cfg, monkeypatch):  # noqa: F811
    falso = GitHubFalso(erro=ng.ErroNotificacao("sem resposta do GitHub"))
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, github=GITHUB_COM_MANUAL))
    monkeypatch.setattr(ng, "enviar_pela_rede", lambda cfg, github: falso)
    _desistir_de(["2004-01"])
    Roteiro(monkeypatch)
    assert lh.main(["--automatico", "--de", "2004-01", "--ate", "2004-12"]) == 0
    assert not fila.ler_estado(lh.PASTA_HISTORICO)["2004-01"].get("avisado")


def test_criar_issue_manual(monkeypatch, capsys):
    falso = GitHubFalso()
    monkeypatch.setattr(ng, "carregar_configuracao", lambda: replace(lh.configuracao_para_avisar(), github=GITHUB))
    monkeypatch.setattr(ng, "enviar_pela_rede", lambda _cfg, _github: falso)
    assert ng.main(["--criar-issue", "--manual"]) == 0
    assert falso.chamadas[0][2]["title"] == "Download manual pendente"
    assert "NOTIFICACAO_GITHUB_ISSUE_MANUAL=" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        ng.main(["--testar", "--manual", "--rotina"])



def test_acervo_fora_do_ar_sem_marca_de_falha_ate_passar_um_dia(github, monkeypatch):
    # Rodadas de 17 e 18/12/2026: 503 o dia todo. O problema é do site; a ❌ (que manda e-mail) só
    # vem passado um dia assim.
    from test_lote_historico import AcervoFalso

    agora = [datetime(2026, 12, 17, 19, 34)]
    anotar = fila.anotar_acervo_fora_do_ar
    monkeypatch.setattr(fila, "anotar_acervo_fora_do_ar", lambda historico: anotar(historico, agora[0]))
    monkeypatch.setattr(ng, "_agora", lambda: agora[0])
    erro = lh.acervo_sdoe.SiteForaDoAr("o servidor do acervo deu erro HTTP 503: Service Unavailable (em 4 tentativas)")

    AcervoFalso(monkeypatch, erro=erro)
    assert lh.main(["--automatico", "--ate", "2003-12"]) == 1
    fim = github.comentarios[-1]
    assert fim.startswith("⏸️ **Parou: acervo fora do ar desde 17/12 19:34**; a próxima rodada tenta de novo")
    assert not fim.startswith(ng.MARCA_DE_FALHA)
    assert "Não tentados (download interrompido pelo acervo fora do ar em 1999-01" in fim
    assert github.titulos[-1] == "Download automático do histórico — ⏸ acervo fora do ar desde 17/12 19:34 (em 17/12 19:34)"

    agora[0] = datetime(2026, 12, 18, 19, 34)
    AcervoFalso(monkeypatch, erro=erro)
    assert lh.main(["--automatico", "--ate", "2003-12"]) == 1
    fim = github.comentarios[-1]
    assert fim.startswith(ng.MARCA_DE_FALHA + " **Acervo fora do ar desde 17/12 19:34**: confira o site")
    assert github.titulos[-1].startswith("Download automático do histórico — ❌ ACERVO FORA DO AR DESDE 17/12 19:34")


def test_aviso_do_fim_dos_meses_sem_ocr(github, cfg):  # noqa: F811
    n = ng.Notificador(replace(cfg, github=GITHUB))
    assert n.meses_sem_ocr_acabaram("2004-01 a 2026-11", ["2010-03"])
    (comentario,) = github.comentarios
    assert comentario.startswith("🏁 **Acabaram os meses sem OCR**") and "2004-01 a 2026-11" in comentario
    assert "2010-03" in comentario and ng.MARCA_DE_FALHA not in comentario
    assert "fila parada" in github.titulos[-1]
