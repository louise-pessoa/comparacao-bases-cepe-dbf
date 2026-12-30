# Registra (ou remove) no Agendador de Tarefas do Windows o download automático do lote
# histórico (python -m ferramentas.lote_historico --automatico): todo dia, de manhã e à noite,
# no usuário atual. Cada execução baixa os próximos meses que faltam, só de 2004 em diante (12, sem OCR; acabados
# eles, a fila para: do acervo, só os dias dos atos citados, depois), com pausas entre os pedidos; o processamento é manual.
#
# Uso (PowerShell, da raiz do repositório; não precisa de administrador):
#   powershell -ExecutionPolicy Bypass -File ferramentas\agendar_download_historico.ps1                # 07:30 e 19:30
#   powershell -ExecutionPolicy Bypass -File ferramentas\agendar_download_historico.ps1 -Manha 06:00 -Noite 18:00
#   powershell -ExecutionPolicy Bypass -File ferramentas\agendar_download_historico.ps1 -Meses 6   # meses por rodada
#   powershell -ExecutionPolicy Bypass -File ferramentas\agendar_download_historico.ps1 -Remover
#
# Decisões:
#   - horários longe das 22h da rotina diária (agendar_rotina.ps1): as duas juntas dobram as
#     consultas ao site, e volume alto pode dar 403;
#   - roda só com o usuário com a sessão aberta (pode estar bloqueada): o proxy automático
#     (HTTPS_PROXY=auto) depende da sessão;
#   - PC desligado no horário: roda assim que possível (StartWhenAvailable);
#   - PC suspenso no horário: a tarefa o acorda (WakeToRun), e a rodada não o deixa suspender de
#     novo enquanto roda (ferramentas/download_automatico.py, sem_suspender_o_pc). Hibernado
#     também acorda se o Windows permitir "temporizadores de ativação" (Opções de energia);
#   - uma execução por vez (IgnoreNew) e no máximo 11 horas: os meses do acervo (1999 a 2003)
#     têm OCR e podem demorar; a própria rodada para de começar OCR novo em 9h30
#     (DURACAO_DA_RODADA) e termina avisando no GitHub; a trava de uma execução parada pelo limite
#     vence em 11h30 (ferramentas/download_automatico.py), antes da execução seguinte.
#   - 12 meses novos por rodada (decisão de 30/12/2026; o padrão do --automatico é 6): com a fila só
#     em 2004 em diante (S3 e site atual, sem OCR), a rodada de 12 meses leva cerca de 1h10, no ritmo
#     das pausas entre os pedidos (ferramentas/download_automatico.py), e os 275 meses acabam em
#     cerca de 12 dias. Do acervo, a rodada continua com no máximo 3 meses;
#   - mudou este arquivo? Rode-o de novo: a tarefa registrada não muda sozinha.

param(
    [string]$Manha = "07:30",
    [string]$Noite = "19:30",
    [ValidateRange(1, 24)][int]$Meses = 12,
    [switch]$Remover
)

$ErrorActionPreference = "Stop"
$NomeDaTarefa = "DBF CEPE - download do historico"

if ($Remover) {
    Unregister-ScheduledTask -TaskName $NomeDaTarefa -Confirm:$false
    Write-Host "Tarefa '$NomeDaTarefa' removida."
    exit 0
}

$Raiz = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Raiz ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Não achei $Python. Crie o ambiente virtual antes (README, 'Instalação')."
}
if (-not (Test-Path (Join-Path $Raiz ".env"))) {
    throw "Não achei o .env em $Raiz. Configure-o antes (README, 'Instalação')."
}

$Acao = New-ScheduledTaskAction -Execute $Python -Argument "-m ferramentas.lote_historico --automatico --meses $Meses" `
    -WorkingDirectory $Raiz
$Gatilhos = @((New-ScheduledTaskTrigger -Daily -At $Manha), (New-ScheduledTaskTrigger -Daily -At $Noite))
$Configuracao = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -WakeToRun -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 11)
$Usuario = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Principal = New-ScheduledTaskPrincipal -UserId $Usuario -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $NomeDaTarefa -Action $Acao -Trigger $Gatilhos -Settings $Configuracao `
    -Principal $Principal -Force `
    -Description "Baixa os próximos meses do histórico do Diário Oficial (python -m ferramentas.lote_historico --automatico --meses $Meses em $Raiz)." |
    Out-Null

Write-Host "Tarefa '$NomeDaTarefa' registrada: todo dia às $Manha e às $Noite, $Meses mês(es) por rodada, usuário $Usuario."
Write-Host "Para testar agora: Start-ScheduledTask -TaskName '$NomeDaTarefa'"
Write-Host "Andamento de cada execução: $(Join-Path $Raiz 'logs\pipeline.log') (bloco 'DOWNLOAD AUTOMÁTICO')"
