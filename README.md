# Scooter rebalancing

Прототип планирования перераспределения самокатов между парковками и отдельный набор бенчмарков для проверки маршрутов на синтетических сценариях.

## Состав

```text
services/
  optimizer/   генерация сценария, оптимизация и симуляция маршрутов
  benchmark/   сценарии, оценщик, базовые решения и тесты
frontend/      веб-карта города с маршрутами и таймлайном
```

Оптимизатор сопоставляет избыток и дефицит, ищет пути с помощью A*, распределяет задачи между фургонами генетическим алгоритмом и улучшает результат simulated annealing. При перекрытии дорог он моделирует перепланирование.

Оптимизатор принимает как собственные синтетические сценарии, так и вход бенчмарка. В режиме бенчмарка он строит план остановок по направленному графу и учитывает мгновенную погрузку. Маршруты между остановками и перекрытия обрабатывает оценщик бенчмарка: этот режим пока не проверяет собственный маршрутизатор и динамическое перепланирование оптимизатора. Формат и метрики описаны в [документации бенчмарка](services/benchmark/README.md).

## Визуализация

В `frontend/` лежит веб-карта: улицы, парковки, фургоны, маршруты, перекрытия и таймлайн. Запуск из корня репозитория:

```bash
docker compose up --build frontend
```

Откройте <http://localhost:8080>. Другой порт задаётся через `FRONTEND_PORT=8081`. В шапке можно выбрать один из трёх демо-сценариев или загрузить свои `Scenario .json` и `Evaluation .json` из бенчмарка. Подробности — в [README фронтенда](frontend/README.md).

## Запуск с uv

Нужны Python 3.15+ и [uv](https://docs.astral.sh/uv/). У каждого сервиса собственные виртуальное окружение и lock-файл. Команды выполняются из корня репозитория:

```bash
uv run --directory services/optimizer --locked python scooter_rebalancing.py --level easy --seed 42 --blocks 0 --out /tmp/optimizer-result.json
uv run --directory services/optimizer --locked python scooter_rebalancing.py --level easy --day-type weekend --day --out /tmp/day.json
uv run --directory services/benchmark --locked python benchmark.py solve cases/easy_morning_s11.json --output /tmp/benchmark-solution.json
uv run --directory services/benchmark --locked python benchmark.py evaluate cases/easy_morning_s11.json /tmp/benchmark-solution.json
# Сравнить оптимизатор с baseline на всём наборе:
uv run --directory services/benchmark --locked python benchmark.py run --optimizer ../optimizer/scooter_rebalancing.py --output /tmp/comparison.csv
```

При первом запуске `uv` создаёт окружение соответствующего сервиса. Все параметры доступны через `--help` у каждого скрипта. Оптимизатор по умолчанию запускает все уровни и записывает `results.json` в текущий каталог сервиса. Флаг `--day-type weekend` включает профиль выходных, `--day` прогоняет четыре перехода с переносом остатков, а режим бенчмарка учитывает ночную зарядку. Сценарии бенчмарка и результаты оценщика описаны в его README.

## Проверки

Каждый сервис использует собственные настройки Ruff. Из корня репозитория:

```bash
uv run --directory services/optimizer --locked ruff format --check .
uv run --directory services/optimizer --locked ruff check .
uv run --directory services/benchmark --locked ruff format --check .
uv run --directory services/benchmark --locked ruff check .
uv run --directory services/benchmark --locked python -m unittest discover -s . -p 'test_*.py' -v
uv run --directory services/optimizer --locked python -m unittest discover -s . -p 'test_*.py' -v
```

CI запускает эти проверки, синтаксическую проверку JavaScript и сборку Docker при push в `main` и pull request в `main`.

## Docker Compose

Из корня репозитория запустите фронтенд и оптимизатор:

```bash
mkdir -p results
export APP_UID=$(id -u) APP_GID=$(id -g)
docker compose up --build
```

Фронтенд откроется на <http://localhost:8080> и продолжит работать; оптимизатор завершится после расчёта. Остановить контейнеры можно через `docker compose down`, порт фронтенда меняется через `FRONTEND_PORT`.

Чтобы дополнительно запустить бенчмарк с его собственными baseline-алгоритмами:

```bash
docker compose --profile benchmark up --build
```

Все контейнеры запускаются без root. Переменные `APP_UID` и `APP_GID` задают владельца выходных файлов в соответствии с текущим пользователем (по умолчанию 1000:1000). Оптимизатор и бенчмарк завершаются после выполнения, фронтенд остаётся запущенным. Оптимизатор сохраняет сводку в `results/optimizer.json`, бенчмарк — в `results/baseline.csv`. Чтобы изменить каталог результатов, задайте `RESULTS_DIR`, например `RESULTS_DIR=/tmp/scooter-results docker compose up`.

Для запуска одной команды с собственными параметрами:

```bash
docker compose run --rm optimizer --level easy --seed 42 --blocks 0 --out /output/easy.json
docker compose run --rm benchmark solve cases/easy_morning_s11.json --output /output/solution.json
```

## Docker напрямую

Собирать образы из корня репозитория:

```bash
docker build -t scooter-frontend frontend
docker build -t scooter-optimizer services/optimizer
docker build -t scooter-benchmark services/benchmark
```

Примеры запуска с сохранением результатов в локальный каталог:

```bash
mkdir -p results
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/results:/output" scooter-optimizer --level easy --seed 42 --blocks 0 --quiet --out /output/optimizer.json
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/results:/output" scooter-benchmark solve cases/easy_morning_s11.json --output /output/solution.json
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/results:/output" scooter-benchmark evaluate cases/easy_morning_s11.json /output/solution.json
docker run --rm -p 8080:8080 scooter-frontend
```

Оптимизатор и бенчмарк — CLI-программы: контейнеры выполняют команду и завершаются. Фронтенд — статический HTTP-сервер на порту 8080, он работает до остановки контейнера.

Docker-образы и CI закреплены по digest: `optimizer` и `benchmark` используют Python 3.15.2, `frontend` — nginx-unprivileged. При обновлении базовых образов обновите digest в соответствующих Dockerfile и CI и повторно выполните проверки.
