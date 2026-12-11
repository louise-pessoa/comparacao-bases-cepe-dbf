"""Rotina diária: o mês em andamento e o anterior ainda não encerrado, o estado, a trava, o
resumo e a notificação. Sem rede: o mês (`rodar_mes`) e a notificação são trocados."""

from __future__ import annotations

import json
import os
import subprocess
from collections import Counter
from datetime import date
from dataclasses import replace
from pathlib import Path

import pytest

from dbf_cepe.config import Configuracao
from dbf_cepe.pipeline.lote import Destino
from dbf_cepe.pipeline.relatorio import ResumoRelatorio
# Como o Agendador roda (python -m ferramentas.rotina_diaria): a rotina importa ferramentas.lote_historico.
from ferramentas import lote_historico as lh
from ferramentas import rotina_diaria as rd

TERCA = date(2026, 12, 15)
SEGUNDA = date(2026, 12, 14)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # dados/rotina_diaria.json, a trava e dados/historico são relativos
    c = Configuracao(
        pasta_temp=tmp_path / "pendentes", pasta_cadernos=tmp_path / "cadernos", pasta_erros=tmp_path / "erros",
        pasta_ocr=tmp_path / "ocr", pasta_normalizados=tmp_path / "normalizados", pasta_logs=tmp_path / "logs",
        pasta_dbf=tmp_path / "dbf", rotina_diaria_ativa=True,
    )
    c.pasta_temp.mkdir()
    c.pasta_dbf.mkdir()
    return c


class Meses:
    """Troca o `rodar_mes`: registra cada chamada e devolve o mês com a parada pedida."""

    def __init__(self, monkeypatch, paradas: dict[str, str] | None = None, cadernos_de: tuple[date, ...] = ()):
        self.chamadas: list[tuple[str, date, bool, bool]] = []
        self.paradas = paradas or {}
        for dia in cadernos_de:  # manifesto com o caderno do dia, para o aviso de "nenhum caderno hoje"
            pasta = lh.pasta_do_mes(f"{dia:%Y-%m}")
            pasta.mkdir(parents=True, exist_ok=True)
            (pasta / "manifesto.json").write_text(
                json.dumps({"arquivos": {f"{dia:%Y%m%d}_ResumoDiario.pdf": {}}}), encoding="utf-8"
            )

        def rodar_mes(cfg, mes, executar_de_verdade, limpar=True, exigir_cadernos=True):
            assert executar_de_verdade
            self.chamadas.append((mes.nome, mes.ultimo_dia, limpar, exigir_cadernos))
            mes.parada = self.paradas.get(mes.nome, "")
            mes.resumo_gravacao = ResumoRelatorio(situacoes=Counter({"INÉDITO": 1, "CONFERIR DUPLICATA": 1}))
            mes.lote = Counter({Destino.CONCLUIDO: 1})
            return mes

        monkeypatch.setattr(lh, "rodar_mes", rodar_mes)


def test_mes_seguinte():
    assert rd.mes_seguinte(date(2026, 11, 1)) == date(2026, 12, 1)
    assert rd.mes_seguinte(date(2026, 12, 1)) == date(2027, 1, 1)


def test_estado_grava_le_e_recusa_ilegivel(tmp_path):
    caminho = tmp_path / "estado.json"
    assert rd.ler_estado(caminho) is None
    rd.gravar_estado(date(2027, 1, 1), caminho)
    assert rd.ler_estado(caminho) == date(2027, 1, 1)
    caminho.write_text("{", encoding="utf-8")
    with pytest.raises(rd.ErroDeUso, match="ilegível"):
        rd.ler_estado(caminho)


def test_trava_uma_execucao_por_vez(tmp_path):
    caminho = tmp_path / "rotina.lock"
    with rd.Trava(caminho):
        assert caminho.exists()
        with pytest.raises(rd.ErroDeUso, match="em andamento"), rd.Trava(caminho):
            pass
        assert caminho.exists()  # a recusa não apaga a trava de quem está rodando
    assert not caminho.exists()


def test_trava_abandonada_e_substituida(tmp_path):
    caminho = tmp_path / "rotina.lock"
    caminho.write_text("123", encoding="utf-8")
    velha = caminho.stat().st_mtime - rd.TRAVA_ABANDONADA_S - 1
    os.utime(caminho, (velha, velha))
    with rd.Trava(caminho):
        assert str(os.getpid()) in caminho.read_text(encoding="utf-8")


def test_mes_em_andamento_nao_limpa_nem_encerra(cfg, monkeypatch):
    m = Meses(monkeypatch, cadernos_de=(TERCA,))
    rd.gravar_estado(date(2026, 12, 1))
    execucao = rd.rodar(cfg, date(2026, 12, 1), TERCA)
    assert m.chamadas == [("2026-12", TERCA, False, False)]
    assert execucao.codigo == 0 and not execucao.encerrados and not execucao.avisos
    assert rd.ler_estado() == date(2026, 12, 1)


def test_mes_anterior_e_encerrado_na_primeira_execucao_depois_do_fim(cfg, monkeypatch):
    """Sábado 31/10 às 22h o mês não acabou; na terça, 03/11, outubro é encerrado."""
    m = Meses(monkeypatch, cadernos_de=(date(2026, 11, 3),))
    rd.gravar_estado(date(2026, 10, 1))
    execucao = rd.rodar(cfg, date(2026, 10, 1), date(2026, 11, 3))
    assert m.chamadas == [("2026-10", date(2026, 10, 31), True, True), ("2026-11", date(2026, 11, 3), False, False)]
    assert execucao.encerrados == ["2026-10"]
    assert rd.ler_estado() == date(2026, 11, 1)
    assert execucao.gravados == 2 and execucao.conferir == 2


def test_parada_no_mes_anterior_nao_segue_nem_encerra(cfg, monkeypatch):
    m = Meses(monkeypatch, paradas={"2026-10": "decreto reprovado"})
    rd.gravar_estado(date(2026, 10, 1))
    execucao = rd.rodar(cfg, date(2026, 10, 1), date(2026, 11, 3))
    assert [c[0] for c in m.chamadas] == ["2026-10"]
    assert execucao.codigo == 1 and execucao.parada == "decreto reprovado"
    assert rd.ler_estado() == date(2026, 10, 1)
    assert not execucao.avisos  # o aviso do caderno de hoje só sem parada


def test_aviso_sem_caderno_hoje_so_em_dia_de_publicacao(cfg, monkeypatch):
    Meses(monkeypatch)
    assert "nenhum caderno de hoje (15/12)" in rd.rodar(cfg, date(2026, 12, 1), TERCA).avisos[0]
    assert rd.rodar(cfg, date(2026, 12, 1), SEGUNDA).avisos == []


def test_rotina_que_comeca_no_mes_que_vem_nao_faz_nada(cfg, monkeypatch):
    m = Meses(monkeypatch)
    execucao = rd.rodar(cfg, date(2027, 1, 1), TERCA)
    assert m.chamadas == [] and "começa em 2027-01" in execucao.avisos[0]


def test_resumo_e_notificacao():
    ok = rd.Execucao(TERCA, meses=[lh.Mes(date(2026, 12, 1), lote=Counter({Destino.CONCLUIDO: 3}))])
    assert rd.texto_da_notificacao(ok) == ("Rotina DBF/CEPE: ok", "3 gravado(s) na base")
    assert rd.linhas_do_resumo(ok)[0].endswith("| OK")

    parou = rd.Execucao(TERCA, meses=[lh.Mes(date(2026, 12, 1), parada="similaridade 90%")])
    assert rd.texto_da_notificacao(parou) == ("Rotina DBF/CEPE: parou em 2026-12", "similaridade 90%")
    assert any("resolva o problema de 2026-12" in linha for linha in rd.linhas_do_resumo(parou))

    erro = rd.Execucao(TERCA, erro="PASTA_DBF não está definida")
    assert rd.texto_da_notificacao(erro)[0].endswith("erro") and erro.codigo == 2


def test_xml_da_notificacao_escapa_e_abre_o_resumo(tmp_path):
    xml = rd.xml_da_notificacao("A & B", "<x> \"y\"", tmp_path / "rotina diaria.log")
    assert "A &amp; B" in xml and "&lt;x&gt;" in xml
    assert 'launch="file://' in xml and "rotina%20diaria.log" in xml


def test_notificar_fora_do_windows_nao_chama_o_powershell():
    def nunca(*a, **k):
        raise AssertionError("não devia chamar")

    assert rd.notificar("t", "x", executar=nunca, plataforma="linux") is False


def test_notificar_no_windows(tmp_path):
    chamadas = []

    def executar(comando, **kwargs):
        chamadas.append((comando, kwargs["env"]))
        return subprocess.CompletedProcess(comando, 0, "", "")

    assert rd.notificar("Rotina: ok", "2 gravados", tmp_path / "r.log", executar=executar, plataforma="win32")
    comando, env = chamadas[0]
    assert comando[0] == "powershell" and "ToastNotificationManager" in comando[-1]
    assert "2 gravados" in env["NOTIFICACAO_XML"] and env["NOTIFICACAO_APP"].endswith("powershell.exe")

    def falha(comando, **kwargs):
        return subprocess.CompletedProcess(comando, 1, "", "sem WinRT")

    assert rd.notificar("t", "x", executar=falha, plataforma="win32") is False


# ----------------------------------------------------------------------------
# Linha de comando
# ----------------------------------------------------------------------------


@pytest.fixture
def notificacoes(monkeypatch):
    lista: list[tuple[str, str, Path | None]] = []
    monkeypatch.setattr(rd, "notificar", lambda titulo, texto, abrir=None: lista.append((titulo, texto, abrir)))
    return lista


def test_iniciar_e_situacao(cfg, monkeypatch, capsys):
    monkeypatch.setattr(rd, "carregar_configuracao", lambda: cfg)
    assert rd.main(["--situacao"], hoje=TERCA) == 0
    saida = capsys.readouterr().out
    assert "Ligada" in saida and "começaria em 2026-12" in saida
    assert rd.main(["--iniciar", "2027-01"], hoje=TERCA) == 0
    assert rd.ler_estado() == date(2027, 1, 1)
    assert rd.main(["--situacao"], hoje=TERCA) == 0
    assert "2027-01" in capsys.readouterr().out
    assert rd.main(["--iniciar", "2027-03"], hoje=TERCA) == 2  # longe demais


def test_main_desligada_nao_faz_nada(cfg, monkeypatch, notificacoes):
    m = Meses(monkeypatch)
    monkeypatch.setattr(rd, "carregar_configuracao", lambda: replace(cfg, rotina_diaria_ativa=False))
    assert rd.main([], hoje=TERCA) == 0
    assert m.chamadas == [] and notificacoes == [] and rd.ler_estado() is None
    assert "DESLIGADA" in (cfg.pasta_logs / rd.NOME_RESUMO).read_text(encoding="utf-8")


def test_main_sem_mes_anotado_comeca_no_mes_de_hoje_e_avisa(cfg, monkeypatch, notificacoes):
    m = Meses(monkeypatch, cadernos_de=(TERCA,))
    monkeypatch.setattr(rd, "carregar_configuracao", lambda: cfg)
    assert rd.main([], hoje=TERCA) == 0
    assert [c[0] for c in m.chamadas] == ["2026-12"] and rd.ler_estado() == date(2026, 12, 1)
    assert "nenhum mês anotado" in notificacoes[0][1]
    assert "lote_historico" in (cfg.pasta_logs / rd.NOME_RESUMO).read_text(encoding="utf-8")


def test_main_erro_de_configuracao_avisa_e_grava_o_resumo(cfg, monkeypatch, notificacoes):
    monkeypatch.setattr(rd, "carregar_configuracao", lambda: replace(cfg, pasta_dbf=None))
    assert rd.main([], hoje=TERCA) == 2
    assert "PASTA_DBF" in notificacoes[0][1]
    assert "| ERRO" in (cfg.pasta_logs / rd.NOME_RESUMO).read_text(encoding="utf-8")


def test_main_executa_grava_resumo_e_notifica(cfg, monkeypatch, notificacoes):
    Meses(monkeypatch, cadernos_de=(TERCA,))
    monkeypatch.setattr(rd, "carregar_configuracao", lambda: cfg)
    rd.gravar_estado(date(2026, 11, 1))
    assert rd.main([], hoje=TERCA) == 0
    resumo = (cfg.pasta_logs / rd.NOME_RESUMO).read_text(encoding="utf-8")
    assert "| OK" in resumo and "mês encerrado: 2026-11" in resumo and "python main.py --conferir" in resumo
    assert notificacoes == [("Rotina DBF/CEPE: ok", "2 gravado(s) na base; 2 para --conferir",
                             cfg.pasta_logs / rd.NOME_RESUMO)]
    assert rd.ler_estado() == date(2026, 12, 1)
    assert not rd.ARQUIVO_TRAVA.exists()


def test_main_recusa_pendentes_com_sobra_e_execucao_em_andamento(cfg, monkeypatch, notificacoes):
    m = Meses(monkeypatch)
    monkeypatch.setattr(rd, "carregar_configuracao", lambda: cfg)
    rd.gravar_estado(date(2026, 12, 1))
    (cfg.pasta_temp / "sobra.pdf").write_bytes(b"%PDF")
    assert rd.main([], hoje=TERCA) == 2
    assert "rodada anterior" in notificacoes[-1][1]
    (cfg.pasta_temp / "sobra.pdf").unlink()

    rd.ARQUIVO_TRAVA.parent.mkdir(parents=True, exist_ok=True)
    rd.ARQUIVO_TRAVA.write_text("1", encoding="utf-8")
    assert rd.main(["--sem-notificacao"], hoje=TERCA) == 2
    assert len(notificacoes) == 1 and m.chamadas == []
    assert rd.ARQUIVO_TRAVA.exists()  # a trava é de quem está rodando
