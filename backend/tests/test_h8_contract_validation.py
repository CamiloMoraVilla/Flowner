"""Contrato H8, sección 1: permisos, orden de comprobaciones, rechazos y auditoría de `set-status`.

Todo lo que se rechaza (401, 403, 404, 409, 422) no cambia nada ni escribe auditoría: cada prueba
compara `state(engine)` antes y después.
"""

# ruff: noqa: F811  (el fixture `cid` importado se pide como argumento)

import pytest

from tests.conftest import ADMIN_EMAIL, DEV2_EMAIL
from tests.test_h8_contract_support import (
    ES,
    MSG_DAYS_ONLY_REOPEN,
    MSG_DAYS_REQUIRED,
    MSG_FUTURE,
    MSG_LEADER_ONLY,
    MSG_NOT_FOUND,
    OMIT,
    RANGE_MESSAGE,
    REASON,
    STATES,
    all_keys,
    assert_audit,
    assert_h8_invariants,
    assert_rejected,
    change,
    change_ok,
    cid,  # noqa: F401
    clients_at,
    d,
    make_in_progress,
    make_in_state,
    msg_transition,
    state,
    status_changes,
)

# Cambios que la tabla del contrato permite, con los días que el cambio exige (solo al reabrir).
VALID = [
    ("scheduled", "in_progress", OMIT),
    ("scheduled", "closed", OMIT),
    ("in_progress", "testing", OMIT),
    ("in_progress", "closed", OMIT),
    ("paused", "closed", OMIT),
    ("testing", "in_progress", OMIT),
    ("testing", "closed", OMIT),
    ("closed", "in_progress", 2),
]
VALID_IDS = [f"{a}-to-{b}" for a, b, _ in VALID]
NOT_REOPEN = [(a, b) for a, b, days in VALID if days is OMIT]
# Cambios que no existen en la tabla (el estado de origen no puede ir a ese destino).
IMPOSSIBLE = [
    ("scheduled", "testing"),
    ("paused", "in_progress"),
    ("paused", "testing"),
    ("closed", "testing"),
]
# Mismo estado: la tabla no lo incluye y el mensaje es otro.
SAME_STATE = [("in_progress", "in_progress"), ("testing", "testing"), ("closed", "closed")]

SPANISH_BLOCKLIST = ("Field required", "should have", "Input should", "value is not", "ensure this")


def assert_spanish_detail(response):
    detail = response.json()["detail"]
    assert isinstance(detail, str) and detail.strip(), response.text
    assert not any(english in detail for english in SPANISH_BLOCKLIST), detail


def scenario(fake_clock, login, cid, current="in_progress"):
    owner, leader = clients_at(fake_clock, login, "2026-11-13")
    return owner, leader, make_in_state(current, owner, cid)


# --- Sesión y permisos ---------------------------------------------------------------------------


def test_anonymous_users_get_401(fake_clock, login, cid, anonymous, engine):
    _, _, task_id = scenario(fake_clock, login, cid)
    before = state(engine)
    for body in ({"to": "closed", "reason": REASON}, {}, {"to": "x"}):
        assert anonymous.post(f"/tasks/{task_id}/set-status", json=body).status_code == 401
    assert anonymous.post("/tasks/9999/set-status", json={}).status_code == 401
    assert state(engine) == before


def test_the_csrf_token_is_required(fake_clock, login, cid, engine):
    owner, leader, task_id = scenario(fake_clock, login, cid)
    before = state(engine)
    del leader.headers["X-CSRF-Token"]
    assert change(leader, task_id, "closed").status_code == 403
    assert state(engine) == before


@pytest.mark.parametrize("current", STATES)
def test_a_developer_gets_403_even_if_they_are_the_assignee(
    fake_clock, login, cid, engine, current
):
    owner, _, task_id = scenario(fake_clock, login, cid, current)
    other = login(DEV2_EMAIL)
    target, days = {
        "scheduled": ("in_progress", OMIT),
        "in_progress": ("testing", OMIT),
        "paused": ("closed", OMIT),
        "testing": ("in_progress", OMIT),
        "closed": ("in_progress", 3),
    }[current]
    before = state(engine)
    for api in (owner, other):
        assert_rejected(change(api, task_id, target, days=days), 403, MSG_LEADER_ONLY)
    # También con un cambio que no existe o que ya está hecho: primero el permiso.
    nonexistent = {
        "scheduled": "testing",
        "in_progress": "in_progress",
        "paused": "in_progress",
        "testing": "testing",
        "closed": "testing",
    }[current]
    for api in (owner, other):
        assert_rejected(change(api, task_id, nonexistent), 403, MSG_LEADER_ONLY)
    assert state(engine) == before


def test_the_leader_can_change_a_task_assigned_to_themselves(fake_clock, login, cid, engine, users):
    _, leader = clients_at(fake_clock, login, "2026-11-13")
    task = make_in_progress(leader, cid)  # el líder es el responsable
    done = change_ok(leader, task["id"], "closed")
    assert done["status"] == "closed"
    assert_audit(engine, task["id"], users[ADMIN_EMAIL], "in_progress", "closed", "2026-11-13")


def test_a_missing_task_is_404_for_everybody(fake_clock, login, cid, engine):
    owner, leader, _ = scenario(fake_clock, login, cid)
    before = state(engine)
    for api in (leader, owner):  # el 404 va antes que el 403
        response = change(api, 9999, "closed")
        assert (response.status_code, response.json()) == (404, {"detail": MSG_NOT_FOUND})
    assert state(engine) == before


@pytest.mark.parametrize("task_id", [0, -1, 2_147_483_648, 99_999_999_999_999_999_999, "abc"])
def test_a_bad_task_id_is_422(fake_clock, login, cid, engine, task_id):
    _, leader, _ = scenario(fake_clock, login, cid)
    before = state(engine)
    assert change(leader, task_id, "closed").status_code == 422
    assert state(engine) == before


# --- Orden de las comprobaciones ---------------------------------------------------------------
#
# Decisión del coordinador (igual que pausar y send-to-testing): el modelo del cuerpo (FastAPI)
# valida primero el esquema (motivo, formato y rango de la fecha, destino) y responde 422 antes que
# los permisos, el 404 y el 409. El 401 sin sesión va antes que todo. Las comprobaciones de negocio
# del servicio siguen el orden 404 -> 403 -> 409 -> 422 de negocio -> efecto.

# Cuerpos con un campo malo para el esquema.
SCHEMA_BAD = {
    "short-reason": {"reason": "no"},
    "malformed-date": {"date": "pronto"},
    "date-out-of-range": {"date": "2101-01-01"},
    "unknown-destination": {"to": "paused"},
}
# Cuerpos con un campo malo solo para el negocio (el servicio lo valida después del 409).
BUSINESS_BAD = {
    "future-date": {"date": "2026-11-14"},
    "days-out-of-place": {"days": 3},
}


@pytest.mark.parametrize("field", SCHEMA_BAD)
def test_a_schema_error_is_422_before_permissions_not_found_and_conflicts(
    fake_clock, login, cid, engine, field
):
    owner, leader, task_id = scenario(fake_clock, login, cid)
    paused_id = make_in_state("paused", owner, cid)
    before = state(engine)
    calls = [
        (owner, task_id, "closed"),  # un desarrollador: sería 403
        (leader, 9999, "closed"),  # tarea inexistente: sería 404
        (owner, 9999, "closed"),
        (leader, paused_id, "testing"),  # cambio que no existe: sería 409
        (leader, task_id, "in_progress"),  # mismo estado: sería 409
    ]
    for api, target_id, target in calls:
        payload = {"to": target, "reason": REASON, **SCHEMA_BAD[field]}
        response = api.post(f"/tasks/{target_id}/set-status", json=payload)
        assert_rejected(response, 422)
        assert_spanish_detail(response)
    assert state(engine) == before


@pytest.mark.parametrize("field", SCHEMA_BAD)
def test_a_schema_error_without_a_session_is_still_401(
    fake_clock, login, cid, anonymous, engine, field
):
    _, _, task_id = scenario(fake_clock, login, cid)
    payload = {"to": "closed", "reason": REASON, **SCHEMA_BAD[field]}
    assert anonymous.post(f"/tasks/{task_id}/set-status", json=payload).status_code == 401


@pytest.mark.parametrize("field", BUSINESS_BAD)
def test_the_permission_is_checked_before_the_business_fields(
    fake_clock, login, cid, engine, field
):
    owner, _, task_id = scenario(fake_clock, login, cid)
    before = state(engine)
    response = change(owner, task_id, "closed", **BUSINESS_BAD[field])
    assert_rejected(response, 403, MSG_LEADER_ONLY)
    assert state(engine) == before


@pytest.mark.parametrize("field", BUSINESS_BAD)
def test_a_missing_task_is_404_before_the_business_fields(fake_clock, login, cid, engine, field):
    owner, leader, _ = scenario(fake_clock, login, cid)
    before = state(engine)
    for api in (leader, owner):
        response = change(api, 9999, "closed", **BUSINESS_BAD[field])
        assert_rejected(response, 404, MSG_NOT_FOUND)
    assert state(engine) == before


@pytest.mark.parametrize("field", BUSINESS_BAD)
def test_a_change_that_does_not_exist_is_409_before_the_business_fields(
    fake_clock, login, cid, engine, field
):
    _, leader, task_id = scenario(fake_clock, login, cid, "paused")
    before = state(engine)
    response = change(leader, task_id, "testing", **BUSINESS_BAD[field])
    assert_rejected(response, 409, msg_transition("paused", "testing"))
    assert state(engine) == before


@pytest.mark.parametrize("field", BUSINESS_BAD)
@pytest.mark.parametrize(("current", "target"), SAME_STATE)
def test_the_same_state_is_409_before_the_business_fields(
    fake_clock, login, cid, engine, current, target, field
):
    _, leader, task_id = scenario(fake_clock, login, cid, current)
    before = state(engine)
    response = change(leader, task_id, target, **BUSINESS_BAD[field])
    assert_rejected(response, 409)
    assert response.json()["detail"].lower() == f"la tarea ya está {ES[target].lower()}."
    assert state(engine) == before


@pytest.mark.parametrize(("current", "target"), IMPOSSIBLE)
def test_a_change_that_is_not_in_the_table_is_409(fake_clock, login, cid, engine, current, target):
    _, leader, task_id = scenario(fake_clock, login, cid, current)
    before = state(engine)
    assert_rejected(change(leader, task_id, target), 409, msg_transition(current, target))
    assert state(engine) == before
    assert status_changes(engine) == []


@pytest.mark.parametrize(("current", "target"), SAME_STATE)
def test_the_same_state_is_409_with_its_own_message(
    fake_clock, login, cid, engine, current, target
):
    _, leader, task_id = scenario(fake_clock, login, cid, current)
    before = state(engine)
    response = change(leader, task_id, target, days=3 if current == "closed" else OMIT)
    assert_rejected(response, 409)
    assert response.json()["detail"].lower() == f"la tarea ya está {ES[target].lower()}."
    assert state(engine) == before
    assert status_changes(engine) == []


def test_every_state_pair_is_either_valid_impossible_or_the_same():
    """La tabla completa del contrato: cinco estados por tres destinos."""
    covered = {(a, b) for a, b, _ in VALID} | set(IMPOSSIBLE) | set(SAME_STATE)
    assert covered == {(a, b) for a in STATES for b in ("in_progress", "testing", "closed")}


# --- Campos --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reason",
    [
        OMIT,
        None,
        123,
        True,
        ["motivo largo"],
        "",
        "    ",
        "abcd",
        "  abcd  ",
        "a" * 501,
        "  " + "a" * 501 + "  ",
        "motivo\x00largo",
        "motivo\x07largo",
        "motivo​largo",  # ancho cero
        "motivo‮largo",  # marca bidireccional
        "motivo largo",  # separador de línea
        "ㅤㅤㅤㅤㅤㅤ",  # solo rellenos invisibles
        "⠀⠀⠀⠀⠀⠀",
    ],
    ids=lambda v: "omit" if v is OMIT else ascii(v)[:30],
)
def test_an_invalid_reason_is_422_in_spanish_and_changes_nothing(
    fake_clock, login, cid, engine, reason
):
    _, leader, task_id = scenario(fake_clock, login, cid)
    before = state(engine)
    response = change(leader, task_id, "closed", reason=reason)
    assert_rejected(response, 422)
    assert_spanish_detail(response)
    assert state(engine) == before


@pytest.mark.parametrize(
    "reason",
    [
        "abcde",
        "a" * 500,
        "  " + "a" * 500 + "  ",
        "Cañón ✅ 🚀 Ñandú",
        "con.puntuación, y ¿signos?",
    ],
)
def test_a_valid_reason_is_accepted_and_stored_trimmed(fake_clock, login, cid, engine, reason):
    _, leader, task_id = scenario(fake_clock, login, cid)
    padded = f"  {reason}  "
    change_ok(leader, task_id, "closed", reason=padded)
    [row] = status_changes(engine)
    assert row["detail"]["reason"] == padded.strip()


@pytest.mark.parametrize(
    "target",
    [OMIT, None, "paused", "scheduled", "Closed", "cerrada", "closed ", "", 3, ["closed"], True],
    ids=lambda v: "omit" if v is OMIT else ascii(v),
)
def test_an_unknown_or_missing_destination_is_422(fake_clock, login, cid, engine, target):
    _, leader, task_id = scenario(fake_clock, login, cid)
    before = state(engine)
    response = change(leader, task_id, target)
    assert_rejected(response, 422)
    assert_spanish_detail(response)
    assert state(engine) == before


@pytest.mark.parametrize(
    "body",
    [
        {"to": "closed", "reason": REASON, "motivo": "otro"},
        {"to": "closed", "reason": REASON, "status": "closed"},
        {"to": "closed", "reason": REASON, "extra": None},
        {"a": "closed", "reason": REASON},
        {},
    ],
)
def test_unknown_fields_and_empty_bodies_are_422(fake_clock, login, cid, engine, body):
    _, leader, task_id = scenario(fake_clock, login, cid)
    before = state(engine)
    assert leader.post(f"/tasks/{task_id}/set-status", json=body).status_code == 422
    assert state(engine) == before


@pytest.mark.parametrize("body", [[], "closed", None, 5, [{"to": "closed", "reason": REASON}]])
def test_a_body_that_is_not_an_object_is_422(fake_clock, login, cid, engine, body):
    _, leader, task_id = scenario(fake_clock, login, cid)
    before = state(engine)
    assert leader.post(f"/tasks/{task_id}/set-status", json=body).status_code == 422
    assert leader.post(f"/tasks/{task_id}/set-status").status_code == 422  # sin cuerpo
    assert state(engine) == before


@pytest.mark.parametrize(
    "bad",
    [
        "2026-11-12T00:00:00",
        946684800,
        "pronto",
        "2026-02-30",
        "17/11/2026",
        " 2026-11-12",
        1.5,
        True,
        ["2026-11-12"],
    ],
    ids=ascii,
)
def test_a_malformed_date_is_422(fake_clock, login, cid, engine, bad):
    _, leader, task_id = scenario(fake_clock, login, cid)
    before = state(engine)
    response = change(leader, task_id, "closed", date=bad)
    assert_rejected(response, 422)
    assert_spanish_detail(response)
    assert state(engine) == before


@pytest.mark.parametrize("bad", ["1999-12-31", "2101-01-01", "9999-12-31"])
def test_a_date_out_of_range_has_the_range_message(fake_clock, login, cid, engine, bad):
    _, leader, task_id = scenario(fake_clock, login, cid)
    before = state(engine)
    assert_rejected(change(leader, task_id, "closed", date=bad), 422, RANGE_MESSAGE)
    assert state(engine) == before


@pytest.mark.parametrize(("current", "target", "days"), VALID, ids=VALID_IDS)
def test_a_future_date_is_422_in_every_valid_change(
    fake_clock, login, cid, engine, current, target, days
):
    _, leader, task_id = scenario(fake_clock, login, cid, current)
    before = state(engine)
    response = change(leader, task_id, target, date="2026-11-14", days=days)  # mañana
    assert_rejected(response, 422, MSG_FUTURE)
    assert state(engine) == before


@pytest.mark.parametrize("empty", [OMIT, None], ids=["omitted", "null"])
def test_without_a_date_the_effect_is_today(fake_clock, login, cid, engine, users, empty):
    _, leader, task_id = scenario(fake_clock, login, cid)
    change_ok(leader, task_id, "closed", date=empty)
    assert_audit(engine, task_id, users[ADMIN_EMAIL], "in_progress", "closed", "2026-11-13")


@pytest.mark.parametrize("day", ["2026-11-13", "2026-11-12"])
def test_today_and_past_dates_are_valid(fake_clock, login, cid, engine, users, day):
    _, leader, task_id = scenario(fake_clock, login, cid)
    change_ok(leader, task_id, "closed", date=day)
    assert_audit(engine, task_id, users[ADMIN_EMAIL], "in_progress", "closed", day)


@pytest.mark.parametrize(("current", "target"), NOT_REOPEN)
def test_days_are_only_for_reopening(fake_clock, login, cid, engine, current, target):
    _, leader, task_id = scenario(fake_clock, login, cid, current)
    before = state(engine)
    response = change(leader, task_id, target, days=3)
    assert_rejected(response, 422, MSG_DAYS_ONLY_REOPEN)
    assert state(engine) == before
    # `null` es lo mismo que no mandarlos.
    assert change_ok(leader, task_id, target, days=None)["status"] == target


@pytest.mark.parametrize("days", [OMIT, None], ids=["omitted", "null"])
def test_reopening_requires_the_days(fake_clock, login, cid, engine, days):
    _, leader, task_id = scenario(fake_clock, login, cid, "closed")
    before = state(engine)
    assert_rejected(change(leader, task_id, "in_progress", days=days), 422, MSG_DAYS_REQUIRED)
    assert state(engine) == before


@pytest.mark.parametrize("days", [0, -1, 3651, "a", "3", 2.5, 2.0, True, [3], {"d": 3}], ids=ascii)
def test_invalid_days_are_422(fake_clock, login, cid, engine, days):
    _, leader, task_id = scenario(fake_clock, login, cid, "closed")
    before = state(engine)
    response = change(leader, task_id, "in_progress", days=days)
    assert_rejected(response, 422)
    assert_spanish_detail(response)
    assert state(engine) == before


# --- Los cambios válidos dejan su rastro y los rechazados no -------------------------------------


@pytest.mark.parametrize(("current", "target", "days"), VALID, ids=VALID_IDS)
def test_every_valid_change_writes_exactly_one_audit_row_without_secrets(
    fake_clock, login, cid, engine, users, current, target, days
):
    _, leader, task_id = scenario(fake_clock, login, cid, current)
    audits_before = state(engine)[3]
    done = change_ok(leader, task_id, target, days=days)
    expected_status = "in_progress" if target == "in_progress" else target
    assert done["status"] == expected_status
    after = state(engine)[3]
    assert len(after) == len(audits_before) + 1 and after[-1][1] == "task.status_changed"
    detail = assert_audit(engine, task_id, users[ADMIN_EMAIL], current, target, "2026-11-13")
    assert "changes" in detail
    # El detalle no guarda más que lo del cambio (no contraseñas ni credenciales ni objetos).
    assert all(isinstance(key, str) for key in all_keys(detail))
    assert_h8_invariants(engine, d("2026-11-13"))


def test_every_rejection_leaves_no_trace(fake_clock, login, cid, engine):
    owner, leader, task_id = scenario(fake_clock, login, cid)
    other = login(DEV2_EMAIL)
    before = state(engine)
    rejected = [
        (owner, task_id, {"to": "closed", "reason": REASON}, 403),
        (other, task_id, {"to": "closed", "reason": REASON}, 403),
        (leader, 9999, {"to": "closed", "reason": REASON}, 404),
        (leader, task_id, {"to": "in_progress", "reason": REASON}, 409),
        (leader, task_id, {"to": "closed", "reason": "no"}, 422),
        (leader, task_id, {"to": "closed", "reason": REASON, "date": "2026-11-14"}, 422),
        (leader, task_id, {"to": "closed", "reason": REASON, "days": 3}, 422),
        (leader, task_id, {"to": "paused", "reason": REASON}, 422),
    ]
    for api, target_id, body, expected in rejected:
        response = api.post(f"/tasks/{target_id}/set-status", json=body)
        assert response.status_code == expected, (body, response.text)
    assert state(engine) == before
    assert status_changes(engine) == []
    assert_h8_invariants(engine, d("2026-11-13"))
