"""用獨立資料庫測試 Chainlit 的對話列表與續聊，不載入模型。"""
import asyncio
import secrets

import pytest
from chainlit.types import Pagination, ThreadFilter, Feedback
from chainlit.user import User
from chat_history import History, restore_turns


@pytest.fixture()
def store(tmp_path):
    history = History(tmp_path / "test.sqlite3")
    password = secrets.token_urlsafe(20)
    history.setup(password)
    return history, password


run = asyncio.run


def step(key, kind="user_message", text="營收", thread="a"):
    return dict(id=key, threadId=thread, type=kind, output=text, createdAt=key)


def test_login(store):
    db, password = store
    assert db.authenticate("local", password)
    assert not db.authenticate("user", password)
    assert not db.authenticate("local", password + "!")
    assert run(db.create_user(User(identifier="other"))) is None
    assert run(db.create_user(User(identifier="local"))) == run(db.get_user("local"))
    assert password.encode() not in db.path.read_bytes()


def test_reopen(store):
    db, _ = store
    run(db.update_thread("a", name="營收", user_id="local"))
    run(db.save_step(step("0", "assistant_message", "歡迎")))
    run(db.save_step(step("1")))
    run(db.save_step(step("2", "tool", "Running")))
    run(db.save_step(step("2", "tool", "Done")))
    answer = step("3", "assistant_message", "結果")
    run(db.save_step(answer, [{"answer": "verified"}]))
    run(db.save_step(answer))
    run(db.update_thread("a", metadata={"previous_validated_evidence": ["stale"]}))
    reopened = History(db.path)
    thread = run(reopened.get_thread("a"))
    assert len(thread["steps"]) == 4 and thread["steps"][2]["output"] == "Done"
    assert "verified" not in str(thread)
    assert restore_turns(thread) == [{"role": "user", "content": "營收"}, {"role": "assistant", "content": "結果"}]
    assert run(reopened.evidence("a", "3")) == [{"answer": "verified"}]
    assert run(reopened.evidence("b", "3")) == []
    run(reopened.save_step(step("4")))
    assert len(restore_turns(run(reopened.get_thread("a")))) == 2


def test_list_and_delete(store):
    db, _ = store
    for key in ("a", "b"):
        run(db.update_thread(key, name=key, user_id="local"))
        run(db.save_step(step(key, text="獲利" + key, thread=key)))
    def page(cursor=None, user="local", **kwargs):
        return run(db.list_threads(Pagination(first=1, cursor=cursor), ThreadFilter(userId=user, **kwargs)))
    assert page().pageInfo.hasNextPage and page().data[0]["id"] == "b"
    assert page("b").data[0]["id"] == "a"
    assert not page(user="other").data
    assert page(search="獲利a").data[0]["id"] == "a"
    run(db.update_thread("a", name="更新"))
    assert page(search="更新").data[0]["steps"] == []
    assert run(db.get_thread_author("a")) == "local"
    run(db.delete_thread("a"))
    run(db.update_thread("a", metadata={}))
    assert run(db.get_thread("a")) is None
    assert not page(search="獲利a").data


def test_feedback_and_delete_step(store):
    db, _ = store
    run(db.update_thread("a", name="題目", user_id="local"))
    run(db.save_step(step("1")))
    fid = run(db.upsert_feedback(Feedback(forId="1", value=1)))
    assert run(db.get_thread("a"))["steps"][0]["feedback"]["value"] == 1
    assert run(db.delete_feedback(fid))
    run(db.delete_step("1"))
    assert not run(db.get_thread("a"))["steps"]

@pytest.mark.parametrize("existing", [False, True])
def test_first_launch(tmp_path, monkeypatch, existing):
    from chat_history import ensure_login
    path = tmp_path / "history.sqlite3"
    if existing:
        History(path)
    password = secrets.token_urlsafe(20)
    prompts = iter(["short", password, password + "!", password, password])
    monkeypatch.setattr("getpass.getpass", lambda _: next(prompts))
    ensure_login(History(path))
    assert History(path).authenticate("local", password)
    with pytest.raises(StopIteration):
        next(prompts)


def test_repeat_launch_preserves_login_and_threads(store, monkeypatch):
    from chat_history import ensure_login
    db, password = store
    run(db.update_thread("a", name="保留對話", user_id="local"))
    secret = db.profile()["secret"]
    monkeypatch.setattr("getpass.getpass", lambda _: pytest.fail("不應重設密碼"))
    ensure_login(History(db.path))
    assert db.profile()["secret"] == secret and db.authenticate("local", password)
    assert run(db.get_thread("a"))["name"] == "保留對話"


def test_cancel_setup(tmp_path, monkeypatch):
    from chat_history import ensure_login
    db = History(tmp_path / "history.sqlite3")
    def cancel(_):
        raise KeyboardInterrupt
    monkeypatch.setattr("getpass.getpass", cancel)
    with pytest.raises(KeyboardInterrupt):
        ensure_login(db)
    assert not db.has_login()
