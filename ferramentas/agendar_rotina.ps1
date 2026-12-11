# Registra (ou remove) no Agendador de Tarefas do Windows a rotina diária
# (ferramentas/rotina_diaria.py): terça a sábado, às 22h, no usuário atual.
#
# Uso (PowerShell, da raiz do repositório; não precisa de administrador):
#   powershell -ExecutionPolicy Bypass -File ferramentas\agendar_rotina.ps1            # registra às 22:00
#   powershell -ExecutionPolicy Bypass -File ferramentas\agendar_rotina.ps1 -Hora 21:30
#   powershell -ExecutionPolicy Bypass -File ferramentas\agendar_rotina.ps1 -Remover
#
# Decisões:
#   - roda só com o usuário com a sessão aberta (pode estar bloqueada): o G: do Drive, o proxy
#     automático (HTTPS_PROXY=auto) e a notificação na tela dependem da sessão;
#   - PC desligado ou sem sessão às 22h: roda assim que possível (StartWhenAvailable), e a
#     execução recupera os dias que faltaram; em suspensão, o Windows o acorda (WakeToRun);
#   - uma execução por vez (IgnoreNew) e no máximo 4 horas.

param(
    [string]$Hora = "22:00",
    [switch]$Remover
)

$ErrorActionPreference = "Stop"
$NomeDaTarefa = "DBF CEPE - rotina diaria"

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
    throw "Não achei o .env em $Raiz. Configure a PASTA_DBF antes (README, 'Instalação')."
}

$Acao = New-ScheduledTaskAction -Execute $Python -Argument "-m ferramentas.rotina_diaria" -WorkingDirectory $Raiz
$Gatilho = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Tuesday, Wednesday, Thursday, Friday, Saturday -At $Hora
$Configuracao = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)
$Usuario = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Principal = New-ScheduledTaskPrincipal -UserId $Usuario -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $NomeDaTarefa -Action $Acao -Trigger $Gatilho -Settings $Configuracao `
    -Principal $Principal -Force `
    -Description "Baixa e processa os cadernos do Diário Oficial (python -m ferramentas.rotina_diaria em $Raiz)." |
    Out-Null

Write-Host "Tarefa '$NomeDaTarefa' registrada: terça a sábado às $Hora, usuário $Usuario."
Write-Host "Para testar agora: Start-ScheduledTask -TaskName '$NomeDaTarefa'"
Write-Host "Resumo de cada execução: $(Join-Path $Raiz 'logs\rotina_diaria.log')"
