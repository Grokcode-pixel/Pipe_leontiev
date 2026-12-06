import json
import time

import pytest

from app import telegram_auth as ta

TOKEN = "123:ABC"


def make_init(user_id=7, auth_date=None, token=TOKEN):
    fields = {
        "auth_date": str(auth_date or int(time.time())),
        "query_id": "AAH",
        "user": json.dumps({"id": user_id, "first_name": "Тест"}, ensure_ascii=False),
    }
    fields["hash"] = ta.sign({k: v for k, v in fields.items()}, token)
    from urllib.parse import urlencode

    return urlencode(fields)


def test_valid():
    assert ta.validate(make_init(), TOKEN)["id"] == 7


def test_wrong_token():
    with pytest.raises(ta.InitDataError):
        ta.validate(make_init(token="other"), TOKEN)


def test_tampered():
    init = make_init().replace("%22id%22%3A+7", "%22id%22%3A+8")
    with pytest.raises(ta.InitDataError):
        ta.validate(init, TOKEN)


def test_expired():
    with pytest.raises(ta.InitDataError, match="устарела"):
        ta.validate(make_init(auth_date=int(time.time()) - 10 * 86400), TOKEN, max_age=86400)
