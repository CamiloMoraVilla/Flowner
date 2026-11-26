# ruff: noqa: S311  (semilla fija para casos reproducibles; no es criptografía)
"""Regresión del ciclo de vida de las tareas (crear, pausar, retomar, PATCH, listar) contra un
modelo de referencia ingenuo.

El modelo de abajo no usa `app.services`: lleva su propio calendario (festivos de la librería
`holidays`, país `CO`) y sus propias reglas, escritas día a día. Un fuzz con semilla fija manda
operaciones aleatorias por la API real y, tras cada una, compara la respuesta (código, detalle,
`conflict_day`, estado, fin, pausas, días hábiles pausados, `is_overdue`) y la base de datos
(invariantes del contrato H4). El primer desacuerdo detiene la prueba con el caso reproducible:
semilla, número de operación, entradas, valor obtenido y valor esperado.

Reglas vigentes que sigue el modelo:

- Una candidata atrasada (En desarrollo con fin anterior a hoy) revisa los días hábiles desde hoy
  hasta H = max(hoy, último fin de las otras tareas activas del responsable); las tareas
  atrasadas ocupan cupo cada día hasta el último día evaluado.
- Máximo de 100 pausas por tarea (prueba aparte, con las pausas insertadas en la base).
- Una tarea Programada cuyo inicio ya llegó pasa a En desarrollo antes de cualquier operación
  sobre ella.
- Retomar con el responsable desactivado da 422.
- `paused_business_days` no falla con tramos largos (prueba aparte).
"""

import random
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import holidays
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models import Client, User
from app.models.audit import AuditLog
from app.models.task import Pause, Task
from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL, DEV_EMAIL, FakeClock

BASE_SEED = 20261120
SEEDS = range(5)  # cinco semillas: BASE_SEED + 0 ... BASE_SEED + 4
OPS_PER_SEED = 130

ONE_DAY = timedelta(days=1)
CATEGORY_DAYS = {1: 3, 2: 6, 3: 9, 4: 12}
ACTIVE = ("scheduled", "in_progress")
BOGOTA_OFFSET = timedelta(hours=5)  # el reloj de pruebas está en UTC; Bogotá es UTC-5 todo el año

NOT_A_DEVELOPER = "El responsable debe ser un desarrollador activo."
NOT_FOUND = "Tarea no encontrada."
CANNOT_EDIT = "Solo el responsable o el administrador pueden editar esta tarea."
NOT_IN_PROGRESS = "Solo se puede pausar una tarea En desarrollo."
PAUSE_FUTURE = "La fecha de pausa no puede ser futura."
PAUSE_BEFORE_START = "La fecha de pausa no puede ser anterior al inicio de la tarea."
PAUSE_BEFORE_RESUME = "La fecha de pausa debe ser posterior a la última retoma."
NOT_PAUSED = "La tarea no está pausada."
RESUME_FUTURE = "La fecha de retoma no puede ser futura."
RESUME_TOO_EARLY = "La retoma debe ser al menos un día después de la pausa."
CALENDAR_LOCKED = "No se puede cambiar el calendario de una tarea en pruebas o cerrada."
START_AFTER_PAUSE = "La fecha de inicio no puede ser posterior a una pausa registrada."
TOO_MANY_PAUSES = "La tarea ya tiene el máximo de 100 pausas."

_HOLIDAYS = frozenset(holidays.country_holidays("CO", years=range(2026, 2062)))


# --- Referencia ingenua de calendario ---------------------------------------------------------


def is_business(day: date) -> bool:
    return day.weekday() < 5 and day not in _HOLIDAYS


def first_business(day: date) -> date:
    while not is_business(day):
        day += ONE_DAY
    return day


def closed_days(pauses: list[tuple[date, date | None]]) -> set[date]:
    days: set[date] = set()
    for paused_on, resumed_on in pauses:
        assert resumed_on is not None
        day = paused_on
        while day < resumed_on:
            days.add(day)
            day += ONE_DAY
    return days


def ref_end(start: date, days: int, pauses: list[tuple[date, date | None]]) -> date:
    skipped = closed_days(pauses)
    day, worked = first_business(start), 0
    while True:
        if is_business(day) and day not in skipped:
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


# --- Modelo de referencia y fuzz --------------------------------------------------------------


class Sim:
    def __init__(
        self,
        index: int,
        engine: Engine,
        login: Callable[..., TestClient],
        fake_clock: FakeClock,
        ids: dict[str, int],
    ) -> None:
        self.seed = BASE_SEED + index
        self.rnd = random.Random(self.seed)
        self.engine, self.login, self.clock = engine, login, fake_clock
        self.admin = ids[ADMIN_EMAIL]
        self.devs = [ids[DEV_EMAIL], ids[DEV2_EMAIL], self.admin]
        self.email = {ids[ADMIN_EMAIL]: ADMIN_EMAIL, ids[DEV_EMAIL]: DEV_EMAIL}
        self.email[ids[DEV2_EMAIL]] = DEV2_EMAIL
        self.name = {
            ids[ADMIN_EMAIL]: "Líder",
            ids[DEV_EMAIL]: "Desarrollador 1",
            ids[DEV2_EMAIL]: "Desarrollador 2",
        }
        self.active = dict.fromkeys(self.devs, True)
        self.model: dict[int, dict] = {}
        self.sessions: dict[int, tuple[datetime, TestClient]] = {}
        self.op = 0
        self.last_status = 0
        self.ctx: dict = {}
        self.clock.current = datetime(2026, 11, 16, 9, 0, tzinfo=UTC) + timedelta(
            days=self.rnd.randint(0, 30)
        )
        with Session(engine) as db:
            clients = [Client(name="Cliente 1"), Client(name="Cliente 2")]
            db.add_all(clients)
            db.flush()
            self.client_ids = [c.id for c in clients]
            db.commit()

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
            self.sessions[uid] = (self.clock.current, self.login(self.email[uid]))
        return self.sessions[uid][1]

    def call(self, actor: int, method: str, url: str, **kwargs):
        try:
            return getattr(self.client_for(actor), method)(url, **kwargs)
        except Exception as error:  # una excepción del servidor también es una diferencia
            self.fail("la API lanzó una excepción", url=url, error=repr(error))

    def snapshot(self):
        tod = self.today()
        with Session(self.engine) as db:
            tasks = []
            for row in db.execute(
                select(
                    Task.id,
                    Task.status,
                    Task.start_date,
                    Task.end_date,
                    Task.assignee_id,
                    Task.category,
                    Task.fix_days,
                    Task.title,
                    Task.priority,
                    Task.client_id,
                ).order_by(Task.id)
            ):
                row = list(row)
                # La promoción Programada -> En desarrollo no es un cambio de datos.
                if row[1] == "scheduled" and row[2] <= tod:
                    row[1] = "in_progress"
                tasks.append(tuple(row))
            pauses = [
                tuple(r)
                for r in db.execute(
                    select(Pause.id, Pause.task_id, Pause.paused_on, Pause.resumed_on).order_by(
                        Pause.id
                    )
                )
            ]
            audits = db.scalar(
                select(func.count()).select_from(AuditLog).where(AuditLog.action.like("task.%"))
            )
        return tasks, pauses, audits

    def raw_status(self) -> dict[int, str]:
        with Session(self.engine) as db:
            return {i: s for i, s in db.execute(select(Task.id, Task.status))}

    # -- reglas del modelo ---------------------------------------------------------------------

    def promote(self, task: dict) -> None:
        if task["status"] == "scheduled" and task["start"] <= self.today():
            task["status"] = "in_progress"

    def promote_all(self) -> None:
        for task in self.model.values():
            self.promote(task)

    def occupies(self, task: dict, day: date) -> bool:
        tod = self.today()
        if task["status"] not in ACTIVE or task["end"] is None:
            return False
        if day < task["start"] or not is_business(day) or day in closed_days(task["pauses"]):
            return False
        if day <= task["end"]:
            return True
        return task["status"] == "in_progress" and task["end"] < tod  # atrasada

    def candidate_days(self, dev: int, exclude: int | None, task: dict) -> list[date]:
        """Días de cupo de la candidata: de hoy a su fin, o de hoy a H si está atrasada."""
        tod = self.today()
        last = task["end"]
        if task["status"] == "in_progress" and task["end"] < tod:
            ends = [
                t["end"]
                for i, t in self.model.items()
                if t["dev"] == dev and i != exclude and t["status"] in ACTIVE and t["end"]
            ]
            last = max([tod, *ends])
        skipped = closed_days(task["pauses"])
        days, day = [], max(task["start"], tod)
        while day <= last:
            if is_business(day) and day not in skipped:
                days.append(day)
            day += ONE_DAY
        return days

    def conflict(self, dev: int, exclude: int | None, task: dict) -> date | None:
        others = [t for i, t in self.model.items() if t["dev"] == dev and i != exclude]
        for day in self.candidate_days(dev, exclude, task):
            if sum(1 for t in others if self.occupies(t, day)) >= 3:
                return day
        return None

    def expected_view(self, task: dict) -> dict:
        tod = self.today()
        pauses = []
        for paused_on, resumed_on in sorted(task["pauses"]):
            last = tod if resumed_on is None else resumed_on - ONE_DAY
            days = count_business(paused_on, last) if last >= paused_on else 0
            pauses.append((paused_on.isoformat(), resumed_on and resumed_on.isoformat(), days))
        end = task["end"]
        return {
            "status": task["status"],
            "start_date": task["start"].isoformat(),
            "end_date": end.isoformat() if end else None,
            "pauses": pauses,
            "paused_business_days": sum(p[2] for p in pauses),
            "is_overdue": task["status"] == "in_progress" and end is not None and end < tod,
            "development_days": task["days"],
            "assignee": task["dev"],
        }

    def compare_view(self, body: dict, task: dict) -> None:
        got = {
            "status": body["status"],
            "start_date": body["start_date"],
            "end_date": body["end_date"],
            "pauses": [
                (p["paused_on"], p["resumed_on"], p["business_days"]) for p in body["pauses"]
            ],
            "paused_business_days": body["paused_business_days"],
            "is_overdue": body["is_overdue"],
            "development_days": body["development_days"],
            "assignee": body["assignee"]["id"],
        }
        expected = self.expected_view(task)
        if got != expected:
            self.fail("la respuesta difiere del modelo", obtenido=got, esperado=expected)

    def expect(self, response, status: int, detail=None, conflict: date | None = None) -> bool:
        self.last_status = response.status_code
        if response.status_code != status:
            self.fail(
                "código HTTP distinto",
                obtenido=response.status_code,
                esperado=status,
                cuerpo=response.text[:300],
            )
        body = response.json() if response.content else {}
        if detail is not None:
            allowed = (detail,) if isinstance(detail, str) else tuple(d for d in detail if d)
            if body.get("detail") not in allowed:
                self.fail("mensaje distinto", obtenido=body.get("detail"), esperado=allowed)
        if conflict is not None and body.get("conflict_day") != conflict.isoformat():
            self.fail("conflict_day distinto", obtenido=body, esperado=conflict.isoformat())
        return True

    # -- invariantes de la base ----------------------------------------------------------------

    def check_db(self) -> None:
        tod = self.today()
        tasks, pauses, _ = self.snapshot()
        raw = self.raw_status()
        by_task: dict[int, list] = {}
        for pause in pauses:
            by_task.setdefault(pause[1], []).append(pause)
            if pause[2] > tod or (pause[3] is not None and pause[3] > tod):
                self.fail("pausa con fecha futura", pausa=pause, hoy=tod)
        if len(tasks) != len(self.model):
            self.fail("cantidad de tareas distinta", obtenido=len(tasks), esperado=len(self.model))
        for task_id, status, start, end, assignee, *_ in tasks:
            rows = by_task.get(task_id, [])
            open_rows = [p for p in rows if p[3] is None]
            if len(open_rows) > 1 or (len(open_rows) == 1) != (status == "paused"):
                self.fail("invariante 1: pausa abierta <=> Pausada", tarea=task_id, estado=status)
            if status == "paused" and end is not None:
                self.fail("invariante 2: Pausada con fin", tarea=task_id, fin=end)
            if status in ACTIVE and end is None:
                self.fail("invariante 2: activa sin fin", tarea=task_id, estado=status)
            mine = self.model.get(task_id)
            if mine is None:
                self.fail("tarea que el modelo no conoce", tarea=task_id)
            if status in ACTIVE and not open_rows:
                closed = [(p[2], p[3]) for p in rows]
                expected = ref_end(start, mine["days"], closed)
                if end != expected:
                    self.fail("invariante 3: fin != cálculo", tarea=task_id, fin=end, ref=expected)
            # Una Programada vencida puede estar sin promover todavía; el modelo la adopta.
            if raw[task_id] == "in_progress":
                self.promote(mine)
            if status != mine["status"] and not (
                mine["status"] == "scheduled" and status == "in_progress" and start <= tod
            ):
                self.fail(
                    "estado distinto", tarea=task_id, obtenido=status, esperado=mine["status"]
                )
            if (end, start, assignee) != (mine["end"], mine["start"], mine["dev"]):
                self.fail(
                    "fechas o responsable distintos",
                    tarea=task_id,
                    obtenido=(end, start, assignee),
                    esperado=(mine["end"], mine["start"], mine["dev"]),
                )
            if [(p[2], p[3]) for p in rows] != sorted(mine["pauses"]):
                self.fail(
                    "pausas distintas",
                    tarea=task_id,
                    obtenido=[(p[2], p[3]) for p in rows],
                    esperado=sorted(mine["pauses"]),
                )

    # -- operaciones ---------------------------------------------------------------------------

    def random_date(self, low: int = -12, high: int = 25) -> date:
        return self.today() + timedelta(days=self.rnd.randint(low, high))

    def op_create(self) -> None:
        rnd, tod = self.rnd, self.today()
        dev = rnd.choices(self.devs, weights=[6, 3, 2])[0]
        actor = self.admin if rnd.random() < 0.6 or not self.active[dev] else dev
        start = self.random_date(-14, 30)
        body: dict = {"title": "t", "client_id": rnd.choice(self.client_ids), "assignee_id": dev}
        body["start_date"] = start.isoformat()
        if rnd.choice(["bot", "bot", "fix"]) == "bot":
            category = rnd.randint(1, 4)
            days = CATEGORY_DAYS[category]
            body.update(type="bot", category=category)
        else:
            category, days = None, rnd.choice([1, 2, 3, 5, 8, 15, 40])
            body.update(type="fix", fix_days=days)
        self.ctx.update(op="create", actor=actor, body=body, today=tod)
        adjusted = first_business(start)
        status = "scheduled" if adjusted > tod else "in_progress"
        task = {
            "dev": dev,
            "typ": body["type"],
            "cat": category,
            "fix": days if body["type"] == "fix" else None,
            "days": days,
            "start": adjusted,
            "status": status,
            "pauses": [],
            "end": ref_end(adjusted, days, []),
            "title": "t",
            "priority": "medium",
        }
        response = self.call(actor, "post", "/tasks", json=body)
        if not self.active[dev]:
            self.expect(response, 422, NOT_A_DEVELOPER)
        elif (day := self.conflict(dev, None, task)) is not None:
            self.expect(response, 409, conflict=day)
        else:
            self.expect(response, 201)
            self.model[response.json()["id"]] = task
            self.compare_view(response.json(), task)

    def pick_actor(self, task: dict | None) -> int:
        rnd = self.rnd
        pool = [self.admin, task["dev"]] if task else [self.admin]
        actor = rnd.choice(pool) if rnd.random() > 0.1 else rnd.choice(self.devs)
        return actor if self.active[actor] else self.admin

    def pause_resume_body(self, task: dict | None, tod: date):
        """Devuelve (cuerpo, fecha esperada, ¿cuerpo inválido?)."""
        rnd = self.rnd
        mode = rnd.random()
        if mode < 0.2:
            return None, tod, False
        if mode < 0.3:
            return {}, tod, False
        if mode < 0.35:
            return {"date": None}, tod, False
        if mode < 0.45:
            invalid = [
                "2026-13-01",
                "2026-11-16T00:00:00",
                20261116,
                "",
                "1999-12-31",
                "2101-01-01",
            ]
            invalid += ["26-11-16", "2026-02-30", True, [], {}, "2026-11-16 "]
            return {"date": rnd.choice(invalid)}, None, True
        if mode < 0.5:
            return {"date": tod.isoformat(), "extra": 1}, None, True
        options = [tod + timedelta(days=rnd.randint(-12, 2))]
        if task:
            options += [task["start"], task["start"] - ONE_DAY, task["start"] + ONE_DAY]
            for paused_on, resumed_on in task["pauses"]:
                options += [paused_on, paused_on + ONE_DAY, paused_on - ONE_DAY]
                if resumed_on:
                    options += [resumed_on, resumed_on + ONE_DAY, resumed_on - ONE_DAY]
        chosen = rnd.choice(options)
        return {"date": chosen.isoformat()}, chosen, False

    def op_pause_resume(self) -> None:
        rnd, tod = self.rnd, self.today()
        kind = rnd.choice(["pause", "resume"])
        task_id = rnd.choice(list(self.model)) if rnd.random() > 0.03 else 99999
        task = self.model.get(task_id)
        actor = self.pick_actor(task)
        body, on, invalid = self.pause_resume_body(task, tod)
        if task:
            self.promote(task)
        self.ctx.update(
            op=kind, task_id=task_id, actor=actor, body=body, today=tod, task=dict(task or {})
        )
        url = f"/tasks/{task_id}/{kind}"
        response = (
            self.call(actor, "post", url, json=body)
            if body is not None
            else self.call(actor, "post", url)
        )
        if invalid:
            self.expect(response, 422)
        elif task is None:
            self.expect(response, 404, NOT_FOUND)
        elif actor not in (self.admin, task["dev"]):
            self.expect(response, 403, CANNOT_EDIT)
        elif kind == "pause":
            self.model_pause(response, task, on, tod)
        else:
            self.model_resume(response, task_id, task, on, tod)

    def model_pause(self, response, task: dict, on: date, tod: date) -> None:
        resumes = [b for _, b in task["pauses"] if b is not None]
        if task["status"] != "in_progress":
            self.expect(response, 409, NOT_IN_PROGRESS)
        elif on > tod:
            self.expect(response, 422, PAUSE_FUTURE)
        elif on < task["start"]:
            self.expect(response, 422, PAUSE_BEFORE_START)
        elif resumes and max(resumes) >= on:
            self.expect(response, 422, PAUSE_BEFORE_RESUME)
        else:
            self.expect(response, 200)
            task.update(status="paused", end=None, pauses=[*task["pauses"], (on, None)])
            self.compare_view(response.json(), task)

    def model_resume(self, response, task_id: int, task: dict, on: date, tod: date) -> None:
        if task["status"] != "paused":
            self.expect(response, 409, NOT_PAUSED)
            return
        paused_on = next(a for a, b in task["pauses"] if b is None)
        date_error = None
        if on > tod:
            date_error = RESUME_FUTURE
        elif on <= paused_on:
            date_error = RESUME_TOO_EARLY
        if not self.active[task["dev"]]:
            # Con el responsable desactivado siempre es 422; el mensaje puede ser el de la
            # fecha si esa validación va primero.
            self.expect(response, 422, (NOT_A_DEVELOPER, date_error))
            return
        if date_error:
            self.expect(response, 422, date_error)
            return
        pauses = [p for p in task["pauses"] if p[1] is not None] + [(paused_on, on)]
        updated = {**task, "pauses": pauses, "status": "in_progress"}
        updated["end"] = ref_end(task["start"], task["days"], pauses)
        day = self.conflict(task["dev"], task_id, updated)
        if day is not None:
            self.expect(response, 409, conflict=day)
            return
        self.expect(response, 200)
        task.update(pauses=pauses, status="in_progress", end=updated["end"])
        self.compare_view(response.json(), task)

    def patch_body(self, task: dict | None, tod: date) -> dict:
        rnd = self.rnd
        body: dict = {}
        k = rnd.random()
        if k < 0.4:
            options = [tod + timedelta(days=rnd.randint(-14, 30))]
            if task:
                options += [task["start"], task["start"] + ONE_DAY, task["start"] - ONE_DAY]
                for paused_on, _ in task["pauses"]:
                    options += [paused_on, paused_on + ONE_DAY, paused_on - ONE_DAY]
                    options.append(paused_on + timedelta(days=2))
            body["start_date"] = rnd.choice(options).isoformat()
        elif k < 0.7 and task:
            if task["typ"] == "bot":
                body["category"] = rnd.randint(1, 4)
            else:
                body["fix_days"] = rnd.choice([1, 2, 3, 5, 8, 15, 40])
            if rnd.random() < 0.05:
                body = {"category": 2} if task["typ"] == "fix" else {"fix_days": 3}
        elif k < 0.85:
            body["assignee_id"] = rnd.choice(self.devs)
        elif k < 0.92:
            body["title"] = f"x{rnd.randint(0, 3)}"
            body["priority"] = rnd.choice(["low", "high"])
        else:
            body = {"start_date": None, "category": None}
        if rnd.random() < 0.08 and body.get("start_date") and task and task["typ"] == "bot":
            body["category"] = rnd.randint(1, 4)
        return body

    def op_patch(self) -> None:
        rnd, tod = self.rnd, self.today()
        task_id = rnd.choice(list(self.model)) if rnd.random() > 0.02 else 99999
        task = self.model.get(task_id)
        actor = self.admin if rnd.random() < 0.7 else (task["dev"] if task else self.devs[0])
        if task and rnd.random() < 0.06:
            actor = next(d for d in self.devs if d not in (task["dev"], self.admin))
        if not self.active[actor]:
            actor = self.admin
        body = self.patch_body(task, tod)
        if task:
            self.promote(task)
        self.ctx.update(op="patch", task_id=task_id, actor=actor, body=body, today=tod)
        self.ctx["task"] = dict(task or {})
        response = self.call(actor, "patch", f"/tasks/{task_id}", json=body)
        if task is None:
            self.expect(response, 404)
        elif actor not in (self.admin, task["dev"]):
            self.expect(response, 403)
        elif task["status"] == "closed":
            self.expect(response, 409)
        else:
            self.model_patch(response, task_id, task, actor, body, tod)

    def model_patch(self, response, task_id: int, task: dict, actor: int, body: dict, tod: date):
        given = {k: v for k, v in body.items() if v is not None}
        if task["typ"] == "fix" and "category" in given:
            self.expect(response, 422)
            return
        if task["typ"] == "bot" and "fix_days" in given:
            self.expect(response, 422)
            return
        current = {
            "start_date": task["start"].isoformat(),
            "category": task["cat"],
            "fix_days": task["fix"],
            "assignee_id": task["dev"],
            "title": task["title"],
            "priority": task["priority"],
        }
        given = {k: v for k, v in given.items() if current.get(k, object()) != v}
        calendar = [f for f in ("start_date", "category", "fix_days", "assignee_id") if f in given]
        if "assignee_id" in given and actor != self.admin:
            self.expect(response, 403)
            return
        # En pruebas el líder solo puede cambiar el responsable; el resto del calendario es 409.
        if task["status"] == "testing" and [f for f in calendar if f != "assignee_id"]:
            self.expect(response, 409, CALENDAR_LOCKED)
            return
        if "assignee_id" in given and not self.active[given["assignee_id"]]:
            self.expect(response, 422, NOT_A_DEVELOPER)
            return
        new = {**task, "pauses": list(task["pauses"])}
        changed = False
        for field in ("title", "priority"):
            if field in given:
                new[field] = given[field]
                changed = True
        if calendar and task["status"] == "testing":
            new["dev"] = given["assignee_id"]  # sin recalcular fechas ni revisar el límite
        elif calendar:
            if "category" in given:
                new["cat"], new["days"] = given["category"], CATEGORY_DAYS[given["category"]]
            if "fix_days" in given:
                new["fix"], new["days"] = given["fix_days"], given["fix_days"]
            if "assignee_id" in given:
                new["dev"] = given["assignee_id"]
            if "start_date" in given:
                adjusted = first_business(date.fromisoformat(given["start_date"]))
                if any(paused_on < adjusted for paused_on, _ in task["pauses"]):
                    self.expect(response, 422, START_AFTER_PAUSE)
                    return
                new["start"] = adjusted
            if task["status"] == "paused":
                new["end"] = None
            else:
                new["end"] = ref_end(new["start"], new["days"], new["pauses"])
                new["status"] = "scheduled" if new["start"] > tod else "in_progress"
                day = self.conflict(new["dev"], task_id, new)
                if day is not None:
                    self.expect(response, 409, conflict=day)
                    return
        keys = ("start", "end", "status", "dev", "days")
        if any(new[k] != task[k] for k in keys):
            changed = True
        self.expect(response, 200)
        self.model[task_id] = new
        new["_audits"] = 1 if changed else 0
        self.compare_view(response.json(), new)

    def op_get(self) -> None:
        tod = self.today()
        self.ctx.update(op="get", today=tod)
        params = {
            "limit": 500,
            "status": ["scheduled", "in_progress", "paused", "testing", "closed"],
        }
        response = self.call(self.admin, "get", "/tasks", params=params)
        self.promote_all()
        self.expect(response, 200)
        got = {item["id"]: item for item in response.json()}
        if set(got) != set(self.model):
            self.fail(
                "ids de la lista distintos", obtenido=sorted(got), esperado=sorted(self.model)
            )
        for task_id, item in got.items():
            self.compare_view(item, self.model[task_id])
        starts = [(item["start_date"], item["id"]) for item in response.json()]
        if starts != sorted(starts):
            self.fail("orden de la lista", obtenido=starts)

    def op_force(self) -> None:
        candidates = [i for i, t in self.model.items() if t["status"] == "in_progress"]
        if not candidates:
            return
        task_id = self.rnd.choice(candidates)
        status = self.rnd.choice(["testing", "closed"])
        self.ctx.update(op="force", task_id=task_id, status=status)
        with Session(self.engine) as db:
            closed = status == "closed"  # una Cerrada lleva siempre fecha y resultado de cierre
            db.execute(
                update(Task)
                .where(Task.id == task_id)
                .values(
                    status=status,
                    closed_on=Task.start_date if closed else None,
                    closed_outcome="delivered" if closed else None,
                )
            )
            db.commit()
        self.model[task_id]["status"] = status

    def op_toggle(self) -> None:
        uid = self.rnd.choice(self.devs[:2])
        self.active[uid] = not self.active[uid]
        self.ctx.update(op="toggle", user=self.name[uid], active=self.active[uid])
        with Session(self.engine) as db:
            db.execute(update(User).where(User.id == uid).values(is_active=self.active[uid]))
            db.commit()
        self.sessions.pop(uid, None)

    # -- bucle ---------------------------------------------------------------------------------

    def step(self) -> None:
        rnd = self.rnd
        self.op += 1
        if rnd.random() < 0.18:
            self.clock.advance(
                days=rnd.choice([0, 1, 1, 2, 3, 4, 7]), hours=rnd.choice([0, 1, 3, 8])
            )
        tod = self.today()
        self.ctx = {}
        before, r = self.snapshot(), rnd.random()
        # Una Programada que ya venció sin promover es ambigua para el cupo: se lista primero.
        stale_late = any(
            t["status"] == "scheduled" and t["start"] <= tod and t["end"] and t["end"] < tod
            for t in self.model.values()
        )
        kind = "get"
        if stale_late:
            self.op_get()
        elif r < 0.22 or len(self.model) < 2:
            kind = "create"
            self.op_create()
        elif r < 0.62:
            kind = "pause_resume"
            self.op_pause_resume()
        elif r < 0.88:
            kind = "patch"
            self.op_patch()
        elif r < 0.93:
            self.op_get()
        elif r < 0.96:
            self.op_toggle()
            kind = "toggle"
        else:
            self.op_force()
            kind = "force"
        self.check_db()
        if kind in ("create", "pause_resume", "patch"):
            self.check_effect(before)

    def check_effect(self, before) -> None:
        """Rechazada: nada cambia ni se audita. Aceptada: exactamente un registro (o ninguno)."""
        after = self.snapshot()
        status = self.last_status
        if status >= 400:
            if after[:2] != before[:2] or after[2] != before[2]:
                self.fail("una operación rechazada cambió la base o auditó", codigo=status)
        else:
            expected = 1
            if self.ctx["op"] == "patch":
                expected = self.model[self.ctx["task_id"]].pop("_audits", 1)
            if after[2] - before[2] != expected:
                self.fail(
                    "registros de auditoría", obtenido=after[2] - before[2], esperado=expected
                )


@pytest.mark.parametrize("index", SEEDS)
def test_lifecycle_matches_the_naive_reference(index, engine, users, login, fake_clock):
    sim = Sim(index, engine, login, fake_clock, users)
    for _ in range(OPS_PER_SEED):
        sim.step()


# --- Casos dirigidos --------------------------------------------------------------------------


def _late_task(admin: TestClient, start: str = "2026-01-05") -> dict:
    """Una tarea de categoría 4 con inicio lejano: queda En desarrollo y atrasada."""
    body = {"title": "t", "client_id": 1, "type": "bot", "category": 4, "start_date": start}
    response = admin.post("/tasks", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _insert_closed_pauses(engine: Engine, task_id: int, count: int) -> None:
    first = date(2026, 1, 6)
    with Session(engine) as db:
        for k in range(count):
            paused_on = first + timedelta(days=2 * k)
            db.add(Pause(task_id=task_id, paused_on=paused_on, resumed_on=paused_on + ONE_DAY))
        db.commit()


def _audit_count(engine: Engine) -> int:
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(AuditLog)) or 0


@pytest.fixture
def client_id(engine: Engine) -> int:
    with Session(engine) as db:
        client = Client(name="Cliente 1")
        db.add(client)
        db.commit()
        return client.id


def test_pause_limit_is_100_per_task(engine, users, login, client_id):
    assert client_id == 1
    admin = login(ADMIN_EMAIL)

    # Con 99 pausas todavía cabe la centésima.
    task = _late_task(admin)
    _insert_closed_pauses(engine, task["id"], 99)
    response = admin.post(f"/tasks/{task['id']}/pause")
    assert response.status_code == 200, response.text
    assert len(response.json()["pauses"]) == 100

    # Con 100 pausas ya no cabe otra: 409, y la tarea queda como estaba.
    other = _late_task(admin)
    _insert_closed_pauses(engine, other["id"], 100)
    audits = _audit_count(engine)
    response = admin.post(f"/tasks/{other['id']}/pause")
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == TOO_MANY_PAUSES
    with Session(engine) as db:
        stored = db.get(Task, other["id"])
        assert stored.status == "in_progress"
        assert stored.end_date is not None
        count = db.scalar(
            select(func.count()).select_from(Pause).where(Pause.task_id == other["id"])
        )
        assert count == 100
    assert _audit_count(engine) == audits


def test_long_open_pause_does_not_break_the_listing(engine, users, login, client_id, fake_clock):
    # Una pausa abierta de más de 7300 días de calendario no debe romper `GET /tasks`.
    admin = login(ADMIN_EMAIL)
    task = _late_task(admin, start="2026-11-03")
    response = admin.post(f"/tasks/{task['id']}/pause", json={"date": "2026-11-04"})
    assert response.status_code == 200, response.text

    fake_clock.advance(days=9000)
    today = (fake_clock.current - BOGOTA_OFFSET).date()
    assert (today - date(2026, 11, 4)).days > 7300
    expected = count_business(date(2026, 11, 4), today)

    admin = login(ADMIN_EMAIL)
    response = admin.get("/tasks")
    assert response.status_code == 200, response.text
    (item,) = response.json()
    assert item["status"] == "paused"
    assert item["end_date"] is None
    assert item["pauses"][0]["business_days"] == expected
    assert item["paused_business_days"] == expected
