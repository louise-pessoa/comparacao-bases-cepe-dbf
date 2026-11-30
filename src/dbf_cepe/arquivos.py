"""Troca atômica de arquivos (`os.replace`) que tolera o Windows.

No Windows, o antivírus, o indexador de busca ou a sincronização (OneDrive) costumam abrir um
arquivo logo depois de gravado e segurá-lo por instantes. Nesse intervalo, trocar o arquivo
temporário pelo definitivo dá "Acesso negado" (WinError 5) ou "em uso" (WinError 32). Em vez de
derrubar a rodada, a troca espera um pouco e tenta de novo.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)

# Esperas em segundos antes de cada nova tentativa (cerca de 8 s ao todo).
ESPERAS_AO_TROCAR = (0.1, 0.25, 0.5, 1.0, 2.0, 4.0)


def trocar(origem: Path, destino: Path) -> None:
    """`os.replace(origem, destino)` com novas tentativas quando o arquivo está preso por outro
    programa. Se continuar preso depois de todas as esperas, o `PermissionError` sobe."""
    for espera in ESPERAS_AO_TROCAR:
        try:
            os.replace(origem, destino)
            return
        except PermissionError as erro:
            log.debug("%s preso por outro programa (%s); nova tentativa em %.2fs", Path(destino).name, erro, espera)
            time.sleep(espera)
    log.warning("%s continua preso por outro programa (antivírus, OneDrive, editor aberto?)", Path(destino).name)
    os.replace(origem, destino)  # última tentativa: se falhar, o erro sobe
