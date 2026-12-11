@echo off
rem Download automatico do lote historico, para o Agendador de Tarefas do Windows
rem (docs/uso.md, "Download automatico"). Cada execucao baixa os 3 proximos meses que faltam;
rem o processamento continua manual. O log fica em logs\pipeline.log.
cd /d "%~dp0.."
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m ferramentas.lote_historico --automatico %*
exit /b %ERRORLEVEL%
