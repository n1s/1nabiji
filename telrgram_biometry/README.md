# Telegram Fingerprint Mini App

Простое Telegram Mini App для подтверждения биометрии по отпечатку пальца (`Telegram.WebApp.BiometricManager`, Bot API 7.2+) со статусом **ПОДТВЕРЖДЁН** / **НЕ ПОДТВЕРЖДЁН**.

## Файлы проекта
- `main.py` — сервер FastAPI + Telegram-бот (`aiogram 3`) + авто-туннель HTTPS (`cloudflared`)
- `static` — интерфейс Mini App (проверка отпечатка через `BiometricManager`)
- `.env` — токен бота и настройки (`WEBAPP_URL` можно оставить пустым — поднимется автоматически)
- `cloudflared.exe` — бинарник для автоматического HTTPS-туннеля

## Запуск

Просто запустите `main.py` (из PyCharm кнопкой Run или командой):

```powershell
D:\PycharmProject\DuckTape\.venv\Scripts\python.exe main.py
```

При пустом `WEBAPP_URL` приложение само поднимет публичный `https://...trycloudflare.com` туннель и настроит кнопку в боте.
Затем откройте бота в **мобильном Telegram** (на устройстве со сканером отпечатка) и отправьте `/start`.
