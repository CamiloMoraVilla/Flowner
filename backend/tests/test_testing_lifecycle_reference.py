# ruff: noqa: S311  (semilla fija para casos reproducibles; no es criptografía)
"""Regresión del ciclo de vida completo de las tareas (crear, pausar, retomar, PATCH, pasar a
pruebas, aprobar, fallar, tablero de pruebas, lista y Gantt) contra un modelo de referencia ingenuo.

El modelo de abajo no usa `app.services`: lleva su propio calendario (festivos de la librería
`holidays`, país `CO`) y sus propias reglas, escritas día a día. Un fuzz con semilla fija manda
operaciones aleatorias por la API real y, tras cada una, compara la respuesta (código, detalle,
`conflict_day`, estado, fin, pausas, pruebas con `previous_cycle`, días hábiles pausados,
`is_overdue`) y la base de datos (invariantes de H4 y H6). El primer desacuerdo detiene la prueba
con el caso reproducible: semilla, número de operación, entradas, valor obtenido y esperado.

Reglas vigentes que sigue el modelo:

- El límite de 3 revisa los días hábiles desde el primer día hábil >= hoy; una candidata atrasada
  (En desarrollo con fin anterior a hoy) revisa hasta H = max(ese día, último fin de las otras
  tareas activas del responsable), y las atrasadas ocupan cupo hasta el último día evaluado.
- Una Programada con inicio <= hoy cuenta como En desarrollo aunque no se haya promovido.
- El líder puede cambiar el responsable de una tarea En pruebas (sin revisar el límite).
- PATCH de `start_date` no puede quedar antes del último resultado de prueba.
- `tests[].previous_cycle` es el resumen de la vuelta anterior, sin la lista de pausas.
- Los topes de 50 pruebas por tarea se prueban aparte (con las pruebas insertadas en la base).
- Fallar con el responsable desactivado (422) no se alcanza por la API: su sesión ya no es válida.
"""

import json
import random
import re
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta

import holidays
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models import Client, User
from app.models.audit import AuditLog
from app.models.task import Pause, Task, TestRun
from app.security import passwords
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL, PASSWORD, FakeClock

BASE_SEED = 20261201
SEEDS = range(5)  # cinco semillas: BASE_SEED + 0 ... BASE_SEED + 4
OPS_PER_SEED = 120

ONE_DAY = timedelta(days=1)
CATEGORY_DAYS = {1: 3, 2: 6, 3: 9, 4: 12}
ACTIVE = ("scheduled", "in_progress")
BOGOTA_OFFSET = timedelta(hours=5)  # el reloj de pruebas está en UTC; Bogotá es UTC-5 todo el año
SOLO_ADMIN_EMAIL = "soloadmin@empresa.co"
MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre"
WEEKDAYS = "lunes martes miércoles jueves viernes sábado domingo"

NOT_A_DEVELOPER = "El responsable debe ser un desarrollador activo."
NO_CLIENT = "El cliente no existe o está inactivo."
CANNOT_ASSIGN = "No tienes permiso para asignar tareas a otra persona."
CANNOT_EDIT = "Solo el responsable o el administrador pueden editar esta tarea."
NOT_FOUND = "Tarea no encontrada."
NOT_IN_PROGRESS = "Solo se puede pausar una tarea En desarrollo."
PAUSE_FUTURE = "La fecha de pausa no puede ser futura."
PAUSE_BEFORE_START = "La fecha de pausa no puede ser anterior al inicio de la tarea."
PAUSE_BEFORE_RESUME = "La fecha de pausa debe ser posterior a la última retoma."
NOT_PAUSED = "La tarea no está pausada."
RESUME_FUTURE = "La fecha de retoma no puede ser futura."
RESUME_TOO_EARLY = "La retoma debe ser al menos un día después de la pausa."
START_AFTER_PAUSE = "La fecha de inicio no puede ser posterior a una pausa registrada."
TASK_CLOSED = "No se puede editar una tarea cerrada."
CALENDAR_LOCKED = "No se puede cambiar el calendario de una tarea en pruebas o cerrada."
FIX_SHAPE = "Un Fix necesita sus días hábiles y no lleva categoría."
TASK_SHAPE = "Un Bot o una Migración necesita una categoría de 1 a 4 y no lleva días de Fix."
ONLY_ASSIGNEE_SENDS = "Solo el responsable puede pasar la tarea a pruebas."
ONLY_ASSIGNEE_REGISTERS = "Solo el responsable puede registrar el resultado de la prueba."
SEND_NOT_IN_PROGRESS = "Solo se puede pasar a pruebas una tarea En desarrollo."
SEND_FUTURE = "La fecha de ingreso a pruebas no puede ser futura."
SEND_BEFORE_START = "La fecha de ingreso a pruebas no puede ser anterior al inicio de la tarea."
SEND_BEFORE_RESUME = "La fecha de ingreso a pruebas no puede ser anterior a la última retoma."
NOT_IN_TESTING = "La tarea no está en pruebas."
CORRECTION_REQUIRED = "Los días de corrección son obligatorios cuando la prueba falla."
CORRECTION_ONLY_FAILED = "Los días de corrección solo se indican cuando la prueba falla."
RESULT_FUTURE = "La fecha del resultado no puede ser futura."
RESULT_BEFORE_ENTRY = "La fecha del resultado no puede ser anterior al ingreso a pruebas."
TOO_MANY_TESTS = "La tarea ya tiene el máximo de 50 pruebas."

_HOLIDAYS = frozenset(holidays.country_holidays("CO", years=range(2000, 2102)))
OMIT = object()  # «no mandar el campo»

MALFORMED = [
    "2026-02-30",
    "2026-1-1",
    "",
    " 2026-11-17",
    "2026-11-17T00:00:00",
    "17/11/2026",
    20261117,
    1.5,
    True,
    [],
    {},
    "2026-11-17 ",
    "1999-12-31",
    "2101-01-01",
    "2026-13-01",
    "abc",
    0,
    "2026-11-17\n",
]
TITLES = ["Bot ñandú", "  espacios  ", "Ünïcödé 🤖", "a", "x" * 200, "<b>html</b>"]


# --- Referencia ingenua de calendario ---------------------------------------------------------


def is_business(day: date) -> bool:
    return day.weekday() < 5 and day not in _HOLIDAYS


def first_business(day: date) -> date:
    while not is_business(day):
        day += ONE_DAY
    return day


def in_pause(day: date, pauses: list) -> bool:
    return any(a <= day and (b is None or day < b) for a, b in pauses)


def ref_end(start: date, days: int, pauses: list) -> date | None:
    """Fin día a día; None si hay una pausa abierta."""
    if any(b is None for _, b in pauses):
        return None
    day, worked = first_business(start), 0
    while True:
        if is_business(day) and not in_pause(day, pauses):
            worked += 1
            if worked == days:
                return day
        day += ONE_DAY


def count_business(first: date, last: date) -> int:
    count, day = 0, first
    while day <= last:
        if is_business(day):
            count += 1
        day += ONE_DAY
    return count


def days_in_testing(entered: date, until: date) -> int:
    """Días hábiles posteriores al ingreso hasta `until` inclusive."""
    return 0 if until <= entered else count_business(entered + ONE_DAY, until)


def paused_days(paused_on: date, resumed_on: date | None, today: date) -> int:
    last = today if resumed_on is None else resumed_on - ONE_DAY
    return 0 if today < paused_on or last < paused_on else count_business(paused_on, last)


def format_date_es(day: date) -> str:
    weekday = WEEKDAYS.split()[day.weekday()]
    return f"{weekday} {day.day} de {MONTHS.split()[day.month - 1]} de {day.year}"


def iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def parse_date(value) -> date | None | str:
    """Fecha válida del esquema, None si no viene, o 'BAD' si el esquema la rechaza."""
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return "BAD"
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return "BAD"
    return day if date(2000, 1, 1) <= day <= date(2100, 12, 31) else "BAD"


def diff(a, b, path: str = "") -> list:
    if type(a) is not type(b):
        return [(path, a, b)]
    if isinstance(a, dict):
        out = []
        for key in sorted(set(a) | set(b), key=str):
            if key not in a:
                out.append((f"{path}/{key}", "<falta>", b[key]))
            elif key not in b:
                out.append((f"{path}/{key}", a[key], "<falta>"))
            else:
                out += diff(a[key], b[key], f"{path}/{key}")
        return out
    if isinstance(a, list | tuple):
        if len(a) != len(b):
            return [(f"{path}[len]", len(a), len(b))]
        return [
            d for i, (x, y) in enumerate(zip(a, b, strict=True)) for d in diff(x, y, f"{path}[{i}]")
        ]
    return [] if a == b else [(path, a, b)]


# --- Modelo de referencia ---------------------------------------------------------------------


class Model:
    """Reglas del ciclo de vida. Cada operación devuelve (código, mensaje o tarea, extras) y solo
    cambia el modelo si tiene éxito. Un mensaje `None` significa «cualquier detalle» (el contrato no
    fija el texto), y una tupla, «cualquiera de estos»."""

    def __init__(self, users: dict, clients: dict, today: Callable[[], date]) -> None:
        self.users, self.clients, self.today = users, clients, today
        self.tasks: dict[int, dict] = {}
        self.next_id = 1

    # -- cupo ----------------------------------------------------------------------------------

    def eff(self, task: dict, today: date) -> str:
        if task["status"] == "scheduled" and task["start"] <= today:
            return "in_progress"
        return task["status"]

    def active_others(self, assignee: int, exclude: int | None) -> list[dict]:
        return [
            o
            for o in self.tasks.values()
            if o["assignee"] == assignee and o["status"] in ACTIVE and o["id"] != exclude
        ]

    def occupies(self, other: dict, day: date, today: date) -> bool:
        if other["end"] is None or not is_business(day) or day < other["start"]:
            return False
        if in_pause(day, other["pauses"]):
            return False
        if day <= other["end"]:
            return True
        return self.eff(other, today) == "in_progress" and other["end"] < today

    def candidate_days(self, assignee, start, end, pauses, today, status, exclude) -> list[date]:
        """Desde el primer día hábil >= hoy; una candidata atrasada llega hasta H."""
        last = end
        if status == "in_progress" and end < today:
            ends = [o["end"] for o in self.active_others(assignee, exclude)]
            last = max([first_business(today), *ends])
        days, day = [], max(start, today)
        while day <= last:
            if is_business(day) and not in_pause(day, pauses):
                days.append(day)
            day += ONE_DAY
        return days

    def limit_error(self, assignee, days, today, exclude):
        others = self.active_others(assignee, exclude)
        for day in days:
            if sum(1 for o in others if self.occupies(o, day, today)) >= 3:
                name = self.users[assignee]["name"]
                message = f"{name} ya tiene 3 tareas activas el {format_date_es(day)}."
                return 409, message, {"conflict_day": day.isoformat()}
        return None

    # -- vistas --------------------------------------------------------------------------------

    def days_of(self, task: dict) -> int:
        return CATEGORY_DAYS[task["category"]] if task["type"] == "bot" else task["fix_days"]

    def view(self, task: dict, today: date) -> dict:
        pauses, total = [], 0
        for paused_on, resumed_on in task["pauses"]:
            n = paused_days(paused_on, resumed_on, today)
            total += n
            pauses.append(
                {"paused_on": iso(paused_on), "resumed_on": iso(resumed_on), "business_days": n}
            )
        tests = []
        for run in sorted(task["tests"], key=lambda r: r["entered"]):
            summary = None
            if run["prev"] is not None:
                summary = {k: v for k, v in run["prev"].items() if k != "pauses"}
            tests.append(
                {
                    "entered_on": iso(run["entered"]),
                    "resolved_on": iso(run["resolved"]),
                    "result": run["result"],
                    "correction_days": run["corr"],
                    "previous_cycle": summary,
                    "business_days": days_in_testing(run["entered"], run["resolved"] or today),
                }
            )
        status = self.eff(task, today)
        return {
            "id": task["id"],
            "title": task["title"],
            "description": task["description"],
            "type": task["type"],
            "category": task["category"],
            "fix_days": task["fix_days"],
            "development_days": self.days_of(task),
            "priority": task["priority"],
            "status": status,
            "start_date": iso(task["start"]),
            "end_date": iso(task["end"]),
            "is_overdue": status == "in_progress"
            and task["end"] is not None
            and task["end"] < today,
            "client": {"id": task["client"], "name": self.clients[task["client"]]["name"]},
            "assignee": {"id": task["assignee"], "name": self.users[task["assignee"]]["name"]},
            "pauses": pauses,
            "paused_business_days": total,
            "tests": tests,
            "closed_on": iso(task.get("closed_on")),
            "closed_outcome": "delivered" if task["status"] == "closed" else None,
        }

    def testing_board(self) -> list[dict]:
        today, items = self.today(), []
        for task in self.tasks.values():
            if task["status"] == "testing":
                run = next(r for r in task["tests"] if r["result"] is None)
                items.append(
                    (
                        (run["entered"], task["id"]),
                        {
                            "task": self.view(task, today),
                            "entered_on": iso(run["entered"]),
                            "business_days_in_testing": days_in_testing(run["entered"], today),
                        },
                    )
                )
        return [item for _, item in sorted(items, key=lambda x: x[0])]

    def normalized(self) -> dict[int, dict]:
        today, out = self.today(), {}
        for task_id, task in self.tasks.items():
            copy = deepcopy(task)
            copy["status"] = self.eff(copy, today)
            copy["pauses"] = [tuple(p) for p in copy["pauses"]]
            out[task_id] = copy
        return out

    # -- operaciones ---------------------------------------------------------------------------

    def create(self, actor: int, body: dict, start_date: date):
        today, user = self.today(), self.users[actor]
        assignee = body.get("assignee_id") or actor
        if assignee != actor and not user["admin"]:
            return 403, CANNOT_ASSIGN, {}
        who = self.users.get(assignee)
        if who is None or not who["active"] or not who["dev"]:
            return 422, NOT_A_DEVELOPER, {}
        client = self.clients.get(body["client_id"])
        if client is None or not client["active"]:
            return 422, NO_CLIENT, {}
        days = CATEGORY_DAYS[body["category"]] if body["type"] == "bot" else body["fix_days"]
        start = first_business(start_date)
        end = ref_end(start, days, [])
        status = "scheduled" if start > today else "in_progress"
        found = self.limit_error(
            assignee,
            self.candidate_days(assignee, start, end, [], today, status, None),
            today,
            None,
        )
        if found:
            return found
        task = {
            "id": self.next_id,
            "title": body["title"].strip(),
            "description": body.get("description", ""),
            "type": body["type"],
            "category": body.get("category"),
            "fix_days": body.get("fix_days"),
            "priority": body.get("priority", "medium"),
            "status": status,
            "start": start,
            "end": end,
            "client": body["client_id"],
            "assignee": assignee,
            "closed_on": None,
            "pauses": [],
            "tests": [],
        }
        self.next_id += 1
        self.tasks[task["id"]] = task
        return 201, task, {"audit": "task.created"}

    def gate(self, actor: int, task_id: int, assignee_only: bool, message: str | None):
        task = self.tasks.get(task_id)
        if task is None:
            return None, (404, NOT_FOUND, {})
        if assignee_only:
            if actor != task["assignee"]:
                return None, (403, message, {})
        elif not (self.users[actor]["admin"] or actor == task["assignee"]):
            return None, (403, CANNOT_EDIT, {})
        copy = deepcopy(task)
        if copy["status"] == "scheduled" and copy["start"] <= self.today():
            copy["status"] = "in_progress"  # promoción antes de operar sobre la tarea
        return copy, None

    def pause(self, actor: int, task_id: int, day: date | None):
        today = self.today()
        task, error = self.gate(actor, task_id, False, None)
        if error:
            return error
        if task["status"] != "in_progress":
            return 409, NOT_IN_PROGRESS, {}
        day = day or today
        resumes = [b for _, b in task["pauses"] if b is not None]
        if day > today:
            return 422, PAUSE_FUTURE, {}
        if day < task["start"]:
            return 422, PAUSE_BEFORE_START, {}
        if resumes and day <= max(resumes):
            return 422, PAUSE_BEFORE_RESUME, {}
        if len(task["pauses"]) >= 100:
            return 409, "La tarea ya tiene el máximo de 100 pausas.", {}
        task["pauses"].append((day, None))
        task.update(status="paused", end=None)
        self.tasks[task_id] = task
        return 200, task, {"audit": "task.paused"}

    def resume(self, actor: int, task_id: int, day: date | None):
        today = self.today()
        task, error = self.gate(actor, task_id, False, None)
        if error:
            return error
        if task["status"] != "paused":
            return 409, NOT_PAUSED, {}
        day = day or today
        paused_on = next(a for a, b in task["pauses"] if b is None)
        date_error = (
            RESUME_FUTURE if day > today else RESUME_TOO_EARLY if day <= paused_on else None
        )
        who = self.users[task["assignee"]]
        if not who["active"] or not who["dev"]:
            # El orden con las validaciones de fecha no está fijado: cualquiera de los dos mensajes.
            return 422, tuple(m for m in (NOT_A_DEVELOPER, date_error) if m), {}
        if date_error:
            return 422, date_error, {}
        pauses = [(a, day if b is None else b) for a, b in task["pauses"]]
        end = ref_end(task["start"], self.days_of(task), pauses)
        days = self.candidate_days(
            task["assignee"], task["start"], end, pauses, today, "in_progress", task_id
        )
        found = self.limit_error(task["assignee"], days, today, task_id)
        if found:
            return found
        task.update(pauses=pauses, end=end, status="in_progress")
        self.tasks[task_id] = task
        return 200, task, {"audit": "task.resumed"}

    def patch(self, actor: int, task_id: int, changes: dict):
        today = self.today()
        task, error = self.gate(actor, task_id, False, None)
        if error:
            return error
        if task["status"] == "closed":
            return 409, TASK_CLOSED, {}
        given = {k: v for k, v in changes.items() if v is not None}
        if task["type"] == "fix" and "category" in given:
            return 422, FIX_SHAPE, {}
        if task["type"] == "bot" and "fix_days" in given:
            return 422, TASK_SHAPE, {}
        current = {
            "title": task["title"],
            "description": task["description"],
            "client_id": task["client"],
            "priority": task["priority"],
            "assignee_id": task["assignee"],
            "start_date": task["start"],
            "category": task["category"],
            "fix_days": task["fix_days"],
        }
        given = {k: v for k, v in given.items() if v != current[k]}
        if "assignee_id" in given and not self.users[actor]["admin"]:
            return 403, CANNOT_ASSIGN, {}
        calendar = [f for f in ("start_date", "category", "fix_days") if f in given]
        if task["status"] == "testing" and calendar:
            return 409, CALENDAR_LOCKED, {}
        if "client_id" in given:
            client = self.clients.get(given["client_id"])
            if client is None or not client["active"]:
                return 422, NO_CLIENT, {}
        new_assignee = given.get("assignee_id")
        if new_assignee is not None:
            who = self.users.get(new_assignee)
            if who is None or not who["active"] or not who["dev"]:
                return 422, NOT_A_DEVELOPER, {}
        before = deepcopy(task)
        for field, key in (("title", "title"), ("description", "description")):
            if key in given:
                task[field] = given[key]
        if "client_id" in given:
            task["client"] = given["client_id"]
        if "priority" in given:
            task["priority"] = given["priority"]
        for key in ("category", "fix_days"):
            if key in given:
                task[key] = given[key]
        if new_assignee is not None:
            task["assignee"] = new_assignee
        # En pruebas el líder solo puede cambiar el responsable: sin recalcular ni revisar cupo.
        if task["status"] != "testing" and (calendar or new_assignee is not None):
            start = task["start"]
            if "start_date" in given:
                start = first_business(given["start_date"])
                resolved = [r["resolved"] for r in task["tests"] if r["resolved"] is not None]
                if resolved and start < max(resolved):
                    return 422, None, {}  # el contrato no fija este mensaje
                if any(a < start for a, _ in task["pauses"]):
                    return 422, START_AFTER_PAUSE, {}
                task["start"] = start
            if task["status"] == "paused":
                task["end"] = None
            else:
                task["end"] = ref_end(start, self.days_of(task), task["pauses"])
                task["status"] = "scheduled" if start > today else "in_progress"
                days = self.candidate_days(
                    task["assignee"],
                    start,
                    task["end"],
                    task["pauses"],
                    today,
                    task["status"],
                    task_id,
                )
                found = self.limit_error(task["assignee"], days, today, task_id)
                if found:
                    return found
        fields = ("title", "description", "client", "priority", "assignee", "start", "category")
        fields += ("fix_days", "end", "status")
        changed = any(before[f] != task[f] for f in fields)
        self.tasks[task_id] = task
        return 200, task, {"audit": "task.updated" if changed else None}

    def send(self, actor: int, task_id: int, day: date | None):
        today = self.today()
        task, error = self.gate(actor, task_id, True, ONLY_ASSIGNEE_SENDS)
        if error:
            return error
        if task["status"] != "in_progress":
            return 409, SEND_NOT_IN_PROGRESS, {}
        day = day or today
        resumes = [b for _, b in task["pauses"] if b is not None]
        resolved = [r["resolved"] for r in task["tests"] if r["resolved"] is not None]
        problems = []
        if day > today:
            problems.append(SEND_FUTURE)
        if day < task["start"]:
            problems.append(SEND_BEFORE_START)
        if resumes and day < max(resumes):
            problems.append(SEND_BEFORE_RESUME)
        if resolved and day < max(resolved):
            problems.append(None)  # ingreso anterior al último resultado: el texto no está fijado
        if problems:
            return 422, (None if None in problems else problems[0]), {}
        task["status"] = "testing"
        task["tests"].append(
            {
                "entered": day,
                "resolved": None,
                "result": None,
                "corr": None,
                "prev": None,
                "by": None,
            }
        )
        self.tasks[task_id] = task
        return 200, task, {"audit": "task.sent_to_testing"}

    def snapshot(self, task: dict, today: date) -> dict:
        total = sum(paused_days(a, b, today) for a, b in task["pauses"])
        return {
            "type": task["type"],
            "category": task["category"],
            "fix_days": task["fix_days"],
            "start_date": iso(task["start"]),
            "end_date": iso(task["end"]),
            "paused_business_days": total,
            "pauses": [{"paused_on": iso(a), "resumed_on": iso(b)} for a, b in task["pauses"]],
        }

    def result(self, actor: int, task_id: int, result: str, day: date | None, correction):
        today = self.today()
        task, error = self.gate(actor, task_id, True, ONLY_ASSIGNEE_REGISTERS)
        if error:
            return error
        run = next((r for r in task["tests"] if r["result"] is None), None)
        if task["status"] != "testing" or run is None:
            return 409, NOT_IN_TESTING, {}
        if result == "failed" and correction is None:
            return 422, CORRECTION_REQUIRED, {}
        if result == "passed" and correction is not None:
            return 422, CORRECTION_ONLY_FAILED, {}
        day = day or today
        if day > today:
            return 422, RESULT_FUTURE, {}
        if day < run["entered"]:
            return 422, RESULT_BEFORE_ENTRY, {}
        if result == "passed":
            run.update(result="passed", resolved=day, by=actor)
            task["status"] = "closed"
            task["closed_on"] = day
            self.tasks[task_id] = task
            return 200, task, {"audit": "task.test_passed"}
        snapshot = self.snapshot(task, today)
        start = first_business(day)
        end = ref_end(start, correction, [])
        status = "scheduled" if start > today else "in_progress"
        days = self.candidate_days(task["assignee"], start, end, [], today, status, task_id)
        found = self.limit_error(task["assignee"], days, today, task_id)
        if found:
            return found
        task.update(pauses=[], type="fix", category=None, fix_days=correction)
        task.update(start=start, end=end, status=status)
        run.update(result="failed", resolved=day, corr=correction, prev=snapshot, by=actor)
        self.tasks[task_id] = task
        return 200, task, {"audit": "task.test_failed"}


# --- Fuzz -------------------------------------------------------------------------------------


class Sim:
    def __init__(
        self,
        index: int,
        engine: Engine,
        login: Callable[..., TestClient],
        fake_clock: FakeClock,
        ids: dict[str, int],
        password_hash: str,
    ) -> None:
        self.seed = BASE_SEED + index
        self.rnd = random.Random(self.seed)
        self.engine, self.login, self.clock = engine, login, fake_clock
        with Session(engine) as db:
            solo = User(
                name="Solo Admin",
                email=SOLO_ADMIN_EMAIL,
                password_hash=password_hash,
                is_admin=True,
                is_developer=False,
            )
            clients = [Client(name="Cliente 1"), Client(name="Cliente 2")]
            clients.append(Client(name="Cliente inactivo", is_active=False))
            db.add_all([solo, *clients])
            db.flush()
            ids = {**ids, SOLO_ADMIN_EMAIL: solo.id}
            self.client_ids = [c.id for c in clients]
            db.commit()
        names = {
            ADMIN_EMAIL: ("Líder", True, True),
            DEV_EMAIL: ("Desarrollador 1", False, True),
            DEV2_EMAIL: ("Desarrollador 2", False, True),
            SOLO_ADMIN_EMAIL: ("Solo Admin", True, False),
        }
        self.users = {}
        for email, (name, admin, dev) in names.items():
            self.users[ids[email]] = {
                "name": name,
                "email": email,
                "admin": admin,
                "dev": dev,
                "active": True,
            }
        self.admin = ids[ADMIN_EMAIL]
        self.togglable = [ids[DEV_EMAIL], ids[DEV2_EMAIL]]
        clients_info = {
            self.client_ids[0]: {"name": "Cliente 1", "active": True},
            self.client_ids[1]: {"name": "Cliente 2", "active": True},
            self.client_ids[2]: {"name": "Cliente inactivo", "active": False},
        }
        self.model = Model(self.users, clients_info, self.today)
        self.sessions: dict[int, tuple[datetime, TestClient]] = {}
        self.op = 0
        self.ctx: dict = {}
        self.clock.current = datetime(2026, 11, 2, 14, 0, tzinfo=UTC) + timedelta(
            days=self.rnd.randint(0, 20), hours=self.rnd.randint(0, 9)
        )

    # -- utilidades ----------------------------------------------------------------------------

    def today(self) -> date:
        return (self.clock.current - BOGOTA_OFFSET).date()

    def fail(self, what: str, **info) -> None:
        pytest.fail(
            f"[semilla {self.seed}, operación {self.op}] {what}\n"
            f"  contexto: {self.ctx}\n  detalle: {info}",
            pytrace=False,
        )

    def client_for(self, uid: int) -> TestClient:
        found = self.sessions.get(uid)
        if found is None or self.clock.current - found[0] > timedelta(minutes=90):
            self.sessions[uid] = (self.clock.current, self.login(self.users[uid]["email"]))
        return self.sessions[uid][1]

    def request(self, actor: int, method: str, url: str, **kwargs):
        try:
            return self.client_for(actor).request(method, url, **kwargs)
        except Exception as error:  # una excepción del servidor también es una diferencia
            self.fail("la API lanzó una excepción", url=url, error=repr(error))

    def dump(self) -> dict:
        """Estado de la base en la forma del modelo y la auditoría de tareas."""
        tod = self.today()
        with Session(self.engine) as db:
            tasks = {}
            for t in db.scalars(select(Task).order_by(Task.id)):
                status = t.status
                if status == "scheduled" and t.start_date <= tod:
                    status = "in_progress"  # la promoción no es un cambio de datos
                tasks[t.id] = {
                    "id": t.id,
                    "title": t.title,
                    "description": t.description,
                    "type": t.type,
                    "category": t.category,
                    "fix_days": t.fix_days,
                    "priority": t.priority,
                    "status": status,
                    "start": t.start_date,
                    "end": t.end_date,
                    "client": t.client_id,
                    "assignee": t.assignee_id,
                    "closed_on": t.closed_on,
                    "pauses": [],
                    "tests": [],
                }
            for p in db.scalars(select(Pause).order_by(Pause.paused_on, Pause.id)):
                tasks[p.task_id]["pauses"].append((p.paused_on, p.resumed_on))
            for r in db.scalars(select(TestRun).order_by(TestRun.entered_on, TestRun.id)):
                tasks[r.task_id]["tests"].append(
                    {
                        "entered": r.entered_on,
                        "resolved": r.resolved_on,
                        "result": r.result,
                        "corr": r.correction_days,
                        "prev": r.previous_cycle,
                        "by": r.registered_by_id,
                    }
                )
            audits = (
                db.scalar(
                    select(func.count()).select_from(AuditLog).where(AuditLog.action.like("task.%"))
                )
                or 0
            )
            last = db.execute(
                select(AuditLog.action, AuditLog.user_id, AuditLog.entity_id, AuditLog.detail)
                .where(AuditLog.action.like("task.%"))
                .order_by(AuditLog.id.desc())
                .limit(1)
            ).first()
        return {"tasks": tasks, "audits": audits, "last_audit": tuple(last) if last else None}

    # -- comparaciones -------------------------------------------------------------------------

    def date_choice(self, anchors: list):
        """(valor a mandar o OMIT, fecha interpretada por el esquema)."""
        rnd, today = self.rnd, self.today()
        r = rnd.random()
        if r < 0.30:
            return OMIT, None
        if r < 0.34:
            return None, None
        if r < 0.40:
            value = rnd.choice(MALFORMED)
            return value, parse_date(value)
        if r < 0.42:
            value = rnd.choice(["2000-01-01", "2100-12-31", "2099-12-31"])
            return value, parse_date(value)
        real = [a for a in anchors if a is not None]
        pool = [today, today - ONE_DAY, today + ONE_DAY, today + timedelta(days=2)]
        pool += real + [a + ONE_DAY for a in real] + [a - ONE_DAY for a in real]
        if rnd.random() < 0.5:
            chosen = rnd.choice(pool)
        elif rnd.random() < 0.5:
            chosen = today - timedelta(days=rnd.randint(0, 40))
        else:
            chosen = today + timedelta(days=rnd.randint(-15, 15))
        return chosen.isoformat(), chosen

    def compare_view(self, got: dict, task: dict, where: str = "respuesta") -> None:
        got = deepcopy(got)
        got.pop("created_at", None)
        for item in (*got["pauses"], *got["tests"]):
            item.pop("id", None)
        for item in got["tests"]:
            item.setdefault("previous_cycle", None)
        found = diff(got, self.model.view(task, self.today()))
        if found:
            self.fail(f"{where} distinta del modelo", diferencias=found[:5])

    def check_response(self, response, outcome: tuple) -> None:
        code, payload, extra = outcome
        if response.status_code == 500:
            self.fail("error 500", cuerpo=response.text[:300])
        if response.status_code != code:
            self.fail(
                "código HTTP distinto",
                obtenido=response.status_code,
                esperado=code,
                mensaje_esperado=payload if isinstance(payload, str | tuple) else None,
                cuerpo=response.text[:300],
            )
        body = response.json()
        if code in (200, 201):
            self.compare_view(body, payload)
            return
        if payload is not None:
            allowed = (payload,) if isinstance(payload, str) else tuple(payload)
            if body.get("detail") not in allowed:
                self.fail("mensaje distinto", obtenido=body.get("detail"), esperado=allowed)
        for key, value in extra.items():
            if key != "audit" and body.get(key) != value:
                self.fail("dato extra distinto", clave=key, obtenido=body.get(key), esperado=value)

    def violations(self, tasks: dict) -> set:
        """(responsable, día) con más de 3 tareas activas desde hoy hasta dentro de 150 días."""
        today, found = self.today(), set()
        by_assignee: dict[int, list] = {}
        for t in tasks.values():
            if t["status"] in ACTIVE and t["end"] is not None:
                by_assignee.setdefault(t["assignee"], []).append(t)
        for assignee, mine in by_assignee.items():
            for offset in range(151):
                day = today + timedelta(days=offset)
                if not is_business(day):
                    continue
                busy = 0
                for o in mine:
                    if day < o["start"] or in_pause(day, o["pauses"]):
                        continue
                    if day <= o["end"] or (o["status"] == "in_progress" and o["end"] < today):
                        busy += 1
                if busy > 3:
                    found.add((assignee, day))
        return found

    def check_invariants(self, tasks: dict) -> None:
        for task_id, t in tasks.items():
            open_runs = [r for r in t["tests"] if r["result"] is None]
            if (t["status"] == "testing") != (len(open_runs) == 1) or len(open_runs) > 1:
                self.fail("invariante: En pruebas <=> prueba abierta", tarea=task_id)
            if t["status"] == "closed" and open_runs:
                self.fail("invariante: Cerrada con prueba abierta", tarea=task_id)
            for r in t["tests"]:
                if r["result"] == "failed" and (r["corr"] is None or r["prev"] is None):
                    self.fail("invariante: fallida sin días o sin vuelta anterior", tarea=task_id)
                if r["result"] == "passed" and (r["corr"] is not None or r["prev"] is not None):
                    self.fail("invariante: aprobada con días o vuelta anterior", tarea=task_id)
                if r["resolved"] is not None and r["resolved"] < r["entered"]:
                    self.fail("invariante: resultado anterior al ingreso", tarea=task_id)
            failed = [r for r in t["tests"] if r["result"] == "failed"]
            if failed and (t["type"] != "fix" or t["category"] is not None):
                self.fail("invariante: tras una falla es Fix sin categoría", tarea=task_id)
            if failed and t["fix_days"] is None:
                self.fail("invariante: Fix sin días tras una falla", tarea=task_id)
            opens = [p for p in t["pauses"] if p[1] is None]
            if t["status"] == "paused":
                if len(opens) != 1 or t["end"] is not None:
                    self.fail("invariante: Pausada <=> pausa abierta y sin fin", tarea=task_id)
            else:
                if opens:
                    self.fail("invariante: pausa abierta sin estar Pausada", tarea=task_id)
                days = CATEGORY_DAYS[t["category"]] if t["type"] == "bot" else t["fix_days"]
                expected = ref_end(t["start"], days, t["pauses"])
                if expected != t["end"]:
                    self.fail(
                        "invariante: fin != cálculo", tarea=task_id, fin=t["end"], ref=expected
                    )

    def after_op(self, before: dict, outcome: tuple, response) -> None:
        """Compara la base con el modelo y comprueba que un rechazo no cambia ni audita."""
        code, _, extra = outcome
        after = self.dump()
        if code >= 400:
            if after != before:
                self.fail("una operación rechazada cambió la base o auditó", codigo=code)
        else:
            expected_audits = 1 if extra.get("audit") else 0
            if after["audits"] - before["audits"] != expected_audits:
                self.fail(
                    "registros de auditoría",
                    obtenido=after["audits"] - before["audits"],
                    esperado=extra.get("audit"),
                )
            if expected_audits and after["last_audit"][0] != extra["audit"]:
                self.fail("acción de auditoría", obtenida=after["last_audit"][0])
            self.check_audit_detail(after, extra.get("audit"))
            new = self.violations(after["tasks"]) - self.violations(before["tasks"])
            if new:
                self.fail("se superó el límite de 3 tareas activas", nuevos=sorted(new)[:4])
        found = diff(after["tasks"], self.model.normalized())
        if found:
            self.fail("la base difiere del modelo", diferencias=found[:6])
        self.check_invariants(after["tasks"])

    def check_audit_detail(self, after: dict, action: str | None) -> None:
        if action not in ("task.sent_to_testing", "task.test_passed", "task.test_failed"):
            return
        _, user_id, entity_id, detail = after["last_audit"]
        if isinstance(detail, str):
            detail = json.loads(detail)
        task = self.model.tasks[entity_id]
        run = task["tests"][-1]
        if action == "task.sent_to_testing":
            expected = {"date": iso(run["entered"])}
        elif action == "task.test_passed":
            expected = {
                "date": iso(run["resolved"]),
                "business_days": days_in_testing(run["entered"], run["resolved"]),
                "outcome": "delivered",
                "closed_on": iso(run["resolved"]),
            }
        else:
            expected = {
                "date": iso(run["resolved"]),
                "correction_days": run["corr"],
                "start_date": iso(task["start"]),
                "end_date": iso(task["end"]),
                "previous_cycle": run["prev"],
            }
        if detail != expected or user_id != task["assignee"]:
            self.fail("detalle de auditoría", obtenido=detail, esperado=expected, usuario=user_id)

    # -- listas --------------------------------------------------------------------------------

    def check_lists(self) -> None:
        rnd, today = self.rnd, self.today()
        board = self.client_for(self.admin).get("/testing")
        if board.status_code != 200:
            self.fail("GET /testing", codigo=board.status_code)
        got = []
        for item in board.json():
            item = deepcopy(item)
            item["task"] = self.stripped(item["task"])
            got.append(item)
        found = diff(got, self.model.testing_board())
        if found:
            self.fail("tablero de pruebas distinto", diferencias=found[:5])
        statuses = rnd.choice(
            [None, ["testing"], ["closed"], ["in_progress", "scheduled"], ["paused", "testing"]]
        )
        query = "/tasks?limit=500" + "".join(f"&status={s}" for s in statuses or [])
        response = self.client_for(self.admin).get(query)
        if response.status_code != 200:
            self.fail("GET /tasks", codigo=response.status_code, consulta=query)
        wanted = [
            t
            for t in self.model.tasks.values()
            if (self.model.eff(t, today) in statuses if statuses else t["status"] != "closed")
        ]
        wanted.sort(key=lambda t: (t["start"], t["id"]))
        if [t["id"] for t in response.json()] != [t["id"] for t in wanted]:
            self.fail("lista de tareas distinta", consulta=query)
        for item in response.json():
            self.compare_view(item, self.model.tasks[item["id"]], "elemento de la lista")

    def stripped(self, view: dict) -> dict:
        view = deepcopy(view)
        view.pop("created_at", None)
        for item in (*view["pauses"], *view["tests"]):
            item.pop("id", None)
        for item in view["tests"]:
            item.setdefault("previous_cycle", None)
        return view

    def check_gantt(self) -> None:
        rnd, today = self.rnd, self.today()
        weeks = rnd.choice([2, 4, 8])
        start = None
        query = f"/gantt?weeks={weeks}"
        if rnd.random() < 0.4:
            start = today + timedelta(days=rnd.randint(-40, 40))
            query += f"&from={start.isoformat()}"
        response = self.client_for(self.admin).get(query)
        if response.status_code != 200:
            self.fail("GET /gantt", codigo=response.status_code, cuerpo=response.text[:200])
        monday = (start or today) - timedelta(days=(start or today).weekday())
        if start is None:
            monday = (today - timedelta(days=today.weekday())) - timedelta(days=7)
        last_day = monday + timedelta(days=7 * weeks - 1)
        expected = {}
        for task_id, t in self.model.tasks.items():
            if self.model.eff(t, today) not in ("scheduled", "in_progress", "paused"):
                continue
            opened = next((a for a, b in t["pauses"] if b is None), None)
            if opened is not None:
                span_end = max(today, opened)
            else:
                span_end = t["end"]
                for _, resumed in t["pauses"]:
                    span_end = max(span_end, resumed - ONE_DAY)
                if t["end"] < today:
                    span_end = max(span_end, today)
            if span_end < monday or t["start"] > last_day:
                continue
            expected[task_id] = t
        got = {tv["id"]: tv for row in response.json()["rows"] for tv in row["tasks"]}
        if set(got) != set(expected):
            self.fail(
                "tareas del Gantt distintas",
                sobran=sorted(set(got) - set(expected)),
                faltan=sorted(set(expected) - set(got)),
                consulta=query,
            )
        for task_id, view in got.items():
            view = deepcopy(view)
            view.pop("segments", None)
            view.pop("lane", None)
            self.compare_view(view, expected[task_id], "tarea del Gantt")

    # -- operaciones ---------------------------------------------------------------------------

    def pick_task(self, kinds: tuple) -> int:
        rnd = self.rnd
        if not self.model.tasks or rnd.random() < 0.03:
            return rnd.choice([9999, 1])
        weighted = []
        for task_id, t in self.model.tasks.items():
            weighted += [task_id] * (6 if t["status"] in kinds else 1)
        return rnd.choice(weighted)

    def pick_actor(self, task: dict | None) -> int:
        """Casi siempre el responsable; a veces el líder o cualquier otra persona."""
        rnd = self.rnd
        r = rnd.random()
        if task is not None and r < 0.70:
            actor = task["assignee"]
        elif r < 0.82:
            actor = self.admin
        else:
            actor = rnd.choice(list(self.users))
        return actor if self.users[actor]["active"] else self.admin

    def run_op(self, actor: int, method: str, url: str, body, outcome: tuple | None) -> None:
        before = self.dump()
        kwargs = {} if body is None else {"json": body}
        response = self.request(actor, method, url, **kwargs)
        if outcome is None:  # el esquema debe rechazarla antes de cualquier regla
            if response.status_code != 422:
                self.fail(
                    "esperaba 422 de esquema",
                    obtenido=response.status_code,
                    cuerpo=response.text[:200],
                )
            if self.dump() != before:
                self.fail("un cuerpo inválido cambió la base")
            return
        self.check_response(response, outcome)
        self.after_op(before, outcome, response)

    def op_create(self, actor: int) -> None:
        rnd, today = self.rnd, self.today()
        kind = rnd.choices(["bot", "fix"], [70, 30])[0]
        value, parsed = self.date_choice([today + timedelta(days=rnd.randint(-12, 12))])
        if value is OMIT:
            parsed = today + timedelta(days=rnd.randint(-12, 12))
            value = parsed.isoformat()
        if value is None:
            parsed = "BAD"
        body = {
            "title": rnd.choice(TITLES),
            "type": kind,
            "start_date": value,
            "client_id": rnd.choices([*self.client_ids, 9999], [8, 8, 1, 1])[0],
            "priority": rnd.choice(["low", "medium", "high"]),
        }
        valid_shape = True
        if kind == "bot":
            body["category"] = rnd.randint(1, 4)
        elif rnd.random() < 0.9:
            body["fix_days"] = rnd.choice([1, 2, 3, 5, 8, 15, 40, 40, 1, 2, 3])
        else:
            body["fix_days"] = rnd.choice([0, 3651, True, 2.5, "3", -1])
            valid_shape = False
        r = rnd.random()
        if r < 0.35:
            body["assignee_id"] = rnd.choice([*self.users, 9999])
        elif r < 0.40:
            body["assignee_id"] = None
        self.ctx.update(op="create", actor=self.users[actor]["name"], body=body, today=today)
        outcome = None
        if parsed != "BAD" and valid_shape:
            outcome = self.model.create(actor, body, parsed)
        self.run_op(actor, "post", "/tasks", body, outcome)

    def op_date_action(self, kind: str) -> None:
        rnd, today = self.rnd, self.today()
        task_id = self.pick_task({"pause": ACTIVE, "resume": ("paused",), "send": ACTIVE}[kind])
        task = self.model.tasks.get(task_id)
        actor = self.pick_actor(task)
        anchors = []
        if task is not None:
            resumes = [b for _, b in task["pauses"] if b is not None]
            opened = [a for a, b in task["pauses"] if b is None]
            entered = [r["entered"] for r in task["tests"]]
            anchors = [
                task["start"],
                max(resumes) if resumes else None,
                opened[0] if opened else None,
                task["end"],
                entered[-1] if entered else None,
            ]
        value, parsed = self.date_choice(anchors)
        url = (
            f"/tasks/{task_id}/"
            + {"pause": "pause", "resume": "resume", "send": "send-to-testing"}[kind]
        )
        body = None
        if value is not OMIT:
            body = {"date": value}
        elif rnd.random() < 0.5:
            body = {}
        self.ctx.update(
            op=kind, actor=self.users[actor]["name"], tarea=task_id, body=body, today=today
        )
        outcome = None
        if parsed != "BAD":
            action = {
                "pause": self.model.pause,
                "resume": self.model.resume,
                "send": self.model.send,
            }
            outcome = action[kind](actor, task_id, parsed)
        self.run_op(actor, "post", url, body, outcome)

    def op_result(self, kind: str) -> None:
        rnd, today = self.rnd, self.today()
        task_id = self.pick_task(("testing",))
        task = self.model.tasks.get(task_id)
        actor = self.pick_actor(task)
        anchors = []
        if task is not None and task["tests"]:
            anchors = [task["tests"][-1]["entered"], task["start"]]
        value, parsed = self.date_choice(anchors)
        result = "passed" if kind == "pass" else "failed"
        body: dict = {"result": result}
        if rnd.random() < 0.03:
            result = rnd.choice(["PASSED", "ok", "", None, 1, True, "failed "])
            body["result"] = result
        if value is not OMIT:
            body["date"] = value
        correction = None
        bad = result not in ("passed", "failed")
        if result == "failed" or (result == "passed" and rnd.random() < 0.1):
            r = rnd.random()
            if r < 0.8:
                correction = rnd.choice([1, 2, 3, 4, 5, 7, 10, 20, 100])
            elif r < 0.9:
                correction = rnd.choice([0, 3651, True, 2.5, "3", -5, 10**30, [], {}])
                bad = (
                    bad
                    or not (isinstance(correction, int) and 0 < correction <= 3650)
                    or isinstance(correction, bool)
                )
            if r < 0.95:
                body["correction_days"] = correction
        if rnd.random() < 0.02:
            body["extra"] = 1
            bad = True
        self.ctx.update(
            op=kind, actor=self.users[actor]["name"], tarea=task_id, body=body, today=today
        )
        outcome = None
        if not bad and parsed != "BAD":
            outcome = self.model.result(actor, task_id, result, parsed, body.get("correction_days"))
        self.run_op(actor, "post", f"/tasks/{task_id}/test-result", body, outcome)

    def patch_body(self, task: dict | None, today: date) -> tuple[dict, dict | None]:
        """(cuerpo, cambios interpretados) o (cuerpo, None) si el esquema lo rechaza."""
        rnd = self.rnd
        body: dict = {}
        parsed: dict = {}
        keys = rnd.sample(
            ["title", "description", "client_id", "priority", "assignee_id", "start_date"]
            + ["category", "fix_days"],
            rnd.choice([0, 1, 1, 1, 2, 3]),
        )
        for key in keys:
            if key == "title":
                body[key] = rnd.choice([*TITLES, None])
                parsed[key] = body[key].strip() if body[key] else None
            elif key == "description":
                body[key] = rnd.choice(["", "otra", None])
                parsed[key] = body[key]
            elif key == "client_id":
                body[key] = rnd.choice([*self.client_ids, None, 9999])
                parsed[key] = body[key]
            elif key == "priority":
                body[key] = rnd.choice(["low", "medium", "high", None])
                parsed[key] = body[key]
            elif key == "assignee_id":
                body[key] = rnd.choice([*self.users, None, None])
                parsed[key] = body[key]
            elif key == "start_date":
                anchors = [task["start"]] if task else []
                if task:
                    anchors += [r["resolved"] for r in task["tests"] if r["resolved"]]
                value, day = self.date_choice(anchors)
                if value is OMIT:
                    day = today + timedelta(days=rnd.randint(-15, 15))
                    value = day.isoformat()
                if isinstance(day, date) and task:
                    resolved = [r["resolved"] for r in task["tests"] if r["resolved"]]
                    # Se evita el caso ambiguo: fecha escrita anterior al resultado cuyo día hábil
                    # ajustado ya no lo es.
                    if resolved and day < max(resolved) <= first_business(day):
                        day = first_business(day)
                        value = day.isoformat()
                body[key] = value
                parsed[key] = day
            elif key == "category":
                body[key] = rnd.choice([1, 2, 3, 4, None])
                parsed[key] = body[key]
            else:
                body[key] = rnd.choice([1, 2, 3, 8, 20, None])
                parsed[key] = body[key]
        if any(v == "BAD" for v in parsed.values()):
            return body, None
        return body, parsed

    def op_patch(self) -> None:
        today = self.today()
        task_id = self.pick_task(("in_progress", "scheduled", "paused", "testing"))
        task = self.model.tasks.get(task_id)
        actor = self.pick_actor(task)
        body, parsed = self.patch_body(task, today)
        self.ctx.update(
            op="patch", actor=self.users[actor]["name"], tarea=task_id, body=body, today=today
        )
        outcome = self.model.patch(actor, task_id, parsed) if parsed is not None else None
        self.run_op(actor, "patch", f"/tasks/{task_id}", body, outcome)

    def toggle_users(self) -> None:
        rnd = self.rnd
        if rnd.random() < 0.015:
            candidates = [u for u in self.togglable if self.users[u]["active"]]
            flip = False
        elif rnd.random() < 0.06:
            candidates = [u for u in self.togglable if not self.users[u]["active"]]
            flip = True
        else:
            return
        if candidates:
            uid = rnd.choice(candidates)
            self.users[uid]["active"] = flip
            with Session(self.engine) as db:
                db.execute(update(User).where(User.id == uid).values(is_active=flip))
                db.commit()
            self.sessions.pop(uid, None)

    # -- bucle ---------------------------------------------------------------------------------

    def step(self) -> None:
        rnd = self.rnd
        self.op += 1
        r = rnd.random()
        if r < 0.04:
            self.clock.advance(hours=rnd.randint(1, 6))
        elif r < 0.16:
            self.clock.advance(days=rnd.randint(1, 3), hours=rnd.randint(0, 5))
        elif r < 0.18:
            self.clock.advance(days=rnd.randint(4, 12))
        self.toggle_users()
        self.ctx = {}
        crowded = len(self.model.tasks) >= 8
        kind = rnd.choices(
            ["create", "pause", "resume", "patch", "send", "pass", "fail"],
            [18 if crowded else 60, 8, 9, 14, 16, 8, 14],
        )[0]
        if kind == "create":
            developers = [u for u in self.users if self.users[u]["dev"]]
            actor = rnd.choice(list(self.users)) if rnd.random() < 0.3 else rnd.choice(developers)
            self.op_create(actor if self.users[actor]["active"] else self.admin)
        elif kind in ("pause", "resume", "send"):
            self.op_date_action(kind)
        elif kind in ("pass", "fail"):
            self.op_result(kind)
        else:
            self.op_patch()
        if self.op % 8 == 0:
            self.check_lists()
            if self.op % 16 == 0:
                self.check_gantt()


@pytest.fixture
def fast_hash(monkeypatch: pytest.MonkeyPatch, engine: Engine, users: dict[str, int]) -> str:
    """Contraseñas con Argon2 barato: el fuzz abre cientos de sesiones y no prueba el acceso."""
    cheap = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    monkeypatch.setattr(passwords, "_hasher", cheap)
    hashed = cheap.hash(PASSWORD)
    with Session(engine) as db:
        db.execute(update(User).values(password_hash=hashed))
        db.commit()
    return hashed


@pytest.mark.parametrize("index", SEEDS)
def test_testing_lifecycle_matches_the_naive_reference(
    index, engine, users, login, fake_clock, fast_hash
):
    sim = Sim(index, engine, login, fake_clock, users, fast_hash)
    for _ in range(OPS_PER_SEED):
        sim.step()


# --- Casos dirigidos --------------------------------------------------------------------------


def test_test_limit_is_50_per_task(engine, users, login, fake_clock):
    with Session(engine) as db:
        client = Client(name="Cliente 1")
        db.add(client)
        db.commit()
        client_id = client.id
    admin = login(ADMIN_EMAIL)

    def late_task_with_runs(count: int) -> int:
        body = {
            "title": "t",
            "client_id": client_id,
            "type": "bot",
            "category": 4,
            "start_date": "2026-01-05",
        }
        response = admin.post("/tasks", json=body)
        assert response.status_code == 201, response.text
        task_id = response.json()["id"]
        with Session(engine) as db:
            for k in range(count):
                day = date(2026, 1, 6) + timedelta(days=k)
                db.add(
                    TestRun(
                        task_id=task_id,
                        entered_on=day,
                        result="passed",
                        resolved_on=day,
                        registered_by_id=users[ADMIN_EMAIL],
                        registered_at=fake_clock.current,
                    )
                )
            db.commit()
        return task_id

    # Con 49 pruebas todavía cabe la número 50.
    task_id = late_task_with_runs(49)
    response = admin.post(f"/tasks/{task_id}/send-to-testing")
    assert response.status_code == 200, response.text
    assert len(response.json()["tests"]) == 50

    # Con 50 ya no cabe otra: 409 y no cambia nada.
    other = late_task_with_runs(50)
    with Session(engine) as db:
        audits = db.scalar(select(func.count()).select_from(AuditLog))
    response = admin.post(f"/tasks/{other}/send-to-testing")
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == TOO_MANY_TESTS
    with Session(engine) as db:
        assert db.get(Task, other).status == "in_progress"
        assert db.scalar(select(func.count()).select_from(AuditLog)) == audits
        runs = db.scalar(select(func.count()).select_from(TestRun).where(TestRun.task_id == other))
        assert runs == 50
