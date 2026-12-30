"""Download automático do lote histórico (--automatico): a fila de meses, a trava e a rodada.
Sem rede: a captura e o acervo são trocados pelas versões controladas de test_lote_historico."""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta

import pytest
from dataclasses import replace

import download_automatico as fila
import lote_historico as lh
from test_lote_historico import AcervoFalso, Roteiro, cfg  # noqa: F401 (fixture)

HOJE = date(2026, 12, 11)
ULTIMO_DO_ACERVO = date(2003, 12, 1)  # a fila só do acervo (sem ela, começa por 2004)


@pytest.fixture(autouse=True)
def _ambiente(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(lh, "_hoje", lambda: HOJE)


def _estado() -> dict:
    return fila.ler_estado(lh.PASTA_HISTORICO)


def _anotar(meses: dict) -> None:
    fila.gravar_estado(lh.PASTA_HISTORICO, meses)


# ---- fila (sem rede) -------------------------------------------------------------------------


def test_proximos_pula_os_baixados_e_os_que_falharam_demais():
    estado = {
        "1999-01": {"situacao": "baixado"},
        "1999-02": {"situacao": "falha", "tentativas": 1},
        "1999-03": {"situacao": "falha", "tentativas": fila.LIMITE_DE_TENTATIVAS},
    }
    nomes = ["1999-01", "1999-02", "1999-03", "1999-04", "1999-05", "1999-06", "1999-07"]
    # O pendente vai primeiro e não ocupa a vaga de um mês novo.
    assert fila.proximos(estado, nomes, 3) == ["1999-02", "1999-04", "1999-05", "1999-06"]


def test_pendentes_de_download_vao_primeiro_mesmo_depois_dos_novos():
    estado = {
        "1999-01": {"situacao": "baixado"},
        "1999-02": {"situacao": "baixado"},
        "1999-05": {"situacao": "falha", "tentativas": 0},  # falhou num lote manual
        "1999-03": {"situacao": "falha", "tentativas": 2},
    }
    nomes = [f"1999-{n:02}" for n in range(1, 10)]
    assert fila.pendentes_de_download(estado, nomes) == ["1999-03", "1999-05"]
    assert fila.novos(estado, nomes, 2) == ["1999-04", "1999-06"]
    assert fila.proximos(estado, nomes, 2) == ["1999-03", "1999-05", "1999-04", "1999-06"]
    p = fila.progresso(estado, nomes)
    assert p.pendentes == ["1999-03", "1999-05"] and len(p.faltam) == 7


def test_anotar_conta_tentativa_so_quando_algum_mes_deu_certo():
    fim = date(1999, 1, 31)
    estado: dict = {}
    todos_falharam = [fila.Resultado("1999-01", "sem conexão", fim_do_mes=fim),
                      fila.Resultado("1999-02", "sem conexão", fim_do_mes=fim)]
    fila.anotar(estado, todos_falharam, HOJE, contar_falhas=True)
    assert estado["1999-01"]["situacao"] == "falha" and estado["1999-01"]["tentativas"] == 0
    um_deu_certo = [fila.Resultado("1999-01", "não tem o mês", fim_do_mes=fim),
                    fila.Resultado("1999-02", cadernos=20, fonte="acervo", fim_do_mes=fim)]
    fila.anotar(estado, um_deu_certo, HOJE, contar_falhas=True)
    assert estado["1999-01"]["tentativas"] == 1 and estado["1999-01"]["motivo"] == "não tem o mês"
    assert estado["1999-02"]["situacao"] == "baixado" and estado["1999-02"]["cadernos"] == 20


def test_anotar_manual_poe_a_falha_nos_pendentes_sem_tentativa_e_nao_fecha_o_mes_em_andamento():
    estado: dict = {"2026-11": {"situacao": "falha", "tentativas": 3},
                    "2026-08": {"situacao": "falha", "tentativas": 2},
                    "2026-07": {"situacao": "baixado"}}
    fila.anotar(estado, [
        fila.Resultado("2026-11", fim_do_mes=date(2026, 11, 30)),  # resolvido à mão: sai da lista
        fila.Resultado("2026-12", fim_do_mes=date(2026, 12, 31)),  # --so-baixar no meio do mês: não acabou
        fila.Resultado("2026-10", "falha", fim_do_mes=date(2026, 10, 31)),
        fila.Resultado("2026-08", "falha de novo", fim_do_mes=date(2026, 8, 31)),
        fila.Resultado("2026-07", "falha", fim_do_mes=date(2026, 7, 31)),  # já baixado: continua baixado
    ], HOJE, contar_falhas=False)
    assert set(estado) == {"2026-07", "2026-08", "2026-10", "2026-11"}
    assert estado["2026-11"]["situacao"] == "baixado" and estado["2026-07"] == {"situacao": "baixado"}
    assert estado["2026-10"]["situacao"] == "falha" and estado["2026-10"]["tentativas"] == 0
    assert estado["2026-08"]["tentativas"] == 2 and estado["2026-08"]["motivo"] == "falha de novo"


def test_faixas():
    assert fila.faixas([]) == "nenhum"
    assert fila.faixas(["1999-11", "1999-12", "2000-01", "2000-03"]) == "1999-11 a 2000-01, 2000-03"


def test_estado_ilegivel_nao_e_sobrescrito(tmp_path):
    (tmp_path / fila.NOME_ESTADO).write_text("{quebrado", encoding="utf-8")
    with pytest.raises(fila.ErroFila, match="não pôde ser lido"):
        fila.ler_estado(tmp_path)


def test_trava(tmp_path):
    with fila.Trava(tmp_path) as livre:
        assert livre
        with fila.Trava(tmp_path) as outra:
            assert not outra
        assert (tmp_path / fila.NOME_TRAVA).exists()
    assert not (tmp_path / fila.NOME_TRAVA).exists()


def test_trava_vencida_e_desfeita(tmp_path):
    arquivo = tmp_path / fila.NOME_TRAVA
    arquivo.write_text("pid 1, desde ontem", encoding="utf-8")
    velha = (datetime.now() - fila.TRAVA_VENCIDA - timedelta(minutes=1)).timestamp()
    os.utime(arquivo, (velha, velha))
    trava = fila.Trava(tmp_path)
    with trava as livre:
        assert livre and trava.vencida and trava.dona == "pid 1, desde ontem"


# ---- rodada (--automatico) -------------------------------------------------------------------


def test_primeira_rodada_comeca_pelos_meses_sem_ocr(cfg, monkeypatch, capsys):  # noqa: F811
    """Decisão de 30/12/2026: primeiro 2004 em diante (sem OCR), depois o acervo."""
    r, a = Roteiro(monkeypatch), AcervoFalso(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--automatico"]) == 0
    assert a.chamadas == []
    assert [c.split()[1] for c in r.chamadas] == [f"2004-0{n}" for n in range(1, 7)]
    assert "Próximos da fila: 2004-07, 2004-08, 2004-09, 2004-10, 2004-11, 2004-12" in capsys.readouterr().out


def test_pendente_do_acervo_espera_os_meses_sem_ocr(cfg, monkeypatch):  # noqa: F811
    r, a = Roteiro(monkeypatch), AcervoFalso(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    _anotar({"2001-10": {"situacao": "falha", "tentativas": 1}})
    assert lh.main(["--automatico", "--meses", "2"]) == 0
    assert a.chamadas == [] and [c.split()[1] for c in r.chamadas] == ["2004-01", "2004-02"]


def test_acabados_os_meses_sem_ocr_a_fila_para_e_avisa_uma_vez(cfg, monkeypatch, capsys):  # noqa: F811
    """Decisão de 30/12/2026: do acervo, só os dias dos atos citados, depois; a fila não volta a ele."""
    r, a = Roteiro(monkeypatch), AcervoFalso(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    avisos, titulos = [], []
    monkeypatch.setattr(lh.notificacao_github.Notificador, "meses_sem_ocr_acabaram",
                        lambda self, faixa, a_mao: avisos.append(faixa) or True)
    monkeypatch.setattr(lh.notificacao_github.Notificador, "nada_a_fazer", lambda self, estado: titulos.append(estado))
    _anotar({f"{m:%Y-%m}": {"situacao": "baixado"} for m in lh.meses(date(2004, 1, 1), date(2026, 11, 1))})
    for _ in range(2):
        assert lh.main(["--automatico"]) == 0
    assert r.chamadas == [] and a.chamadas == []
    assert avisos == ["2004-01 a 2026-11"]  # só na primeira rodada
    assert titulos == ["🏁 meses sem OCR baixados; fila parada"]  # a segunda só muda o título
    saida = capsys.readouterr().out
    assert "acabaram os meses sem OCR" in saida and "Próximos da fila" not in saida
    # À mão, uma fila só do acervo ainda o baixa.
    assert lh.main(["--automatico", "--ate", "2003-12", "--meses", "1"]) == 0
    assert a.chamadas == ["acervo 1999-01 em dados/historico/1999/1999-01"]


def test_ocr_pendente_e_refeito_na_rodada_seguinte_sem_baixar_de_novo(cfg, monkeypatch, capsys):  # noqa: F811
    Roteiro(monkeypatch)
    a = AcervoFalso(monkeypatch, erro_no_ocr="página 994: o Tesseract falhou (Tesseract process timeout)")
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--automatico", "--ate", "2003-12", "--meses", "1"]) == 0  # OCR pendente não é falha de download
    assert _estado()["1999-01"]["situacao"] == "baixado"
    saida = capsys.readouterr().out
    assert "baixado; OCR PENDENTE: 1 dia(s) sem OCR" in saida and "refeito na próxima rodada" in saida

    # Na rodada seguinte (o OCR agora dá certo): baixa 1999-02 e refaz o OCR de 1999-01, sem baixá-lo.
    b = AcervoFalso(monkeypatch)
    b.baixados = a.baixados
    assert lh.main(["--automatico", "--ate", "2003-12", "--meses", "1"]) == 0
    assert b.chamadas == ["acervo 1999-02 em dados/historico/1999/1999-02"]
    # O OCR atrasado vem antes do mês novo (decisão de 19/12/2026): os meses ficam prontos em ordem.
    assert b.ocr == ["dados/historico/1999/1999-01", "dados/historico/1999/1999-02"]
    assert "OCR pendente de rodada anterior: 1999-01: acervo digitalizado, 1 dia(s)" in capsys.readouterr().out

    # Nada mais pendente: a rodada seguinte não lê 1999-01 de novo.
    b.ocr.clear()
    assert lh.main(["--automatico", "--ate", "2003-12", "--meses", "1"]) == 0
    assert b.ocr == ["dados/historico/1999/1999-03"]


def test_rodada_segue_de_onde_parou_e_vai_ate_o_mes_anterior(cfg, monkeypatch, capsys):  # noqa: F811
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    _anotar({f"{m:%Y-%m}": {"situacao": "baixado"} for m in lh.meses(date(1999, 1, 1), date(2026, 9, 1))})
    assert lh.main(["--automatico"]) == 0
    assert [c.split()[1] for c in r.chamadas] == ["2026-10", "2026-11"]  # 2026-12 ainda não acabou
    assert lh.main(["--automatico"]) == 0
    assert len(r.chamadas) == 2
    assert "nada (a fila acabou)" in capsys.readouterr().out


@pytest.mark.parametrize(("ativa", "fim"), [(True, "2026-09"), (False, "2026-11")])
def test_com_a_rotina_diaria_ligada_a_fila_para_antes_do_primeiro_mes_dela(cfg, monkeypatch, ativa, fim):  # noqa: F811
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, rotina_diaria_ativa=ativa))
    lh.gravar_proximo_mes(date(2026, 10, 1))  # a rotina começa em 2026-10
    assert lh.main(["--automatico", "--de", "2026-08", "--meses", "6"]) == 0
    assert [c.split()[1] for c in r.chamadas][-1] == fim


def test_mes_com_falha_volta_na_rodada_seguinte_e_sai_depois_do_limite(cfg, monkeypatch, capsys):  # noqa: F811
    r = Roteiro(monkeypatch, sem_conexao_em={"2004-01"})
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    args = ["--automatico", "--de", "2004-01", "--ate", "2005-12"]
    for rodada in range(1, fila.LIMITE_DE_TENTATIVAS + 1):
        r.chamadas.clear()
        assert lh.main(args) == 1
        assert r.chamadas[0].split()[1] == "2004-01"
        assert len(r.chamadas) == (6 if rodada == 1 else 7)  # o pendente não tira a vaga de um novo
        assert _estado()["2004-01"]["tentativas"] == rodada
    r.chamadas.clear()
    assert lh.main(args) == 0
    assert "2004-01" not in [c.split()[1] for c in r.chamadas]
    saida = capsys.readouterr().out
    assert "2004-01 saiu da fila depois de 3 falhas" in saida and "--so-baixar" in saida

    # O --so-baixar manual que dá certo tira o mês da lista.
    Roteiro(monkeypatch)
    assert lh.main(["--de", "2004-01", "--ate", "2004-01", "--so-baixar"]) == 0
    assert _estado()["2004-01"]["situacao"] == "baixado"


def test_possivel_bloqueio_para_a_rodada_sem_gastar_tentativa(cfg, monkeypatch, capsys):  # noqa: F811
    _anotar({"2004-01": {"situacao": "baixado"}})
    r = Roteiro(monkeypatch, bloqueio_em={"2004-03"})
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--automatico", "--de", "2004-01", "--meses", "4"]) == 1
    assert [c.split()[1] for c in r.chamadas] == ["2004-02", "2004-03"]  # 2004-04 e 2004-05 não
    estado = _estado()
    assert estado["2004-02"]["situacao"] == "baixado"
    assert "2004-03" not in estado and "2004-04" not in estado  # continuam na fila, sem tentativa
    assert "possível bloqueio" in capsys.readouterr().out
    r = Roteiro(monkeypatch)
    assert lh.main(["--automatico", "--de", "2004-01", "--meses", "2"]) == 0
    assert [c.split()[1] for c in r.chamadas] == ["2004-03", "2004-04"]


def test_rodada_em_que_tudo_falha_nao_gasta_tentativa(cfg, monkeypatch, capsys):  # noqa: F811
    Roteiro(monkeypatch, sem_conexao=1)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--automatico", "--de", "2004-01"]) == 1
    assert {e["tentativas"] for e in _estado().values()} == {0}


def test_outra_rodada_em_andamento_nao_faz_nada(cfg, monkeypatch, capsys):  # noqa: F811
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    lh.PASTA_HISTORICO.mkdir(parents=True)
    (lh.PASTA_HISTORICO / fila.NOME_TRAVA).write_text("pid 99, desde agora", encoding="utf-8")
    assert lh.main(["--automatico"]) == 0
    assert r.chamadas == []
    assert "outra rodada ainda está baixando" in capsys.readouterr().out


def test_meses_por_rodada_e_combinacoes_recusadas(cfg, monkeypatch):  # noqa: F811
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--automatico", "--de", "2004-01", "--meses", "5"]) == 0
    assert len(r.chamadas) == 5
    for argv in (["--automatico", "--executar"], ["--automatico", "--so-baixar"], ["--de", "2004-01",
                 "--ate", "2004-01", "--meses", "2"], ["--automatico", "--meses", "0"]):
        with pytest.raises(SystemExit):
            lh.main(argv)


def test_fila_ilegivel_para_antes_de_baixar(cfg, monkeypatch, capsys):  # noqa: F811
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    lh.PASTA_HISTORICO.mkdir(parents=True)
    (lh.PASTA_HISTORICO / fila.NOME_ESTADO).write_text("{", encoding="utf-8")
    assert lh.main(["--automatico"]) == 2
    assert r.chamadas == [] and "não pôde ser lido" in capsys.readouterr().err
    assert not (lh.PASTA_HISTORICO / fila.NOME_TRAVA).exists()


def test_formato_do_arquivo_da_fila(cfg, monkeypatch):  # noqa: F811
    Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--automatico", "--de", "2004-01", "--meses", "1"]) == 0
    dados = json.loads((lh.PASTA_HISTORICO / fila.NOME_ESTADO).read_text(encoding="utf-8"))
    assert dados["versao"] == 1
    assert dados["meses"]["2004-01"] | {"em": "x"} == {"situacao": "baixado", "em": "x", "cadernos": 5, "fonte": "s3"}


def test_a_rodada_passa_o_prazo_ao_ocr_de_todos_os_meses_do_acervo(cfg, monkeypatch):  # noqa: F811
    a = AcervoFalso(monkeypatch)
    ler = lh.acervo_sdoe.fazer_ocr_do_mes
    prazos = []
    monkeypatch.setattr(lh.acervo_sdoe, "fazer_ocr_do_mes",
                        lambda saida, **k: (prazos.append(k.get("prazo")), ler(saida, **k))[1])
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    antes = datetime.now()
    assert lh.main(["--automatico", "--ate", "2003-12", "--meses", "2"]) == 0
    assert len(a.ocr) == 2 and len(prazos) == 2 and prazos[0] == prazos[1]
    assert antes + fila.DURACAO_DA_RODADA <= prazos[0] <= datetime.now() + fila.DURACAO_DA_RODADA


def test_a_rodada_termina_antes_do_limite_do_agendador():
    # O limite de 11 h de agendar_download_historico.ps1 mata a rodada sem o aviso do fim no GitHub.
    assert fila.DURACAO_DA_RODADA <= timedelta(hours=10)
    assert fila.DURACAO_DA_RODADA < fila.TRAVA_VENCIDA


def test_sem_suspender_o_pc_fora_do_windows_nao_faz_nada(monkeypatch):
    monkeypatch.setattr(fila.sys, "platform", "linux")
    with fila.sem_suspender_o_pc() as pedido:
        assert pedido is False


def test_sem_suspender_o_pc_no_windows_pede_e_desfaz(monkeypatch):
    import ctypes
    from types import SimpleNamespace

    chamadas = []
    kernel32 = SimpleNamespace(SetThreadExecutionState=lambda estado: chamadas.append(estado) or 1)
    monkeypatch.setattr(fila.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False)
    with pytest.raises(RuntimeError):
        with fila.sem_suspender_o_pc() as pedido:
            assert pedido is True and chamadas == [0x80000001]
            raise RuntimeError("a rodada quebrou")
    assert chamadas == [0x80000001, 0x80000000]  # desfeito também com erro


def test_tarefa_do_agendador_acorda_o_pc():
    from pathlib import Path

    script = (Path(__file__).parents[1] / "ferramentas" / "agendar_download_historico.ps1").read_text(encoding="utf-8-sig")
    assert "-WakeToRun" in script and "-ExecutionTimeLimit (New-TimeSpan -Hours 11)" in script


def test_tarefa_do_agendador_baixa_12_meses_por_rodada():
    from pathlib import Path

    script = (Path(__file__).parents[1] / "ferramentas" / "agendar_download_historico.ps1").read_text(encoding="utf-8-sig")
    assert "[int]$Meses = 12" in script and '"-m ferramentas.lote_historico --automatico --meses $Meses"' in script


def test_proximos_da_fila_seguem_os_meses_por_rodada(cfg, monkeypatch, capsys):  # noqa: F811
    Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--automatico", "--meses", "12"]) == 0
    saida = capsys.readouterr().out
    assert "Próximos da fila: " + ", ".join(f"2005-{n:02}" for n in range(1, 13)) + "." in saida


def test_pendente_vai_primeiro_e_a_rodada_ainda_baixa_os_novos(cfg, monkeypatch, capsys):  # noqa: F811
    r = Roteiro(monkeypatch, sem_conexao_em={"2004-02"})
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    args = ["--automatico", "--de", "2004-01", "--ate", "2004-12"]
    assert lh.main(args) == 1
    assert [c.split()[1] for c in r.chamadas] == [f"2004-{n:02}" for n in range(1, 7)]  # 6 do S3
    saida = capsys.readouterr().out
    assert "Pendentes de download (vão primeiro na próxima rodada" in saida and "2004-02" in saida
    assert "Próximos da fila: 2004-07, 2004-08, 2004-09, 2004-10, 2004-11, 2004-12" in saida

    r = Roteiro(monkeypatch)  # a conexão voltou
    assert lh.main(args) == 0
    assert [c.split()[1] for c in r.chamadas] == ["2004-02"] + [f"2004-{n:02}" for n in range(7, 13)]
    assert ("pendentes de download primeiro: 2004-02; depois 2004-07, 2004-08, 2004-09, 2004-10, 2004-11, "
            "2004-12") in capsys.readouterr().out
    assert all(e["situacao"] == "baixado" for e in _estado().values())


def test_falha_no_lote_manual_entra_nos_pendentes_do_automatico(cfg, monkeypatch):  # noqa: F811
    _anotar({f"2004-{n:02}": {"situacao": "baixado"} for n in range(1, 6)})
    Roteiro(monkeypatch, sem_conexao_em={"2004-08"})
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2004-08", "--ate", "2004-08", "--so-baixar"]) == 1
    assert _estado()["2004-08"] | {"em": "x", "motivo": "x"} == {"situacao": "falha", "tentativas": 0,
                                                                 "em": "x", "motivo": "x"}
    r = Roteiro(monkeypatch)
    assert lh.main(["--automatico", "--de", "2004-01", "--ate", "2004-12"]) == 0
    assert [c.split()[1] for c in r.chamadas] == ["2004-08", "2004-06", "2004-07", "2004-09", "2004-10",
                                                  "2004-11", "2004-12"]


def test_mes_que_nao_comeca_antes_do_prazo_fica_para_a_proxima_rodada(cfg, monkeypatch, capsys):  # noqa: F811
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    consultas = iter([False])  # o 2º mês já encontra o prazo vencido
    monkeypatch.setattr(lh.acervo_sdoe, "passou_do_prazo", lambda prazo: next(consultas, True))
    assert lh.main(["--automatico", "--de", "2004-01", "--ate", "2004-12"]) == 0
    assert [c.split()[1] for c in r.chamadas] == ["2004-01", "2004-02"]
    assert list(_estado()) == ["2004-01", "2004-02"]  # o 2004-03 nem foi tentado: continua novo
    assert "Não começaram (limite de tempo da rodada): 2004-03" in capsys.readouterr().out


# ---- acervo fora do ar ou recusando os pedidos (rodadas de 16 e 17/12/2026: 503 o dia todo) ----


class _Notificador:
    github = None  # sem GitHub: o aviso de download manual fica desligado

    def __init__(self) -> None:
        self.fim: tuple[bool, list[str]] | None = None
        self.extras: dict = {}

    def comecou(self, *_, **__) -> None:
        pass

    def nada_a_fazer(self, *_, **__) -> None:
        pass

    def terminou(self, ok, linhas, **extras) -> None:
        self.fim, self.extras = (ok, linhas), extras


def _site_fora_do_ar() -> Exception:
    return lh.acervo_sdoe.SiteForaDoAr("o servidor do acervo deu erro HTTP 503 (em 4 tentativas)")


def test_acervo_fora_do_ar_em_dois_meses_seguidos_para_a_rodada_sem_contar_falha(cfg, monkeypatch, caplog):  # noqa: F811
    _anotar({"1999-04": {"situacao": "falha", "tentativas": 1, "erro": "rede"}})
    a = AcervoFalso(monkeypatch, erro=_site_fora_do_ar())
    notificador = _Notificador()
    assert lh.baixar_automatico(cfg, None, ULTIMO_DO_ACERVO, 3, notificador) == 1
    # O pendente e o mês seguinte (para ver se era o site todo); os outros dariam o mesmo.
    assert a.chamadas == ["acervo 1999-04 em dados/historico/1999/1999-04",
                          "acervo 1999-01 em dados/historico/1999/1999-01"]
    # A fila não muda: o pendente não ganha tentativa, e os novos não viram pendentes.
    assert _estado() == {"1999-04": {"situacao": "falha", "tentativas": 1, "erro": "rede"}}
    saida = caplog.text
    assert "1999-04: o acervo não respondeu. Tentando 1999-01 para ver se é o site todo" in saida
    assert "Download interrompido pelo acervo fora do ar em 1999-04 e 1999-01: os meses seguintes " \
           "(1999-02, 1999-03) não foram baixados; ficam para a próxima rodada." in saida
    assert "Os meses com falha vão primeiro" not in saida
    ok, linhas = notificador.fim
    assert not ok
    assert sum("Pendentes de download" in linha for linha in linhas) == 1
    # Os meses não tentados vêm numa linha só (rodadas de 17 e 18/12/2026: uma linha para cada um).
    assert linhas[0].startswith("1999-04: acervo digitalizado") and linhas[1].startswith("1999-01: acervo digitalizado")
    assert linhas[2] == ("Não tentados (download interrompido pelo acervo fora do ar em 1999-04 e 1999-01; ficam "
                         "para a próxima rodada, sem contar falha): 1999-02, 1999-03")
    assert "Avisos e erros:" not in linhas  # os avisos repetiam as linhas acima


def test_erro_do_acervo_so_num_mes_nao_trava_a_fila(cfg, monkeypatch):  # noqa: F811
    # Decisão de 18/12/2026: com o erro de site num mês só, a rodada segue para os outros, e o
    # mês conta falha (antes, ele parava toda rodada, ia primeiro na seguinte e nunca saía da fila).
    _anotar({"1999-04": {"situacao": "falha", "tentativas": 1, "erro": "rede"}})
    a = AcervoFalso(monkeypatch, erros_por_mes={"1999-04": _site_fora_do_ar()})
    notificador = _Notificador()
    assert lh.baixar_automatico(cfg, None, ULTIMO_DO_ACERVO, 3, notificador) == 1
    assert [c.split()[1] for c in a.chamadas] == ["1999-04", "1999-01", "1999-02", "1999-03"]
    estado = _estado()
    assert estado["1999-04"]["situacao"] == "falha" and estado["1999-04"]["tentativas"] == 2
    assert all(estado[m]["situacao"] == "baixado" for m in ("1999-01", "1999-02", "1999-03"))
    assert notificador.extras["acervo_fora_do_ar"] is None  # não é o site: notificação comum (❌)
    assert not (lh.PASTA_HISTORICO / lh.fila.NOME_FORA_DO_AR).exists()
    ok, linhas = notificador.fim
    assert not ok and not any(linha.startswith("Não tentados") for linha in linhas)
    assert any("O acervo respondeu em 1999-01, então o erro de 1999-04 era só desse mês" in linha for linha in linhas)


def test_possivel_bloqueio_para_a_rodada_na_hora(cfg, monkeypatch, caplog):  # noqa: F811
    a = AcervoFalso(monkeypatch, erro=lh.acervo_sdoe.PossivelBloqueio("o acervo recusou o pedido (HTTP 429)"))
    notificador = _Notificador()
    assert lh.baixar_automatico(cfg, None, ULTIMO_DO_ACERVO, 3, notificador) == 1
    assert [c.split()[1] for c in a.chamadas] == ["1999-01"]  # insistir num bloqueio só piora
    assert _estado() == {}
    assert "Download interrompido por possível bloqueio do servidor em 1999-01: os meses seguintes " \
           "(1999-02, 1999-03)" in caplog.text
    assert notificador.extras["acervo_fora_do_ar"] is None  # bloqueio continua com ❌


def test_acervo_fora_do_ar_avisa_so_depois_de_um_dia_e_esquece_quando_volta(cfg, monkeypatch):  # noqa: F811
    from datetime import datetime as dt

    agora = [dt(2026, 12, 17, 19, 34)]
    # O módulo da fila que o lote usa (importado como ferramentas.download_automatico).
    anotar = lh.fila.anotar_acervo_fora_do_ar
    monkeypatch.setattr(lh.fila, "anotar_acervo_fora_do_ar", lambda historico: anotar(historico, agora[0]))

    def rodada(erro=None) -> _Notificador:
        AcervoFalso(monkeypatch, erro=erro)
        notificador = _Notificador()
        lh.baixar_automatico(cfg, None, ULTIMO_DO_ACERVO, 1, notificador)
        return notificador

    def fora_do_ar() -> Exception:
        return lh.acervo_sdoe.SiteForaDoAr("o servidor do acervo deu erro HTTP 503 (em 4 tentativas)")

    primeira = rodada(fora_do_ar())
    assert primeira.extras == {"acervo_fora_do_ar": dt(2026, 12, 17, 19, 34), "avisar": False}
    agora[0] = dt(2026, 12, 18, 7, 34)
    assert rodada(fora_do_ar()).extras["avisar"] is False  # 12 h: ainda não
    agora[0] = dt(2026, 12, 18, 19, 34)
    terceira = rodada(fora_do_ar())
    assert terceira.extras == {"acervo_fora_do_ar": dt(2026, 12, 17, 19, 34), "avisar": True}  # 24 h
    agora[0] = dt(2026, 12, 19, 7, 34)
    assert rodada(fora_do_ar()).extras["avisar"] is False  # já avisou há 12 h
    agora[0] = dt(2026, 12, 19, 19, 34)
    assert rodada(fora_do_ar()).extras["avisar"] is True  # e de novo um dia depois

    voltou = rodada()  # o acervo respondeu: a contagem recomeça
    assert voltou.extras == {"acervo_fora_do_ar": None, "avisar": False}
    assert not (lh.PASTA_HISTORICO / fila.NOME_FORA_DO_AR).exists()
    agora[0] = dt(2026, 12, 20, 7, 34)
    assert rodada(fora_do_ar()).extras == {"acervo_fora_do_ar": dt(2026, 12, 20, 7, 34), "avisar": False}


def test_anotacao_ilegivel_do_acervo_fora_do_ar_recomeca_a_contagem(tmp_path):
    (tmp_path / fila.NOME_FORA_DO_AR).write_text("{quebrado", encoding="utf-8")
    agora = datetime(2026, 12, 18, 7, 34)
    assert fila.anotar_acervo_fora_do_ar(tmp_path, agora) == fila.ForaDoAr(agora, False)
    assert json.loads((tmp_path / fila.NOME_FORA_DO_AR).read_text(encoding="utf-8")) == {
        "desde": "2026-12-18T07:34:00", "avisado": None}


# ---- limite de meses novos por período (decisão de 18/12/2026) -------------------------------


def test_acervo_tem_no_maximo_3_meses_novos_por_rodada():
    nomes = [f"1999-{n:02}" for n in range(1, 13)]
    assert fila.MESES_POR_RODADA == 6 and fila.MESES_COM_OCR_POR_RODADA == 3
    assert fila.novos({}, nomes, fila.MESES_POR_RODADA) == ["1999-01", "1999-02", "1999-03"]


def test_s3_tem_6_meses_novos_por_rodada():
    nomes = [f"2005-{n:02}" for n in range(1, 13)]
    assert fila.novos({}, nomes, fila.MESES_POR_RODADA) == [f"2005-{n:02}" for n in range(1, 7)]


def test_na_virada_o_acervo_e_o_s3_completam_os_6_meses():
    nomes = [f"2003-{n:02}" for n in range(9, 13)] + [f"2004-{n:02}" for n in range(1, 13)]
    estado = {"2003-09": {"situacao": "baixado"}, "2003-10": {"situacao": "baixado"}}
    assert fila.novos(estado, nomes, fila.MESES_POR_RODADA) == [
        "2003-11", "2003-12", "2004-01", "2004-02", "2004-03", "2004-04"]


def test_com_o_limite_do_acervo_cheio_a_rodada_nao_pula_para_2004():
    # Um mês do acervo que nunca foi tentado não pode ficar para trás de meses do S3.
    nomes = [f"2003-{n:02}" for n in range(8, 13)] + [f"2004-{n:02}" for n in range(1, 5)]
    assert fila.novos({}, nomes, fila.MESES_POR_RODADA) == ["2003-08", "2003-09", "2003-10"]


def test_pendentes_do_acervo_nao_ocupam_as_vagas_dos_novos():
    nomes = [f"1999-{n:02}" for n in range(1, 13)]
    estado = {"1999-01": {"situacao": "baixado"},
              **{f"1999-{n:02}": {"situacao": "falha", "tentativas": 0} for n in range(2, 8)}}
    assert fila.proximos(estado, nomes, fila.MESES_POR_RODADA) == [
        "1999-02", "1999-03", "1999-04", "1999-05", "1999-06", "1999-07", "1999-08", "1999-09", "1999-10"]


@pytest.mark.parametrize(("quantidade", "esperado"), [
    (1, ["2003-11"]),
    (2, ["2003-11", "2003-12"]),
    (4, ["2003-11", "2003-12", "2004-01", "2004-02"]),
    (10, ["2003-11", "2003-12"] + [f"2004-{n:02}" for n in range(1, 9)]),
])
def test_meses_manual_muda_o_total_e_o_acervo_continua_com_no_maximo_3(quantidade, esperado):
    nomes = ["2003-11", "2003-12"] + [f"2004-{n:02}" for n in range(1, 13)]
    assert fila.novos({}, nomes, quantidade) == esperado
    assert fila.novos({}, [f"2000-{n:02}" for n in range(1, 13)], quantidade) == \
        [f"2000-{n:02}" for n in range(1, min(quantidade, 3) + 1)]


def test_a_rodada_automatica_pede_devagar_e_espera_entre_os_meses(cfg, monkeypatch):  # noqa: F811
    r = Roteiro(monkeypatch)
    ritmos, esperas = [], []
    original = lh.capturar

    def capturar(*args, **kwargs):
        ritmos.append((kwargs.get("pausa"), kwargs.get("variacao_da_pausa")))
        return original(*args, **kwargs)

    monkeypatch.setattr(lh, "capturar", capturar)
    monkeypatch.setattr(lh, "_esperar_entre_meses", esperas.append)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--automatico", "--meses", "3"]) == 0
    assert len(r.chamadas) == 3
    assert ritmos == [(fila.PAUSA_ENTRE_PEDIDOS, fila.VARIACAO_DA_PAUSA)] * 3
    assert esperas == [fila.PAUSA_ENTRE_MESES] * 2  # entre os meses, não antes do primeiro
    # O lote manual segue no ritmo de antes.
    ritmos.clear()
    assert lh.main(["--de", "2005-01", "--ate", "2005-01", "--so-baixar"]) == 0
    assert ritmos == [(None, None)]
