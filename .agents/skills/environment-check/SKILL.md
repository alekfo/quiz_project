---
name: environment-check
description: Проверить готовность компьютера Windows или Linux к работе локальной команды QuizCrowd. Вызывать на новом рабочем месте, после переноса проекта или для диагностики профилей Codex, хука, Django и Playwright.
---

# Проверка окружения QuizCrowd

По умолчанию только чтение. Не печатай переменные окружения, содержимое .env, учётные данные, полный config пользователя или remote URL. Проверяй по возможностям задачи. Отсутствие браузера не блокирует консультацию или серверную проверку.

1. Найди корень через `git rev-parse --show-toplevel`. Из корня проверь `git status --short --branch`, наличие AGENTS.md, FRONTEND.md, конфигурации, хука и профилей. Не трогай рабочую ветку. Локальные файлы plans/agents_managment_plan.md, agent-team-architect и dev_server.md могут отсутствовать после клонирования. Для инфраструктурной задачи запроси доступ к действующей инструкции dev, если её нет.
2. Проверь `codex --version`, `git --version`, Python проектного окружения, `python -m django --version`, `python -m pip check` и `node --version`. На Linux используй python3, если python отсутствует. Для команды ниже нужен Python 3.11+ со стандартным tomllib. Используй интерпретатор с зависимостями проекта. На Windows это обычно .venv/Scripts/python.exe, на Linux .venv/bin/python.
3. Прочитай .codex/config.toml и .codex/agents/*.toml через tomllib. Для каждого профиля сверь name с именем файла, description и developer_instructions с ролью. Проверь JSON hooks.json и наличие команды для обеих ОС. Передай guard_bash.py синтетические JSON-входы с tool_input.command по stdin. Для git status ожидай пустой ответ, для Set-Content и git reset --hard ожидай deny. Никогда не выполняй строки из тестовых входов.
4. В доверенном проекте открой новую сессию. Проверь обнаружение шести профилей и навыков, фактическое делегирование на чтение и активацию хука в клиенте. Проверь в настройках доверие к изменённому хуку. Никогда не выдавай успешное чтение TOML за реальное делегирование. При несовместимости укажи конкретный пробел и используй режим из AGENTS.md.
5. Для Playwright проверь Node, Chrome и локальный пакет playwright-core. После разрешения на установку выполни подходящую команду вне дерева приложения. Версия 1.58.2 — проверенный вариант для данного стенда.

Windows PowerShell

```powershell
npm install --prefix "$env:LOCALAPPDATA/QuizCrowd/browser-qa" --ignore-scripts --no-audit --no-fund playwright-core@1.58.2
```

Linux

```sh
npm install --prefix "$HOME/.local/share/quizcrowd/browser-qa" --ignore-scripts --no-audit --no-fund playwright-core@1.58.2
```

Другой каталог пакета можно задать через QUIZ_BROWSER_HOME, путь к совместимому браузеру через QUIZ_BROWSER_EXE. Не добавляй абсолютные локальные пути в Git. По согласованному плану выполни [browser-check](../browser-check/SKILL.md). Отдельно укажи, если не проверены Playwright, тестовая БД или WebSocket.

В отчёте сгруппируй результаты по возможностям. Укажи, что работает, что заблокировано, что не проверено и какое минимальное действие требуется. Не меняй полномочия, зависимости или настройки рабочего места молча.
