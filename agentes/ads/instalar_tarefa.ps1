# agentes\ads\instalar_tarefa.ps1 - instala (ou remove com -Remover) as DUAS tarefas do Agente Ads no Agendador do Windows.
#   "MZ Agente Ads - solicitar":  a cada 2 dias, 06:30: so PEDE os relatorios a Amazon e anota o horario (leva segundos).
#   "MZ Agente Ads - interpretar": a cada 2 dias, a partir das 07:30, tenta a cada 30 min por 5 h; so age quando TODOS os
#                                  relatorios ficaram prontos (senao sai na hora e tenta de novo). Idempotente: sem pedido = nao faz nada.
#   Sem IA: so script Python + e-mail de resumo. Freio: criar o arquivo agentes\ads\PARAR.
#   Ajuste os horarios conforme `python -m agentes.ads.agente_ads tempos` (o agente aprende quanto a Amazon demora).
param([string]$Solicitar = "06:30", [string]$Interpretar = "07:30", [int]$CadaDias = 2, [int]$TentarPorHoras = 5, [switch]$Remover)

$raiz = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$py = Join-Path $raiz "venv\Scripts\python.exe"
foreach ($n in "MZ Agente Ads - rodada", "MZ Agente Ads - solicitar", "MZ Agente Ads - interpretar") {
    if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $n -Confirm:$false }
}
if ($Remover) { "Tarefas do Agente Ads removidas."; exit 0 }
if (-not (Test-Path $py)) { throw "Python do venv nao encontrado em $py" }

$cfg = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew

$a1 = New-ScheduledTaskAction -Execute $py -Argument "-X utf8 -m agentes.ads.agente_ads solicitar rodada" -WorkingDirectory $raiz
$t1 = New-ScheduledTaskTrigger -Daily -DaysInterval $CadaDias -At $Solicitar
Register-ScheduledTask -TaskName "MZ Agente Ads - solicitar" -Action $a1 -Trigger $t1 -Settings $cfg `
    -Description "Agente Ads (Amazon 1): pede os relatorios de Ads e grava o horario (nao espera)" | Out-Null

$a2 = New-ScheduledTaskAction -Execute $py -Argument "-X utf8 -m agentes.ads.agente_ads interpretar rodada --confirmar" -WorkingDirectory $raiz
$t2 = New-ScheduledTaskTrigger -Daily -DaysInterval $CadaDias -At $Interpretar
$rep = New-ScheduledTaskTrigger -Once -At $Interpretar -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Hours $TentarPorHoras)
$t2.Repetition = $rep.Repetition
Register-ScheduledTask -TaskName "MZ Agente Ads - interpretar" -Action $a2 -Trigger $t2 -Settings $cfg `
    -Description "Agente Ads (Amazon 1): interpreta os relatorios quando prontos; negativa, baixa lance, pausa alvo; resumo por e-mail" | Out-Null

"Tarefas instaladas: 'solicitar' as $Solicitar e 'interpretar' as $Interpretar (tenta a cada 30 min por $TentarPorHoras h), a cada $CadaDias dia(s)."
