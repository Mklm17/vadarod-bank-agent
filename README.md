# vadarod-bank-agent

AI-агент для бизнес-банка ИП (хакатон VADAROD).

В шаге 0 чат отправляет сообщение в FastAPI через `POST /api/chat` и показывает тестовый ответ. Справа расположен каркас кабинета ИП.

## Запуск на Windows

Выполните из корня репозитория в PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m uvicorn main:app --reload
```

Откройте [локальный чат](http://127.0.0.1:8000) и отправьте «Привет, ты работаешь?». Для тестового ответа API-ключ не нужен. Когда команда подключит модель, локальные настройки можно будет создать по шаблону `.env.example`.

## Материалы команды

- [Пошаговый план разработки](docs/development-plan.md)
- [Презентация VADAROD Payment Control](VADAROD_Payment_Control.pptx)
