<#
Рабочий режим ПК владельца (18.12: разрешение владельца — пока работают агенты, компьютер занят только разработкой).
Владельцу по факту нужен Handy (голос); браузер, Telegram и VPN — только когда он подтвердит, что они нужны.

  deploy/pc-workmode.ps1 on                                 включить: нерабочие службы на паузу, нерабочие приложения закрыть
                                                             и не пускать, пока режим включён (один запрос UAC — службы)
  deploy/pc-workmode.ps1 off                                выключить: службы возвращены как было, слежение снято
  deploy/pc-workmode.ps1 allow browser|telegram|vpn|all     владелец подтвердил, что нужно: оставить и пускать
  deploy/pc-workmode.ps1 deny browser|telegram|vpn|all      закрыть и не пускать до allow или off
  deploy/pc-workmode.ps1 status                             что включено, что разрешено, что закрыто
  deploy/pc-workmode.ps1 shortcuts                          два ярлыка на рабочем столе: «Рабочий режим ВКЛ» и «ВЫКЛ»
  deploy/pc-workmode.ps1 enforce                            один шаг слежения — его раз в минуту запускает планировщик

Правила безопасности: без ответа владельца его браузер, Telegram и VPN не трогаются (при включении все три разрешены);
приложение, запущенное агентом или автоматизацией (см. Test-AgentLaunched), не закрывается никогда; процессы разработки
(ZCode, Docker, WSL, git, Tailscale, sshd, Handy), системные и драйверные не трогаются и приоритета не меняют.
Приложение, которое заводится снова после пяти закрытий за 6 часов, больше не трогается (журнал говорит об этом).
Состояние — %LOCALAPPDATA%\bot_sanya\work-mode\state.json, журнал — work-mode.log рядом.
#>
[CmdletBinding()]
param(
  [Parameter(Position = 0)][string]$Action = '',
  [Parameter(Position = 1)][string]$Target = '',
  [switch]$Elevated
)

try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
trap { try { Add-Content -Path $LogPath -Value ("{0} ошибка: {1} (строка {2})" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $_.Exception.Message, $_.InvocationInfo.ScriptLineNumber) -Encoding UTF8 } catch {}; Write-Host "ошибка: $($_.Exception.Message)"; exit 1 }   # повышенный процесс пишет в журнал
$Dir = Join-Path $env:LOCALAPPDATA 'bot_sanya\work-mode'
$StatePath = Join-Path $Dir 'state.json'
$LogPath = Join-Path $Dir 'work-mode.log'
$Snapshot = Join-Path $Dir 'pc-workmode.ps1'
$TaskName = 'bot_sanya-work-mode'
$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

# Что закрывается всегда (пока режим включён) и что — только по отказу владельца.
# Запись «имя» или «имя|часть пути»: «*» — любое имя с этой частью пути. NVIDIA Overlay сюда не входит: NVIDIA App
# перезапускает его сам — выключается только в его настройках (NVIDIA App → «Настройки» → «Наложение»).
$CloseAlways = 'Discord', 'Update|\Discord\', 'steam', 'steamwebhelper', 'EpicGamesLauncher', 'EpicWebHelper',
  'BlueStacksServices', 'BlueStacks', 'HD-Player', 'YandexDisk2', 'OneDrive', 'CCXProcess', 'jusched'
$CloseByChoice = @{
  browser  = 'browser|\Yandex\', 'msedge', 'chrome', 'firefox', 'opera', 'brave', 'vivaldi', 'chromium'
  telegram = 'Telegram'
  vpn      = '*|\Program Files\MantaRay\', '*|\Cloudflare\Cloudflare WARP\', '*|\Program Files\Rapid VPN\'
}
$Categories = 'browser', 'telegram', 'vpn'
$CatName = @{ always = 'нерабочее'; browser = 'браузер'; telegram = 'Telegram'; vpn = 'VPN' }
$Never = 'ZCode', 'zcode-runtime-host', 'handy', 'msedgewebview2', 'Docker Desktop', 'com.docker.backend', 'com.docker.build',
  'docker', 'docker-agent', 'wsl', 'wslhost', 'wslservice', 'msrdc', 'vmmem', 'vmmemWSL', 'vmwp', 'vmms', 'bash', 'sh', 'git',
  'git-remote-https', 'ssh', 'scp', 'conhost', 'explorer', 'tailscaled', 'tailscale-ipn', 'tailscale', 'sshd', 'powershell', 'pwsh'
$IdlePriority = 'lghub_agent', 'lghub_system_tray', 'AnyDesk'          # остаются, но с самым низким приоритетом
$AgentShells = 'bash', 'sh'                                             # оболочки, из которых агент запускает процессы
$AgentTools = 'node', 'python', 'pythonw', 'powershell', 'pwsh', 'cmd'  # агентские, когда путь или командная строка упоминают zcode
$AutomationFlags = '--remote-debugging', '--headless', '--enable-automation'   # браузер автоматизации, не владельца
$PauseServices = 'WSearch', 'SysMain', 'DiagTrack', 'LGHUBUpdaterService', 'YandexBrowserService'   # на паузу, пока режим включён
$VpnServices = 'CloudflareWARP', 'RapidVPNHelper'                     # на паузу, только если владелец отказался от VPN

function Say($msg) {   # Write-Host, не Write-Output: функцию с Say вызывают в выражениях, и строки не должны попадать в возвращаемое значение
  Write-Host ("{0} {1}" -f (Get-Date -Format 'HH:mm:ss'), $msg)
  try { Add-Content -Path $LogPath -Value ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg) -Encoding UTF8 } catch {}
}

function Usage {
  @'
Рабочий режим ПК: deploy/pc-workmode.ps1 on | off | allow <browser|telegram|vpn|all> | deny <...> | status | shortcuts | enforce
'@ | Write-Output
}

function ConvertTo-Map($obj) {   # объект из JSON → хеш-таблица
  $h = @{}
  if ($obj) { foreach ($pr in $obj.PSObject.Properties) { $h[$pr.Name] = $pr.Value } }
  return $h
}

function New-State {
  $a = @{}; foreach ($c in $Categories) { $a[$c] = $true }
  [pscustomobject]@{ on = $false; since = $null; allowed = $a; services = @(); lastClosed = ''; lastClosedAt = $null;
    kills = @{}; gaveUp = @(); killsSince = $null; lastEnforce = $null }
}

function Load-State {
  if (Test-Path $StatePath) {
    try {
      $s = Get-Content -Raw -Encoding UTF8 $StatePath | ConvertFrom-Json
      $a = @{}; foreach ($c in $Categories) { $a[$c] = ($s.allowed.$c -ne $false) }
      return [pscustomobject]@{ on = ($s.on -eq $true); since = $s.since; allowed = $a; services = @($s.services | Where-Object { $_ });
        lastClosed = [string]$s.lastClosed; lastClosedAt = $s.lastClosedAt; kills = (ConvertTo-Map $s.kills);
        gaveUp = @($s.gaveUp | Where-Object { $_ }); killsSince = $s.killsSince; lastEnforce = $s.lastEnforce }
    } catch {}
  }
  New-State
}

function Save-State($s) {
  try {
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    $s | ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 $StatePath
  } catch { Say "не получилось записать состояние ($($_.Exception.Message))" }
}

function Test-Match($entry, $name, $path) {
  $parts = $entry.Split('|'); $n = $parts[0]; $part = ''
  if ($parts.Count -gt 1) { $part = $parts[1] }
  if ($n -ne '*' -and $n -ne $name) { return $false }
  return (-not $part -or $path -like "*$part*")
}

function Get-Category($p) {
  $name = $p.Name -replace '\.exe$', ''
  $path = [string]$p.ExecutablePath
  foreach ($e in $CloseAlways) { if (Test-Match $e $name $path) { return 'always' } }
  foreach ($cat in $Categories) { foreach ($e in $CloseByChoice[$cat]) { if (Test-Match $e $name $path) { return $cat } } }
  return $null
}

function Test-AgentLaunched($p, $byId) {   # запущено агентом или автоматизацией — не закрывается никогда
  # У процессов, которые агент пускает своим терминалом, цепочка до ZCode обрывается (породивший процесс уже завершился),
  # поэтому признак — оболочка bash/sh в родителях; инструмент (node, python, powershell) считается агентским, когда его
  # путь или командная строка упоминают zcode; браузер автоматизации — по флагам запуска.
  $cur = $p; $seen = @{}
  for ($d = 0; $d -lt 12 -and $cur; $d++) {
    $n = $cur.Name -replace '\.exe$', ''
    $path = [string]$cur.ExecutablePath
    $cmd = [string]$cur.CommandLine
    if ($n -match '^zcode' -or $path -match '\\\.zcode\\') { return $true }
    if ($d -eq 0) { foreach ($f in $AutomationFlags) { if ($cmd -like "*$f*") { return $true } } }
    if ($AgentShells -contains $n) { return $true }
    if ($AgentTools -contains $n -and ($path -match 'zcode' -or $cmd -match 'zcode')) { return $true }
    $ppid = [int]$cur.ParentProcessId
    if (-not $ppid -or $seen.ContainsKey($ppid) -or -not $byId.ContainsKey($ppid)) { return $false }
    $seen[$ppid] = $true
    $cur = $byId[$ppid]
  }
  return $false
}

function Add-Kills($s, $names) {   # счёт закрытий за 6 часов; приложение, которое заводится снова пять раз, больше не трогаем
  if (-not $s.killsSince -or ((Get-Date) - [datetime]$s.killsSince).TotalHours -gt 6) {
    $s.kills = @{}; $s.gaveUp = @(); $s.killsSince = (Get-Date).ToString('s')
  }
  foreach ($n in $names) {
    $k = 0
    if ($s.kills.ContainsKey($n)) { $k = [int]$s.kills[$n] }
    $k++; $s.kills[$n] = $k
    if ($k -ge 5 -and $s.gaveUp -notcontains $n) {
      $s.gaveUp = @($s.gaveUp) + $n
      Say "$n закрыт пять раз за 6 часов и заводится снова — больше не трогаю до off (счёт обнуляется через 6 часов)"
    }
  }
}

function Close-Apps($s) {
  $procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
  if (-not $procs.Count) { return }
  $byId = @{}
  foreach ($p in $procs) { $byId[[int]$p.ProcessId] = $p }
  $targets = @()
  foreach ($p in $procs) {
    $cat = Get-Category $p
    if (-not $cat -or ($cat -ne 'always' -and $s.allowed[$cat])) { continue }
    $n = $p.Name -replace '\.exe$', ''
    if ($Never -contains $n -or $s.gaveUp -contains $n) { continue }
    if (Test-AgentLaunched $p $byId) { continue }
    $targets += $p
  }
  if (-not $targets.Count) { return }
  $sig = (($targets | Group-Object Name | Sort-Object Name | ForEach-Object { "$($_.Name)×$($_.Count)" }) -join ', ')
  $graceful = $false
  foreach ($p in $targets) {   # сначала вежливо — окно с несохранённым успеет спросить
    $gp = Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue
    if ($gp -and $gp.MainWindowHandle -ne [IntPtr]::Zero) { [void]$gp.CloseMainWindow(); $graceful = $true }
  }
  $limit = (Get-Date).AddSeconds(6); $alive = @()
  if ($graceful) {
    do {
      Start-Sleep -Milliseconds 400
      $alive = @($targets | Where-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue })
    } while ($alive.Count -gt 0 -and (Get-Date) -lt $limit)
  } else { $alive = @($targets) }
  foreach ($p in $alive) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
  $again = ($sig -eq $s.lastClosed -and $s.lastClosedAt -and ((Get-Date) - [datetime]$s.lastClosedAt).TotalMinutes -le 30)
  if (-not $again) { Say "закрыто (нерабочее): $sig" }      # одно и то же приложение в журнал пишется раз в 30 минут
  $s.lastClosed = $sig; $s.lastClosedAt = (Get-Date).ToString('s')
  Add-Kills $s @($targets | ForEach-Object { $_.Name -replace '\.exe$', '' } | Sort-Object -Unique)
}

function Set-IdlePriority($class) {
  foreach ($n in $IdlePriority) {
    foreach ($gp in @(Get-Process -Name $n -ErrorAction SilentlyContinue)) {
      try { if ($gp.PriorityClass -ne $class) { $gp.PriorityClass = $class } } catch {}
    }
  }
}

function Restore-Record($r) {   # службе назад тип запуска и (если работала) запуск
  $mode = 'Automatic'
  if ($r.start -match '^(Automatic|Manual|Disabled|Boot|System)$') { $mode = [string]$r.start }
  try { Set-Service -Name $r.name -StartupType $mode -ErrorAction Stop }
  catch { Say "служба $($r.name): не вернуть тип запуска ($($_.Exception.Message))"; return }
  if ($r.running) { try { Start-Service -Name $r.name -ErrorAction Stop } catch { Say "служба $($r.name): не запустилась ($($_.Exception.Message))"; return } }
  Say "служба $($r.name): тип запуска возвращён ($mode)$(if ($r.running) { ', запущена' })"
}

function Sync-Services($s) {   # службы в соответствие режиму; нужно право администратора
  $paused = @($s.services | ForEach-Object { $_.name })
  $want = @($PauseServices)
  if (-not $s.allowed.vpn) { $want += $VpnServices }
  foreach ($name in $want) {
    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if (-not $svc) { continue }
    if ($paused -notcontains $name) {
      # Прежний тип запуска известно только из записи. Если службы уже выключена, а записи нет (потерялась) — вернём
      # Automatic: все службы списка на этом ПК по умолчанию «Авто» и работают.
      $was = [string]$svc.StartType; $ran = ($svc.Status -eq 'Running')
      if ($was -eq 'Disabled') { $was = 'Automatic'; $ran = $true; Say "служба ${name}: записи о прежнем типе запуска нет — при off верну Automatic" }
      $s.services = @($s.services) + [pscustomobject]@{ name = $name; start = $was; running = $ran }
      $paused += $name
    }
    if ([string]$svc.StartType -ne 'Disabled') {
      try { Set-Service -Name $name -StartupType Disabled -ErrorAction Stop }
      catch { Say "служба ${name}: не выключить автозапуск ($($_.Exception.Message))" }
    }
    if ($svc.Status -ne 'Stopped') {
      try { Stop-Service -Name $name -Force -ErrorAction Stop; Say "служба ${name}: остановлена до выключения режима" }
      catch { Say "служба ${name}: не остановить ($($_.Exception.Message))" }
    }
  }
  foreach ($r in @($s.services)) {   # VPN снова разрешили — его службы возвращаются
    if ($VpnServices -contains $r.name -and $s.allowed.vpn) {
      Restore-Record $r
      $s.services = @($s.services | Where-Object { $_.name -ne $r.name })
    }
  }
}

function Register-Watch {   # слежение раз в минуту — от имени владельца, с правами администратора, по снимку скрипта
  try {
    Copy-Item -LiteralPath $PSCommandPath -Destination $Snapshot -Force -ErrorAction Stop
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false -ErrorAction SilentlyContinue
    # schtasks.exe: расписание «каждую минуту», без даты окончания; от имени владельца, только пока он вошёл в систему,
    # с высшими правами. Register-ScheduledTask здесь не годился: 18.12 он дважды отчитался об успехе, а задачи не создал.
    $cmdline = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $Snapshot enforce -Elevated"
    $out = & schtasks.exe /create /tn $TaskName /tr $cmdline /sc minute /mo 1 /rl highest /f 2>&1
    if ($LASTEXITCODE -ne 0) { throw "schtasks: $($out -join ' ')" }
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
    Say "слежение зарегистрировано: задача $TaskName раз в минуту (состояние $($t.State))"
  } catch { Say "слежение не зарегистрировано ($($_.Exception.Message)) — приложения закрываются только командой enforce" }
}

function Invoke-Elevated($what) {   # один запрос UAC; повышенный процесс пишет в общий журнал — его и показываем
  $before = 0
  if (Test-Path $LogPath) { $before = @(Get-Content -LiteralPath $LogPath -Encoding UTF8).Count }
  $t0 = Get-Date
  try {
    $p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -WindowStyle Hidden -Wait -PassThru -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" $what -Elevated"
    $code = $p.ExitCode
    if (Test-Path $LogPath) { @(Get-Content -LiteralPath $LogPath -Encoding UTF8) | Select-Object -Skip $before | ForEach-Object { Write-Host $_ } }
    if ($code -ne 0) { Say "запрос прав администратора ($what): повышенный процесс завершился с кодом $code за $([int]((Get-Date) - $t0).TotalSeconds) с" }
    return $code
  } catch {   # владелец отказал на запросе или не ответил за 2 минуты (или аккаунт не администратор)
    Say "запрос прав администратора ($what): не дано через $([int]((Get-Date) - $t0).TotalSeconds) с — $($_.Exception.Message)"
    return -1
  }
}

function New-Shortcuts {   # два ярлыка на рабочем столе владельца: включить и выключить режим; окно остаётся с результатом
  $desktop = [Environment]::GetFolderPath('Desktop')
  $repo = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
  $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  $ws = New-Object -ComObject WScript.Shell
  foreach ($p in @(@('on', 'Рабочий режим ВКЛ.lnk'), @('off', 'Рабочий режим ВЫКЛ.lnk'))) {
    $lnk = $ws.CreateShortcut((Join-Path $desktop $p[1]))
    $lnk.TargetPath = $ps
    $lnk.Arguments = '-NoProfile -ExecutionPolicy Bypass -NoExit -Command "& ''' + $PSCommandPath + ''' ' + $p[0] + '"'
    $lnk.WorkingDirectory = $repo
    $lnk.Description = "Рабочий режим ПК (deploy/pc-workmode.ps1): $($p[0])"
    $lnk.Save()
    Say "ярлык: $(Join-Path $desktop $p[1])"
  }
  Say 'окно ярлыка остаётся открытым с результатом (ВКЛ спросит права администратора); закрыть — крестиком'
}

function Show-Status($s) {
  if ($s.on) { Write-Output "Рабочий режим: ВКЛЮЧЁН с $($s.since)" } else { Write-Output "Рабочий режим: выключен" }
  foreach ($c in $Categories) {
    Write-Output ("  {0,-9} {1}" -f $CatName[$c], $(if ($s.allowed[$c]) { 'разрешён' } else { 'закрыт и не пускается' }))
  }
  $paused = @($s.services | ForEach-Object { $_.name })
  Write-Output ("  Службы на паузе: " + $(if ($paused.Count) { $paused -join ', ' } else { 'нет' }))
  $task = $null
  try { $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue } catch {}
  # Задачу, зарегистрированную с правами администратора, из обычной сессии может быть не видно — судят по «пульсу»:
  # каждое срабатывание слежения ставит в состояние время (lastEnforce).
  if ($s.lastEnforce) {
    $age = ((Get-Date) - [datetime]$s.lastEnforce).TotalMinutes
    if ($age -le 3) { $watch = "работает: последняя проверка $(([datetime]$s.lastEnforce).ToString('HH:mm:ss'))" }
    else { $watch = "НЕ РАБОТАЕТ: последняя проверка $(([datetime]$s.lastEnforce).ToString('HH:mm:ss')) — включить заново: on (запрос UAC)" }
  } elseif ($task) { $watch = 'зарегистрировано, ещё не срабатывало' }
  elseif ($s.on) { $watch = 'не срабатывало — включить заново: on (запрос UAC)' }
  else { $watch = 'снят' }
  Write-Output "  Слежение (задача $TaskName, раз в минуту): $watch"
  Write-Output ("  Права администратора у этого запуска: " + $(if ($IsAdmin) { 'да' } else { 'нет (для on/off спросит UAC)' }))
  $scheme = ((powercfg /getactivescheme) 2>$null) -join ' '
  Write-Output ("  Схема питания: " + $(if ($scheme -match '8c5e7fda') { 'высокая производительность' } else { $scheme }))
  $procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
  $byId = @{}
  foreach ($p in $procs) { $byId[[int]$p.ProcessId] = $p }
  $rows = foreach ($p in $procs) {
    $cat = Get-Category $p
    if (-not $cat) { continue }
    if (Test-AgentLaunched $p $byId) { $verdict = 'запущено агентом — не трогается' }
    elseif ($cat -eq 'always' -or -not $s.allowed[$cat]) { $verdict = $(if ($s.on) { 'закрывается' } else { 'закрывалось бы при on' }) }
    else { $verdict = 'оставлено (разрешено)' }
    [pscustomobject]@{ App = "$($p.Name) [$($CatName[$cat])] — $verdict"; N = 1 }
  }
  if (@($rows).Count) { $rows | Group-Object App | ForEach-Object { Write-Output "  работает: $($_.Name) — $($_.Count) процесс(ов)" } }
  else { Write-Output '  Из закрываемых приложений сейчас ничего не работает.' }
}

$s = Load-State
switch ($Action) {
  'on' {
    if (-not $IsAdmin -and -not $Elevated) {
      $rc = Invoke-Elevated 'on'
      $s = Load-State     # повышенный процесс мог уже всё сделать и записать состояние — читаем его, а не устаревшую копию
      if ($rc -eq 0) { Show-Status $s; exit 0 }
      Say 'права администратора не даны — службы не трогаю; приложения закрываются, приоритеты ставятся'
    }
    if ($s.on) { Say 'рабочий режим уже был включён' }
    else {
      $s.on = $true; $s.since = (Get-Date).ToString('s')
      foreach ($c in $Categories) { $s.allowed[$c] = $true }
      $s.kills = @{}; $s.gaveUp = @(); $s.killsSince = $null     # новый период работы — счёт «заводится снова» с нуля
      Say 'рабочий режим включён; браузер, Telegram и VPN разрешены, пока владелец не ответил на вопрос'
    }
    if ($IsAdmin) { Sync-Services $s; Register-Watch }
    Save-State $s
    Close-Apps $s
    Set-IdlePriority([Diagnostics.ProcessPriorityClass]::Idle)
    Save-State $s
    Show-Status $s
  }
  'off' {
    if (-not $IsAdmin -and -not $Elevated) {
      $rc = Invoke-Elevated 'off'
      $s = Load-State
      if ($rc -eq 0) { Show-Status $s; exit 0 }
      Say 'права администратора не даны — службы и задача планировщика остались как были (запись о службах сохранена)'
    }
    if ($s.on) { $s.on = $false; Say 'рабочий режим выключен' }
    if ($IsAdmin) {
      foreach ($r in @($s.services)) { Restore-Record $r }
      $s.services = @()
      Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    }
    Save-State $s
    Set-IdlePriority([Diagnostics.ProcessPriorityClass]::Normal)
    Show-Status $s
  }
  { $_ -in 'allow', 'deny' } {
    $t = $Target.ToLower()
    $cats = @()
    if ($t -eq 'all') { $cats = $Categories } elseif ($Categories -contains $t) { $cats = @($t) } else { Usage; exit 2 }
    foreach ($c in $cats) { $s.allowed[$c] = ($Action -eq 'allow') }
    Save-State $s
    foreach ($c in $cats) {
      Say ("{0}: {1}" -f $CatName[$c], $(if ($Action -eq 'allow') { 'разрешён владельцем' } else { 'закрыт и не пускается, пока включён рабочий режим' }))
    }
    if ($s.on) {
      if ($IsAdmin) { Sync-Services $s }
      elseif ($cats -contains 'vpn') { Say 'службы VPN приведёт слежение в течение минуты (для них нужны права администратора)' }
      Close-Apps $s
      Save-State $s
    } else { Say 'рабочий режим сейчас выключен — при включении все три снова разрешены до ответа владельца' }
  }
  'status' { Show-Status $s }
  'shortcuts' { New-Shortcuts }
  'enforce' {
    if (-not $s.on) { exit 0 }
    if ($IsAdmin) { Sync-Services $s }
    Close-Apps $s
    Set-IdlePriority([Diagnostics.ProcessPriorityClass]::Idle)
    $s | Add-Member -NotePropertyName lastEnforce -NotePropertyValue (Get-Date).ToString('s') -Force   # «пульс» слежения
    Save-State $s
    exit 0
  }
  default { Usage; exit 2 }
}
exit 0
