# tests/test_grouped_questions.py
# One outage, one question: orders hit by the same error join the waiting question,
# and one answer is applied to every order in it.
import asyncio

import pytest

from sentinel import notify, storage


@pytest.fixture(autouse=True)
def _no_storage(monkeypatch):
    ids = iter(range(1, 10_000))
    monkeypatch.setattr(storage, "save_notification", lambda rec: next(ids))
    monkeypatch.setattr(storage, "update_notification", lambda nid, rec: None)
    monkeypatch.setattr(storage, "audit", lambda *a, **kw: None)
    notify.recent.clear()
    notify._handlers.clear()
    yield
    notify.recent.clear()
    notify._handlers.clear()


def ask(order, group=("outage", "on_call", "payment", 504, "retry"), ran=None):
    async def yes():
        ran.append(("YES", order))
        return "the step went through"

    async def no():
        ran.append(("NO", order))
        return "kept on hold"
    return notify.ask("on_call", order, f"Decision needed: order {order} at payment",
                      what_happened="Gateway Timeout", recommendation="retry",
                      yes=("try the payment step once more", yes),
                      no=("keep the order on hold", no), group=group,
                      group_title="Decision needed: {n} orders on hold at payment")


def test_same_outage_joins_one_question():
    ran = []
    ids = {ask(f"O{i}", ran=ran) for i in range(5)}
    assert len(ids) == 1
    rec = notify.get(ids.pop())
    assert rec["orders"] == ["O0", "O1", "O2", "O3", "O4"]
    assert rec["title"] == "Decision needed: 5 orders on hold at payment"
    assert "Orders on hold (5)" in rec["message"] and "(all 5 orders)" in rec["message"]


def test_one_answer_applies_to_every_order():
    ran = []
    nid = [ask(f"O{i}", ran=ran) for i in range(3)][0]
    rec = asyncio.run(notify.answer(nid, "YES", by="on_call"))
    assert sorted(ran) == [("YES", "O0"), ("YES", "O1"), ("YES", "O2")]
    assert rec["outcome"] == "3 orders: 3 × the step went through"
    assert rec["outcomes"]["O1"] == "the step went through"


def test_different_errors_or_no_group_ask_separately():
    ran = []
    a = ask("O1", ran=ran)
    b = ask("O2", group=("outage", "on_call", "payment", 500, "retry"), ran=ran)
    c = ask("O3", group=None, ran=ran)
    d = ask("O4", group=None, ran=ran)
    assert len({a, b, c, d}) == 4
    assert "Orders on hold" not in notify.get(c)["message"]     # a single order reads as before


def test_after_an_answer_a_new_question_starts():
    ran = []
    first = ask("O1", ran=ran)
    asyncio.run(notify.answer(first, "NO", by="on_call"))
    assert ask("O2", ran=ran) != first


def _money_question(order, amount, ran):
    async def yes():
        ran.append(("YES", order))
        return "charged and completed"

    async def no():
        ran.append(("NO", order))
        return "declined; customer told"
    return notify.ask("finance", order, f"Approve a credit overage for {order}?",
                      what_happened=f"Order {order} is over the limit.", recommendation="approve",
                      yes=(f"approve ${amount:.2f}", yes), no=("decline it", no),
                      group=("credit_overage", "finance", True),
                      group_title="Approve credit overages for {n} orders ({total} in all)?",
                      group_what_happened="These orders are above their credit limits.",
                      detail=f"${amount:.2f} against a $500.00 limit", amount=amount)


def test_money_questions_list_every_amount_and_the_total():
    ran = []
    ids = {_money_question(o, a, ran) for o, a in (("C1", 549.99), ("C2", 699.99), ("C3", 1000))}
    assert len(ids) == 1
    rec = notify.get(ids.pop())
    assert rec["title"] == "Approve credit overages for 3 orders ($2,249.98 in all)?"
    msg = rec["message"]
    assert "These orders are above their credit limits." in msg
    assert "Order C1 is over the limit." not in msg          # about one order only
    for line in ("C1: $549.99 against", "C2: $699.99 against", "C3: $1000.00 against",
                 "Total: $2,249.98"):
        assert line in msg
    asyncio.run(notify.answer(rec["id"], "NO", by="finance"))
    assert sorted(ran) == [("NO", "C1"), ("NO", "C2"), ("NO", "C3")]


def test_a_single_question_reads_as_before():
    rec = notify.get(_money_question("C9", 549.99, []))
    assert rec["title"] == "Approve a credit overage for C9?"
    assert "Order C9 is over the limit." in rec["message"]
    assert "Total:" not in rec["message"] and "Orders (" not in rec["message"]
