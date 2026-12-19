# Проверка на Windows

Нужны Git, Python 3.11+ и отдельный каталог на NTFS. Для импорта не нужны
Node, браузер, API-ключи или подписки. Храните локальные экспорты и журнал вне
публичного репозитория. Сохраняйте выгрузку под временным расширением и после
успешной записи переименовывайте в `.json`.

## Проверка входной папки

В PowerShell из каталога репозитория:

```powershell
$repo = (Get-Location).Path
$base = Join-Path $env:LOCALAPPDATA 'ProductRadar'
$inbox = Join-Path $base 'Inbox'
$history = Join-Path $base 'History'
$log = Join-Path $base 'Logs\intake.log'
$python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
& $python --version
New-Item -ItemType Directory -Force $inbox | Out-Null
Copy-Item "$repo\data\research\observations\2026-12-19-wildberries-*.json" $inbox
1..2 | ForEach-Object {
    powershell.exe -NoProfile -File "$repo\scripts\radar-inbox.ps1" -Python $python -Inbox $inbox -History $history -Log $log
    if ($LASTEXITCODE -ne 0) { throw 'Импорт не прошёл; проверь журнал.' }
}
Get-ChildItem $history -Filter '*.json'
Get-Content $log -Tail 8
```

В чистом каталоге будет ровно один файл: первый запуск `inserted`, второй
`unchanged`. Дополнительная проверка в тестовом каталоге: невалидный JSON
должен вернуть код 1 и не менять историю. Импортер не удаляет файлы из Inbox.
Если команда `python` ведёт к заглушке Microsoft Store, укажите путь к реально
установленному `python.exe`.

## Playwright MCP или встроенный браузер

Если Playwright MCP ещё не настроен, на ПК с Node добавьте в конфиг Codex
и перезапустите клиент. Не дублируйте существующую секцию:

```toml
[mcp_servers.playwright]
command = "npx.cmd"
args = ["-y", "@playwright/mcp@latest"]
```

Сначала откройте `https://example.com` через Playwright MCP и запросите
`browser_snapshot`: ожидается заголовок Example Domain. Это проверяет именно
MCP, а не только наличие Node. Не используйте отдельные профили для обхода
блокировки и не передавайте cookies. Используйте обычное окно браузера, без
маскировки. Проверьте правила площадки перед автоматизацией.

Для одного живого прогона откройте ту же выдачу и проверьте регион, запрос,
сортировку и доступность выборки. В `browser_evaluate` передайте поле
`function`: `() => (SOURCE)(OPTIONS)`, где SOURCE — содержимое
[`wildberries-browser.js`](../collectors/wildberries-browser.js), а OPTIONS —
объект с `query: "органайзер для кухни"`, `region: "Москва"`,
`sort: "По популярности"`, `collector: "playwright_mcp"` и `limit: 20`.
Режим `format: "json"` сохраняет результат как JSON, если он предусмотрен
версией MCP. Используйте только поле результата, не всю обёртку инструмента.

Во встроенном браузере передайте этот же исходный текст как функцию
в API read-only DOM evaluate, а объект параметров отдельным аргументом
(`collector: "embedded_browser"`). Если браузер не предоставляет evaluate,
можно перенести проверенные карточки вручную с `collector: "manual_browser"`
по формату первого снимка. Ничего не импортируйте при CAPTCHA, 403/429,
безрезультатной загрузке или неизвестной разметке. Не пытайтесь обойти защиту,
не опрашивайте фоновые API и не публикуйте пустой снимок.

## Регулярный локальный импорт

В Планировщике можно настроить запуск `powershell.exe` от своего пользователя
со следующими аргументами (подставьте фактические абсолютные пути):

```text
-NoProfile -File "D:\ProductRadar-Data\scripts\radar-inbox.ps1" -Python "C:\Path\To\python.exe" -Inbox "D:\ProductRadar-Local\Inbox" -History "D:\ProductRadar-Local\History" -Log "D:\ProductRadar-Local\Logs\intake.log"
```

Отключите параллельный запуск. Запустите задачу вручную и проверьте
`Get-ScheduledTaskInfo -TaskName 'ProductRadar Inbox'` (код `LastTaskResult = 0`),
журнал и число файлов. Планировщик импортирует уже подготовленные снимки.
Он **не** открывает браузер сам, не настраивается этим репозиторием и не
отправляет данные в GitHub. Отдельно повторите живой сбор в другой день
при одинаковом контексте. Автономный доступ к витрине не подтверждён.

Справка: [Playwright MCP](https://github.com/microsoft/playwright-mcp),
[Планировщик Windows](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/schtasks-create).
