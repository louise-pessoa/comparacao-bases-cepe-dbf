"""Troca atômica que tolera o arquivo preso por outro programa (antivírus, OneDrive) no Windows."""

from __future__ import annotations

import json
import os

import pytest

from dbf_cepe import arquivos
from dbf_cepe.leitura.ocr import CacheOcr, PaginaOcr
from dbf_cepe.pipeline.registro import Registro


@pytest.fixture
def preso(monkeypatch):
    """Faz os próximos `n` os.replace falharem com "Acesso negado" (WinError 5), sem esperar."""
    original = os.replace
    estado = {"falhas": 0, "chamadas": 0}

    def replace(origem, destino):
        estado["chamadas"] += 1
        if estado["falhas"] > 0:
            estado["falhas"] -= 1
            raise PermissionError(13, "Acesso negado")
        original(origem, destino)

    monkeypatch.setattr(arquivos.os, "replace", replace)
    monkeypatch.setattr(arquivos.time, "sleep", lambda _: None)

    def prender(n: int) -> dict[str, int]:
        estado["falhas"] = n
        return estado

    return prender


def test_troca_na_nova_tentativa(tmp_path, preso):
    estado = preso(3)
    (tmp_path / "a.tmp").write_text("novo", encoding="utf-8")
    (tmp_path / "a").write_text("velho", encoding="utf-8")
    arquivos.trocar(tmp_path / "a.tmp", tmp_path / "a")
    assert (tmp_path / "a").read_text(encoding="utf-8") == "novo"
    assert not (tmp_path / "a.tmp").exists()
    assert estado["chamadas"] == 4


def test_preso_o_tempo_todo_levanta_e_avisa(tmp_path, preso, caplog):
    preso(len(arquivos.ESPERAS_AO_TROCAR) + 1)
    (tmp_path / "a.tmp").write_text("novo", encoding="utf-8")
    with pytest.raises(PermissionError):
        arquivos.trocar(tmp_path / "a.tmp", tmp_path / "a")
    assert "continua preso" in caplog.text


def test_outros_erros_nao_sao_repetidos(tmp_path, preso):
    estado = preso(0)
    with pytest.raises(FileNotFoundError):
        arquivos.trocar(tmp_path / "nao-existe", tmp_path / "a")
    assert estado["chamadas"] == 1


def test_registro_de_publicacoes_preso_e_gravado(tmp_path, preso):
    registro = Registro.carregar(tmp_path / "registro_publicacoes.json")
    preso(2)
    registro.salvar()
    assert json.loads((tmp_path / "registro_publicacoes.json").read_text("utf-8"))["publicacoes"] == []


def test_cache_do_ocr_preso_e_gravado(tmp_path, preso):
    cache = CacheOcr(tmp_path / "cache")
    preso(2)
    cache.guardar({"pdf": "x", "pagina": 1}, PaginaOcr("texto", (), "5.0"))
    assert cache.obter({"pdf": "x", "pagina": 1}).texto == "texto"
