"""Пробный 14 дней; первый вход — видео и чек-лист с отметками по данным."""
from datetime import timedelta

import database as db

PW = "Zx9-start-guide"


def test_trial_is_14_days_and_running_trials_are_extended():
    db.init_db()
    shop = db.create_shop("guide_trial", PW)
    today = db._today()
    until = (today + timedelta(days=1)).strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        conn.execute("UPDATE shops SET trial=1, paid_until=? WHERE id=?", (until, shop["id"]))
        conn.execute("DELETE FROM platform_settings WHERE key IN ('_mig_trial14', 'trial_days')")
        conn.execute("INSERT INTO platform_settings (key, value) VALUES ('trial_days', '3')")
        conn.commit()
        db._migrate_trial14(conn)
        db._migrate_trial14(conn)  # повторный запуск не продлевает ещё раз
    assert db.trial_days() == 14
    assert db.get_shop(shop["id"])["paid_until"] == (today + timedelta(days=12)).strftime("%Y-%m-%d")
    assert db.trial_active(shop["id"])


def test_guide_banner_and_steps():
    db.init_db()
    import webapp
    webapp.app.config["TESTING"] = True
    db.set_feature_mode("start_tips", "all")
    db.set_feature_mode("start_guide", "all")
    shop = db.create_shop("guide_new", PW, phone="998901112233", address="Andijon")
    c = webapp.app.test_client()
    with c.session_transaction() as s:
        s["shop_id"], s["role"], s["is_employee"] = shop["id"], shop["role"], False
        s["username"], s["pwf"] = shop["username"], webapp._pw_fingerprint(db.get_shop(shop["id"])["password_hash"])
    html = c.get("/").get_data(as_text=True)
    assert 'class="tp-bn tg-bn"' in html and html.count('tp-st tp-link') == 4
    steps = c.get("/api/start_guide").get_json()["steps"]
    assert [x["done"] for x in steps] == [True, False, False, False]
    db.set_feature_mode("start_guide", "off")
    assert 'tg-bn"' not in c.get("/").get_data(as_text=True)
