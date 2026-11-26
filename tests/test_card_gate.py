"""/ask's final card gate (app.py): the recommended-astrologer card is
withheld in SUPPORT mode (payment/refund/account/delete/other problems) and
shown at most ONCE per session in guidance mode — no matter which path
(the agent's own tool call, the safety nets, the prediction deflect, the
"yes" backstop) tried to show it. Also checks the reply text never points
at a card that was withheld.

The agent/orchestrator is stubbed (no Gemini) and the per-turn DB writes are
stubbed too, so this exercises only the routing/gating logic in ask().
"""
import pytest

import app as app_module

CARD = {"type": "connect_popup", "display_mode": "general", "astrologer": {"name": "x"}}
OFFER_REPLY = "Got you, that sounds tough. Want me to connect you with a top astrologer?"


@pytest.fixture
def harness(monkeypatch):
    state = {"card_shown": False, "calls": []}

    def fake_run_chat_turn(question, history, ctx, turn_number, past_warmup, **kwargs):
        state["calls"].append(kwargs)
        ctx.ui_action = dict(CARD)  # the agent always tries to show the card
        return OFFER_REPLY

    monkeypatch.setattr(app_module.agent_orchestrator, "run_chat_turn", fake_run_chat_turn)
    monkeypatch.setattr(app_module.dashboard_db, "session_card_shown", lambda sid: state["card_shown"])
    monkeypatch.setattr(app_module.dashboard_db, "ensure_conversation", lambda *a, **k: None)
    monkeypatch.setattr(app_module.dashboard_db, "record_turn", lambda *a, **k: None)
    monkeypatch.setattr(app_module.s3_client, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(app_module, "_raise_safety_net_ticket", lambda *a, **k: None)
    client = app_module.app.test_client()

    def ask(question, history=None):
        resp = client.post("/ask", json={"question": question, "session_id": "s1", "history": history or []})
        assert resp.status_code == 200
        return resp.get_json()

    return ask, state


@pytest.mark.parametrize("question", [
    "my payment failed and money got deducted",
    "I want a refund",
    "I can't login to my account",
    "please delete my account",
    "astrologer didn't reply to me",
])
def test_support_message_never_shows_card_or_pitch(harness, question):
    ask, state = harness
    data = ask(question)
    assert data["action"] is None
    assert "connect you" not in data["answer"].lower()
    assert state["calls"][0]["support_mode"] is True
    assert state["calls"][0]["card_allowed"] is False


def test_guidance_message_can_show_card_once(harness):
    ask, state = harness
    data = ask("I'm worried about my career")
    assert data["action"] and data["action"]["type"] == "connect_popup"
    assert state["calls"][0]["support_mode"] is False
    assert state["calls"][0]["card_allowed"] is True


def test_second_card_in_same_session_is_withheld(harness):
    ask, state = harness
    state["card_shown"] = True
    data = ask("I'm worried about my career")
    assert data["action"] is None
    assert "connect you" not in data["answer"].lower()
    assert state["calls"][0]["card_allowed"] is False


def test_prediction_deflect_shows_card_when_allowed(harness):
    ask, state = harness
    data = ask("when will I get married")
    assert data["source"] == "prediction_deflect"
    assert data["action"] and data["action"]["type"] == "connect_popup"
    assert state["calls"] == []  # never reached the model


def test_prediction_after_card_goes_to_agent_without_a_card(harness):
    ask, state = harness
    state["card_shown"] = True
    data = ask("when will I get married")
    assert data["source"] != "prediction_deflect"
    assert data["action"] is None
    assert len(state["calls"]) == 1


def test_yes_to_earlier_offer_does_not_show_second_card(harness, monkeypatch):
    ask, state = harness
    state["card_shown"] = True
    monkeypatch.setattr(
        app_module.agent_orchestrator, "run_chat_turn",
        lambda *a, **k: "Sure, glad to help with that.",
    )
    history = [
        {"sender": "user", "text": "hi"},
        {"sender": "bot", "text": "Hey! What's on your mind?"},
        {"sender": "user", "text": "career stress"},
        {"sender": "bot", "text": "That sounds heavy. Want me to connect you with someone?"},
    ]
    assert ask("yes", history)["action"] is None


def test_support_follow_up_stays_in_support_mode(harness):
    ask, state = harness
    history = [
        {"sender": "user", "text": "my payment failed"},
        {"sender": "bot", "text": "Sorry about that. What happened exactly?"},
    ]
    data = ask("yes it still hasn't come back", history)
    assert data["action"] is None
    assert state["calls"][0]["support_mode"] is True
