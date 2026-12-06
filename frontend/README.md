# 1nabiji — Новый фронтенд (`frontend/`)

Отдельная папка с обновлённым интерфейсом (без изменений в `client/` и `backend/`).

## Как запустить с текущим бэкендом

Бэкенд уже поддерживает переменную окружения `CLIENT_UI_DIR`:

```powershell
$env:CLIENT_UI_DIR = "D:\PycharmProject\DuckTape\frontend"
$env:PYTHONPATH = "backend;contracts"
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

После запуска:
- Чат покупок + история переписки: `http://127.0.0.1:8000/`
- Кабинет семьи (лимиты, подтверждения, заказы): `http://127.0.0.1:8000/family`
