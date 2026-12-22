"""Phase 4D: the conversation store below the HTTP layer.

- `Conversation.to_record` / `from_record`: secrets stored apart, never half-restored.
- `compact`: what is bounded, and what is never trimmed.
- Chat restrictions: a union across conversations, tightened only, cleared everywhere at once.
- The least-privilege grants: the store's whole lifecycle runs as a role made from
  deploy/app_role_grants.sql, including the cascading delete (local test database only).
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, Settings
from app.core.errors import AppError
from app.genie.state import Conversation, PendingApproval, PendingPreview
from app.schemas.user import EvalTokenIn
from app.services import auth
from app.services import conversations as store

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


# ---------------------------------------------------------------- pure: the record split


def _with_secrets() -> Conversation:
    c = Conversation(owner="u", id="c", phase="awaiting_approval", turn=4)
    c.preview = PendingPreview("cnf_secret", 2400, [("Thali", 4)], "Somewhere", 3, 1e12, ["HIGH_VALUE"])
    c.approval = PendingApproval(
        [{"code": "HIGH_VALUE", "question": "Over ₹2,000. Place it?", "token": "ack_one"}], 0, 4, ["ack_old"]
    )
    return c


def test_to_record_keeps_every_secret_out_of_the_state() -> None:
    state, secret = _with_secrets().to_record()
    assert "cnf_" not in repr(state) and "ack_" not in repr(state)
    assert secret == {
        "confirmation_id": "cnf_secret",
        "approval_tokens": ["ack_one"],
        "approved_tokens": ["ack_old"],
    }
    assert "owner" not in state and "id" not in state  # the row holds them


def test_from_record_restores_secrets_and_drops_a_half_record() -> None:
    state, secret = _with_secrets().to_record()
    back = Conversation.from_record("u", "c", state, secret)
    assert back.preview and back.preview.confirmation_id == "cnf_secret"
    assert back.approval and back.approval.questions[0]["token"] == "ack_one"
    assert back.approval.approved_tokens == ["ack_old"] and back.phase == "awaiting_approval"

    lost = Conversation.from_record("u", "c", state, {})  # secrets missing: never trust the rest
    assert lost.preview is None and lost.approval is None and lost.phase == "idle"
    short = Conversation.from_record("u", "c", state, {**secret, "approval_tokens": []})
    assert short.preview is None and short.approval is None and short.phase == "idle"

    view = Conversation.from_record("u", "c", state, {}, view_only=True)  # a page reload: shown, inert
    assert view.preview and view.preview.confirmation_id == "" and view.public()["preview"]["total"] == 2400


def test_compact_bounds_caches_but_never_safety_or_consent_state() -> None:
    c = _with_secrets()
    c.restrictions = [f"term{i}" for i in range(30)]
    c.diet = "jain"
    c.seen_dishes = {f"d{i}": {"name": str(i)} for i in range(500)}
    c.seen_restaurants = [f"r{i}" for i in range(150)]
    c.authorised = [f"d{i}" for i in range(150)]
    c.transcript = [("user", str(i)) for i in range(20)]
    c.processed = {str(i): "r" for i in range(50)}
    c.cart = {"items": [{"dish_id": "x", "quantity": 1}]}
    c.last_order_id = "ord_x"
    c.compact()
    assert len(c.seen_dishes) == 300 and "d499" in c.seen_dishes and "d0" not in c.seen_dishes
    assert (len(c.seen_restaurants), len(c.authorised), len(c.transcript), len(c.processed)) == (
        100,
        100,
        8,
        20,
    )
    assert len(c.restrictions) == 30 and c.diet == "jain" and c.preview and c.approval
    assert c.cart["items"] and c.last_order_id == "ord_x"


# ---------------------------------------------------------------- the store, on the test database


@pytest.fixture
def user(engine: Engine, settings: Settings) -> Iterator[uuid.UUID]:
    with Session(engine) as db:
        raw = auth.create_eval_user(db, settings, EvalTokenIn(diet="veg", city="Bengaluru"))
        principal = auth.resolve_token(db, raw)
        assert principal is not None
        uid = principal.user_id
    yield uid
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users CASCADE"))


def _turn(db: Session, uid: uuid.UUID, cid: uuid.UUID, n: int, *, restrictions: list[str], diet: str | None,
          now: datetime = NOW) -> store.Claim:  # fmt: skip
    """One whole turn through the store, as the runner does it."""
    c = store.claim(
        db, uid, cid, client_message_id=f"msg-{n:04d}", text="hi", in_reply_to=None, now=now,
        received={"text": "hi"},
    )  # fmt: skip
    store.append_event(db, cid, c.turn.id, "assistant.message", "ok", {"text": "ok"})
    store.finish(
        db, uid, cid, c.turn.id, status="completed", now=now, reply="ok", prompt_id=None, phase="idle",
        error_code=None, state={"restrictions": restrictions, "diet": diet}, secrets={},
        completed=("turn.completed", "done", {"status": "completed"}),
    )  # fmt: skip
    return c


def test_restrictions_are_a_union_inherited_by_other_chats_and_cleared_everywhere(
    engine: Engine, user: uuid.UUID
) -> None:
    with Session(engine) as db:
        a = store.create(db, user).id
        b = store.create(db, user).id
        _turn(db, user, a, 1, restrictions=["peanut"], diet=None)
        _turn(db, user, b, 1, restrictions=["sesame"], diet="jain")
        _turn(db, user, a, 2, restrictions=["peanut"], diet="veg")  # looser diet in chat a: never loosens
        row = store.get_restrictions(db, user)
        assert row and row.allergens == ["peanut", "sesame"] and row.diet == "jain"

        claim = store.claim(
            db, user, a, client_message_id="msg-0003", text="hi", in_reply_to=None, now=NOW, received={}
        )
        assert "sesame" in claim.restrictions and claim.diet == "jain"  # chat b's terms reach chat a
        store.finish(
            db, user, a, claim.turn.id, status="completed", now=NOW, reply="ok", prompt_id=None,
            phase="idle", error_code=None, state=None, secrets=None,
            completed=("turn.completed", "done", {"status": "completed"}),
        )  # fmt: skip

        store.release_restrictions(db, user, NOW, terms=None, diet=True)
        db.expire_all()
        row = store.get_restrictions(db, user)
        assert row and row.allergens == [] and row.diet is None
        for cid in (a, b):
            st = store.get(db, user, cid).state
            assert st["restrictions"] == [] and st["diet"] is None


def test_too_many_restrictions_are_refused_not_truncated(engine: Engine, user: uuid.UUID) -> None:
    with Session(engine) as db:
        cid = store.create(db, user).id
        with pytest.raises(AppError) as err:
            _turn(
                db, user, cid, 1, restrictions=[f"t{i}" for i in range(store.MAX_RESTRICTIONS + 1)], diet=None
            )
        assert err.value.code == "TOO_MANY_RESTRICTIONS"


def test_clearing_restrictions_waits_for_a_running_turn_but_not_a_dead_one(
    engine: Engine, user: uuid.UUID
) -> None:
    with Session(engine) as db:
        cid = store.create(db, user).id
        store.claim(db, user, cid, client_message_id="msg-0001", text="hi", in_reply_to=None, now=NOW,
                    received={})  # fmt: skip
        with pytest.raises(AppError) as err:
            store.release_restrictions(db, user, NOW, terms=None, diet=True)
        assert err.value.code == "TURN_IN_PROGRESS"
        store.release_restrictions(
            db, user, NOW + store.LEASE + timedelta(seconds=1), terms=None, diet=True
        )  # lease ran out


# ---------------------------------------------------------------- least privilege, for real

ROLE = "twiggy_grants_probe"


@pytest.fixture
def app_role(engine: Engine) -> Iterator[str]:
    """A NOLOGIN role in the local test cluster with exactly the deployed grants, then removed."""
    sql = (BACKEND_DIR / "deploy/app_role_grants.sql").read_text()
    dbname = engine.url.database
    body = "\n".join(ln for ln in sql.splitlines() if not ln.startswith("\\"))
    body = body.replace(':"app_role"', f'"{ROLE}"').replace(':"DBNAME"', f'"{dbname}"')
    with engine.begin() as conn:
        conn.execute(text(f'DROP ROLE IF EXISTS "{ROLE}"'))
        conn.execute(text(f'CREATE ROLE "{ROLE}" NOLOGIN'))
        conn.exec_driver_sql(body)
    try:
        yield ROLE
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP OWNED BY "{ROLE}"'))
            conn.execute(text(f'DROP ROLE "{ROLE}"'))


def test_the_store_lifecycle_runs_under_the_deployed_grants(
    engine: Engine, user: uuid.UUID, app_role: str
) -> None:
    with engine.connect() as conn:
        conn.execute(text(f'SET ROLE "{app_role}"'))
        conn.commit()
        try:
            with Session(bind=conn) as db:
                cid = store.create(db, user).id
                _turn(db, user, cid, 1, restrictions=["peanut"], diet="jain")
                store.release_restrictions(db, user, NOW, terms=None, diet=True)
                raw, tid = auth.mint_genie_token(db, user)
                auth.revoke_genie_token(db, user, tid)
                store.delete(db, user, cid, NOW)  # cascades to turns and events as the table owner
                assert db.scalar(text("SELECT count(*) FROM conversation_events")) == 0
                assert db.scalar(text("SELECT count(*) FROM conversation_turns")) == 0
            with pytest.raises(Exception, match="permission denied"):  # and nothing more than that
                conn.execute(text("DELETE FROM conversation_events"))
            conn.rollback()
            with pytest.raises(Exception, match="permission denied"):
                conn.execute(text("DELETE FROM chat_restrictions"))
            conn.rollback()
        finally:
            conn.execute(text("RESET ROLE"))
            conn.commit()
