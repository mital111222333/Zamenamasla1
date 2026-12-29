"""Экран «OilBook обновляется»: вместо «502» хостинга, пока меняется версия."""
import os
import re
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def client():
    import database as db
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    return webapp.app.test_client()


def test_list_is_bilingual_and_dated():
    import webapp  # noqa: F401
    import updates
    days = [x[0] for x in updates.UPDATES]
    assert days == sorted(days, reverse=True)
    for d, k, ru, uz in updates.UPDATES:
        assert date.fromisoformat(d) and k in ("new", "fix") and ru.strip() and uz.strip()
        assert not re.search("[а-яё]", uz, re.I), uz
    assert len({x[2] for x in updates.UPDATES}) == len(updates.UPDATES)  # одно дважды не считаем


def test_counts_only_last_month():
    import updates
    got = updates.counts(date(2026, 12, 29))
    assert got["new"] == sum(k == "new" for _d, k, _r, _u in updates.UPDATES)
    assert updates.counts(date(2027, 6, 1)) == {"new": 0, "fix": 0}


def test_page_works_alone_and_is_marked(client):
    r = client.get("/updating")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "/*__DATA__*/" not in html
    # сервера в этот момент нет: ничего не подгружаем снаружи
    assert not re.search(r'(src|href)="(https?:)?/', html)
    p = client.get("/ping")
    assert p.get_json()["ok"] and p.headers["X-OB"] == "1" and "no-store" in p.headers["Cache-Control"]
    assert client.get("/login").headers["X-OB"] == "1"
    assert client.get("/no-such-page").headers["X-OB"] == "1"


def test_service_worker_shows_it(client):
    import updates
    sw = client.get("/sw.js").get_data(as_text=True)
    assert "UPDATE_URL" in sw and "serverAway" in sw and "X-OB" in sw
    assert updates.PAGE_TAG in sw  # сменился список — телефон скачает страницу заново
